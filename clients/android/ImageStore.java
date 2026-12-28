package de.fkz.aicontroller;

import android.content.ContentResolver;
import android.content.Context;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Matrix;
import android.media.ExifInterface;
import android.net.Uri;
import android.provider.OpenableColumns;
import android.util.Base64;
import java.io.*;
import java.util.UUID;
import org.json.*;

class ImageStore {
    static final int MAX_IMAGE_BYTES = 10 * 1024 * 1024;
    private static final int MAX_INPUT_BYTES = 25 * 1024 * 1024;
    private static final int MAX_REENCODE_EDGE = 2048;
    private static final int THUMB_EDGE = 256;

    private final File dir;
    private final File indexFile;

    ImageStore(Context context) {
        dir = new File(context.getFilesDir(), "images");
        indexFile = new File(dir, "index.json");
    }

    private void ensureDir() throws IOException {
        if (!dir.exists() && !dir.mkdirs()) throw new IOException("Bildspeicher nicht verfügbar");
    }

    static boolean validId(String id) {
        return id != null && id.matches("[0-9a-f]{32}");
    }

    static String sniffMime(byte[] data) {
        if (data == null || data.length < 12) return null;
        if ((data[0] & 0xff) == 0x89 && data[1] == 0x50 && data[2] == 0x4e && data[3] == 0x47
                && data[4] == 0x0d && data[5] == 0x0a && data[6] == 0x1a && data[7] == 0x0a)
            return "image/png";
        if ((data[0] & 0xff) == 0xff && (data[1] & 0xff) == 0xd8 && (data[2] & 0xff) == 0xff)
            return "image/jpeg";
        if (data[0] == 'G' && data[1] == 'I' && data[2] == 'F' && data[3] == '8'
                && (data[4] == '7' || data[4] == '9') && data[5] == 'a')
            return "image/gif";
        if (data[0] == 'R' && data[1] == 'I' && data[2] == 'F' && data[3] == 'F'
                && data[8] == 'W' && data[9] == 'E' && data[10] == 'B' && data[11] == 'P')
            return "image/webp";
        return null;
    }

    private static String extensionFor(String mime) {
        if ("image/png".equals(mime)) return "png";
        if ("image/webp".equals(mime)) return "webp";
        if ("image/gif".equals(mime)) return "gif";
        return "jpg";
    }

    private static String cleanName(String raw, String mime) {
        String base = "";
        if (raw != null) {
            String normalized = raw.replace('\\', '/');
            int slash = normalized.lastIndexOf('/');
            String part = slash >= 0 ? normalized.substring(slash + 1) : normalized;
            StringBuilder out = new StringBuilder();
            for (int i = 0; i < part.length() && out.length() < 128; i++) {
                char c = part.charAt(i);
                if (c >= 32) out.append(c);
            }
            base = out.toString().trim();
        }
        if (base.isEmpty() || ".".equals(base) || "..".equals(base)) {
            return "bild." + extensionFor(mime);
        }
        return base;
    }

    private static String replaceExtension(String name, String ext) {
        int dot = name.lastIndexOf('.');
        String stem = dot > 0 ? name.substring(0, dot) : name;
        return stem + "." + ext;
    }

    private static byte[] readLimited(InputStream in, int maxBytes) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[32768];
        int total = 0;
        int n;
        while ((n = in.read(buf)) != -1) {
            total += n;
            if (total > maxBytes) throw new IOException("Bild ist zu groß");
            out.write(buf, 0, n);
        }
        return out.toByteArray();
    }

    private static byte[] readFile(File file) throws IOException {
        try (InputStream in = new FileInputStream(file)) {
            return readLimited(in, MAX_IMAGE_BYTES);
        }
    }

    private static void writeAtomic(File target, byte[] bytes) throws IOException {
        File tmp = new File(target.getParentFile(), target.getName() + "." + UUID.randomUUID().toString().replace("-", "") + ".tmp");
        try (OutputStream out = new FileOutputStream(tmp)) {
            out.write(bytes);
        }
        if (!tmp.renameTo(target)) {
            tmp.delete();
            throw new IOException("Speichern fehlgeschlagen");
        }
    }

    private static int exifRotation(byte[] data) {
        try {
            ExifInterface exif = new ExifInterface(new ByteArrayInputStream(data));
            int orientation = exif.getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL);
            if (orientation == ExifInterface.ORIENTATION_ROTATE_90) return 90;
            if (orientation == ExifInterface.ORIENTATION_ROTATE_180) return 180;
            if (orientation == ExifInterface.ORIENTATION_ROTATE_270) return 270;
        } catch (Exception ignored) {}
        return 0;
    }

    private static Bitmap decodeScaled(byte[] data, int maxEdge) {
        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(data, 0, data.length, bounds);
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null;
        int sample = 1;
        while ((bounds.outWidth / sample) > maxEdge * 2 || (bounds.outHeight / sample) > maxEdge * 2) {
            sample *= 2;
        }
        BitmapFactory.Options opts = new BitmapFactory.Options();
        opts.inSampleSize = sample;
        Bitmap decoded = BitmapFactory.decodeByteArray(data, 0, data.length, opts);
        if (decoded == null) return null;
        int w = decoded.getWidth();
        int h = decoded.getHeight();
        int rotation = exifRotation(data);
        float scale = Math.min(1f, (float) maxEdge / Math.max(w, h));
        if (scale >= 1f && rotation == 0) return decoded;
        Matrix matrix = new Matrix();
        if (scale < 1f) matrix.postScale(scale, scale);
        if (rotation != 0) matrix.postRotate(rotation);
        Bitmap transformed = Bitmap.createBitmap(decoded, 0, 0, w, h, matrix, true);
        if (transformed != decoded) decoded.recycle();
        return transformed;
    }

    private static byte[] compressJpeg(Bitmap bitmap, int quality) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        bitmap.compress(Bitmap.CompressFormat.JPEG, quality, out);
        return out.toByteArray();
    }

    private static String queryDisplayName(ContentResolver resolver, Uri uri) {
        try (Cursor cursor = resolver.query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) {
                int idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (idx >= 0) return cursor.getString(idx);
            }
        } catch (Exception ignored) {}
        return uri.getLastPathSegment();
    }

    private JSONArray loadIndex() throws IOException, JSONException {
        if (!indexFile.isFile()) return new JSONArray();
        return new JSONArray(new String(readFile(indexFile), "UTF-8"));
    }

    private void saveIndex(JSONArray items) throws IOException {
        ensureDir();
        writeAtomic(indexFile, items.toString().getBytes("UTF-8"));
    }

    private JSONObject withThumb(JSONObject meta) throws JSONException {
        JSONObject copy = new JSONObject(meta.toString());
        File thumbFile = new File(dir, meta.getString("id") + ".thumb");
        if (thumbFile.isFile()) {
            try {
                byte[] thumb = readFile(thumbFile);
                copy.put("thumb", "data:image/jpeg;base64," + Base64.encodeToString(thumb, Base64.NO_WRAP));
            } catch (IOException ignored) {}
        }
        return copy;
    }

    synchronized JSONObject importUri(ContentResolver resolver, Uri uri) throws IOException, JSONException {
        if (uri == null) throw new IOException("Kein Bild ausgewählt");
        String name = queryDisplayName(resolver, uri);
        byte[] raw;
        try (InputStream in = resolver.openInputStream(uri)) {
            if (in == null) throw new IOException("Bild konnte nicht gelesen werden");
            raw = readLimited(in, MAX_INPUT_BYTES);
        }
        return importBytes(raw, name);
    }

    synchronized JSONObject importBytes(byte[] raw, String originalName) throws IOException, JSONException {
        if (raw == null || raw.length == 0) throw new IOException("Leere Bilddatei");
        ensureDir();
        String mime = sniffMime(raw);
        byte[] finalBytes = raw;
        String finalName = originalName;
        if (mime != null && raw.length <= MAX_IMAGE_BYTES) {
            BitmapFactory.Options check = new BitmapFactory.Options();
            check.inJustDecodeBounds = true;
            BitmapFactory.decodeByteArray(raw, 0, raw.length, check);
            if (check.outWidth <= 0 || check.outHeight <= 0) {
                throw new IOException("Ungültige Bilddatei");
            }
        } else {
            Bitmap converted = decodeScaled(raw, MAX_REENCODE_EDGE);
            if (converted == null) throw new IOException("Bildformat nicht unterstützt");
            try {
                finalBytes = compressJpeg(converted, 88);
                if (finalBytes.length > MAX_IMAGE_BYTES) finalBytes = compressJpeg(converted, 72);
                if (finalBytes.length > MAX_IMAGE_BYTES) throw new IOException("Bild ist zu groß (max. 10 MB)");
            } finally {
                converted.recycle();
            }
            mime = "image/jpeg";
            if (finalName != null && !finalName.trim().isEmpty()) {
                finalName = replaceExtension(cleanName(finalName, mime), "jpg");
            }
        }
        String clean = cleanName(finalName, mime);
        Bitmap thumbBmp = decodeScaled(finalBytes, THUMB_EDGE);
        byte[] thumbBytes = null;
        if (thumbBmp != null) {
            try {
                thumbBytes = compressJpeg(thumbBmp, 75);
            } finally {
                thumbBmp.recycle();
            }
        }
        String id = UUID.randomUUID().toString().replace("-", "");
        writeAtomic(new File(dir, id + ".bin"), finalBytes);
        if (thumbBytes != null) writeAtomic(new File(dir, id + ".thumb"), thumbBytes);

        JSONObject entry = new JSONObject()
            .put("id", id)
            .put("name", clean)
            .put("mimeType", mime)
            .put("size", finalBytes.length)
            .put("addedAt", System.currentTimeMillis() / 1000L);

        JSONArray existing = loadIndex();
        JSONArray updated = new JSONArray();
        updated.put(entry);
        for (int i = 0; i < existing.length(); i++) updated.put(existing.getJSONObject(i));
        saveIndex(updated);
        return withThumb(entry);
    }

    synchronized JSONArray list() throws IOException, JSONException {
        JSONArray existing = loadIndex();
        JSONArray out = new JSONArray();
        for (int i = 0; i < existing.length(); i++) {
            JSONObject item = existing.getJSONObject(i);
            String id = item.optString("id");
            if (validId(id) && new File(dir, id + ".bin").isFile()) {
                out.put(withThumb(item));
            }
        }
        return out;
    }

    synchronized JSONObject preview(String id) throws IOException, JSONException {
        JSONObject meta = getMeta(id);
        if (meta == null) throw new IOException("Bild nicht gefunden");
        String data = Base64.encodeToString(readFile(getFile(id)), Base64.NO_WRAP);
        return new JSONObject().put("src", "data:" + meta.getString("mimeType") + ";base64," + data);
    }

    synchronized JSONObject get(String id) throws IOException, JSONException {
        JSONObject meta = getMeta(id);
        return meta == null ? null : withThumb(meta);
    }

    synchronized JSONObject getMeta(String id) throws IOException, JSONException {
        if (!validId(id)) return null;
        JSONArray existing = loadIndex();
        for (int i = 0; i < existing.length(); i++) {
            JSONObject item = existing.getJSONObject(i);
            if (id.equals(item.optString("id")) && new File(dir, id + ".bin").isFile()) return item;
        }
        return null;
    }

    File getFile(String id) throws IOException {
        if (!validId(id)) throw new IOException("Ungültige Bild-ID");
        File file = new File(dir, id + ".bin");
        if (!file.isFile()) throw new IOException("Bild nicht gefunden");
        return file;
    }

    synchronized void delete(String id) throws IOException, JSONException {
        if (!validId(id)) return;
        new File(dir, id + ".bin").delete();
        new File(dir, id + ".thumb").delete();
        JSONArray existing = loadIndex();
        JSONArray kept = new JSONArray();
        for (int i = 0; i < existing.length(); i++) {
            JSONObject item = existing.getJSONObject(i);
            if (!id.equals(item.optString("id"))) kept.put(item);
        }
        saveIndex(kept);
    }
}
