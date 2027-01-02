package de.fkz.aicontroller;

import android.content.Context;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Comparator;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;

final class HistoryCache {
    private static final int MAX_FILES = 50;
    private static final long MAX_BYTES = 60L * 1024L * 1024L;
    private static final int MAX_ENTRY_BYTES = 25 * 1024 * 1024;

    private static File cacheDir(Context context) {
        File dir = new File(context.getApplicationContext().getFilesDir(), "history_cache");
        if (!dir.exists()) dir.mkdirs();
        return dir;
    }

    private static File cacheFile(Context context, String url, String projectId, String chatId) throws Exception {
        String cid = (chatId == null || chatId.isEmpty()) ? "main" : chatId;
        String key = (url == null ? "" : url) + "\0" + (projectId == null ? "" : projectId) + "\0" + cid;
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        byte[] digest = md.digest(key.getBytes(StandardCharsets.UTF_8));
        StringBuilder hex = new StringBuilder(digest.length * 2);
        for (byte b : digest) {
            hex.append(String.format("%02x", b & 0xff));
        }
        return new File(cacheDir(context), hex.toString() + ".json");
    }

    static synchronized String getRaw(Context context, String url, String projectId, String chatId) {
        if (url == null || url.isEmpty() || projectId == null || projectId.isEmpty()) return null;
        try {
            File file = cacheFile(context, url, projectId, chatId);
            if (!file.isFile() || file.length() <= 0 || file.length() > MAX_ENTRY_BYTES) return null;
            file.setLastModified(System.currentTimeMillis());
            ByteArrayOutputStream out = new ByteArrayOutputStream((int) file.length());
            try (FileInputStream in = new FileInputStream(file)) {
                byte[] buf = new byte[16384];
                int n;
                while ((n = in.read(buf)) != -1) out.write(buf, 0, n);
            }
            String text = out.toString("UTF-8").trim();
            if (!text.startsWith("{") || !text.endsWith("}")) return null;
            return text;
        } catch (Exception ignored) {
            return null;
        }
    }

    static synchronized JSONObject get(Context context, String url, String projectId, String chatId) {
        String raw = getRaw(context, url, projectId, chatId);
        if (raw == null) return null;
        try {
            JSONObject obj = new JSONObject(raw);
            if (obj.optInt("v", 0) != 3 || !(obj.opt("events") instanceof JSONArray)) return null;
            return obj;
        } catch (Exception ignored) {
            return null;
        }
    }

    static synchronized long getLastSeq(Context context, String url, String projectId, String chatId) {
        JSONObject obj = get(context, url, projectId, chatId);
        return obj != null ? obj.optLong("lastSeq", 0L) : 0L;
    }

    static synchronized void put(Context context, String url, String projectId, String chatId, JSONObject data) {
        if (url == null || url.isEmpty() || projectId == null || projectId.isEmpty() || data == null) return;
        try {
            byte[] bytes = data.toString().getBytes(StandardCharsets.UTF_8);
            if (bytes.length > MAX_ENTRY_BYTES) return;
            File file = cacheFile(context, url, projectId, chatId);
            File tmp = new File(file.getParentFile(), file.getName() + "." + UUID.randomUUID().toString() + ".tmp");
            try (FileOutputStream out = new FileOutputStream(tmp)) {
                out.write(bytes);
                out.flush();
            } catch (Exception e) {
                tmp.delete();
                throw e;
            }
            if (!tmp.renameTo(file)) {
                file.delete();
                if (!tmp.renameTo(file)) tmp.delete();
            }
            prune(file.getParentFile());
        } catch (Exception ignored) {}
    }

    static synchronized void delete(Context context, String url, String projectId, String chatId) {
        if (url == null || url.isEmpty() || projectId == null || projectId.isEmpty()) return;
        try {
            File file = cacheFile(context, url, projectId, chatId);
            if (file.exists()) file.delete();
        } catch (Exception ignored) {}
    }

    static synchronized void clear(Context context) {
        try {
            File dir = new File(context.getApplicationContext().getFilesDir(), "history_cache");
            File[] files = dir.listFiles();
            if (files == null) return;
            for (File f : files) {
                if (f.isFile()) f.delete();
            }
        } catch (Exception ignored) {}
    }

    static synchronized void mergeAndPut(Context context, String url, String projectId, String chatId,
            JSONObject compactResponse, boolean reset) {
        if (compactResponse == null) return;
        JSONArray incoming = compactResponse.optJSONArray("events");
        if (incoming == null) return;
        long responseSeq = compactResponse.optLong("lastSeq", 0L);

        JSONArray base = new JSONArray();
        long prevLastSeq = 0L;
        if (!reset) {
            JSONObject existing = get(context, url, projectId, chatId);
            if (existing != null) {
                JSONArray existingEvents = existing.optJSONArray("events");
                if (existingEvents != null) base = existingEvents;
                prevLastSeq = existing.optLong("lastSeq", 0L);
            }
        }

        long maxSeq = 0L;
        for (int i = 0; i < base.length(); i++) {
            JSONObject row = base.optJSONObject(i);
            if (row != null) {
                long s = row.optLong("seq", 0L);
                if (s > maxSeq) maxSeq = s;
            }
        }

        boolean changed = reset;
        for (int i = 0; i < incoming.length(); i++) {
            JSONObject row = incoming.optJSONObject(i);
            if (row == null) continue;
            JSONObject ev = row.optJSONObject("event");
            if (ev == null) continue;
            long seq = row.optLong("seq", 0L);
            if (seq > 0 && maxSeq > 0 && seq <= maxSeq) continue;
            if (seq > maxSeq) maxSeq = seq;
            changed = true;

            if (base.length() > 0) {
                JSONObject last = base.optJSONObject(base.length() - 1);
                JSONObject lastEv = last != null ? last.optJSONObject("event") : null;
                if (isTextAgentChunk(lastEv) && isTextAgentChunk(ev)) {
                    try {
                        JSONObject lastContent = lastEv.getJSONObject("content");
                        lastContent.put("text", lastContent.optString("text", "")
                            + ev.getJSONObject("content").optString("text", ""));
                        if (seq > 0) last.put("seq", seq);
                        continue;
                    } catch (Exception ignored) {}
                }
                String toolId = pureTerminalDeltaToolId(ev);
                if (toolId != null && toolId.equals(pureTerminalDeltaToolId(lastEv))) {
                    try {
                        JSONObject lastDelta = lastEv.getJSONObject("_meta").getJSONObject("terminal_output_delta");
                        JSONObject curDelta = ev.getJSONObject("_meta").getJSONObject("terminal_output_delta");
                        lastDelta.put("data", lastDelta.optString("data", "") + curDelta.optString("data", ""));
                        if (seq > 0) last.put("seq", seq);
                        continue;
                    } catch (Exception ignored) {}
                }
            }
            base.put(row);
        }

        long nextSeq = Math.max(prevLastSeq, Math.max(responseSeq, maxSeq));
        if (!changed && nextSeq == prevLastSeq) return;
        try {
            JSONObject entry = new JSONObject();
            entry.put("v", 3);
            entry.put("lastSeq", nextSeq);
            entry.put("events", base);
            put(context, url, projectId, chatId, entry);
        } catch (Exception ignored) {}
    }

    private static boolean isTextAgentChunk(JSONObject ev) {
        if (ev == null || !"agent_message_chunk".equals(ev.optString("sessionUpdate", ""))) return false;
        JSONObject content = ev.optJSONObject("content");
        return content != null && "text".equals(content.optString("type", ""));
    }

    private static String pureTerminalDeltaToolId(JSONObject ev) {
        if (ev == null || !"tool_call_update".equals(ev.optString("sessionUpdate", ""))) return null;
        if (ev.length() != 3) return null;
        String toolId = ev.optString("toolCallId", "");
        if (toolId.isEmpty()) return null;
        JSONObject meta = ev.optJSONObject("_meta");
        if (meta == null || meta.length() != 1) return null;
        JSONObject delta = meta.optJSONObject("terminal_output_delta");
        if (delta == null || delta.length() != 1 || !(delta.opt("data") instanceof String)) return null;
        return toolId;
    }

    private static void prune(File dir) {
        File[] files = dir.listFiles();
        if (files == null) return;
        long total = 0L;
        int count = 0;
        for (File f : files) {
            if (f.isFile() && f.getName().endsWith(".json")) {
                total += f.length();
                count++;
            }
        }
        if (count <= MAX_FILES && total <= MAX_BYTES) return;
        Arrays.sort(files, new Comparator<File>() {
            @Override public int compare(File a, File b) {
                return Long.compare(a.lastModified(), b.lastModified());
            }
        });
        for (File f : files) {
            if (count <= MAX_FILES && total <= MAX_BYTES) break;
            if (!f.isFile() || !f.getName().endsWith(".json")) continue;
            long len = f.length();
            if (f.delete()) {
                total -= len;
                count--;
            }
        }
    }
}
