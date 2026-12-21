package de.fkz.aicontroller;

import android.content.*;
import android.database.*;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import java.io.*;

// Only the installer receives a temporary read grant for the verified APK.
public final class UpdateProvider extends ContentProvider {
    static final Uri APK = Uri.parse("content://de.fkz.aicontroller.update/update.apk");
    static final String MIME = "application/vnd.android.package-archive";
    static File file(Context context) { return new File(context.getCacheDir(), "update.apk"); }

    public boolean onCreate() { return true; }
    public String getType(Uri uri) { return APK.equals(uri) ? MIME : null; }
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!APK.equals(uri) || !"r".equals(mode)) throw new FileNotFoundException();
        return ParcelFileDescriptor.open(file(getContext()), ParcelFileDescriptor.MODE_READ_ONLY);
    }
    public Cursor query(Uri uri, String[] projection, String selection, String[] args, String order) {
        if (!APK.equals(uri)) return null;
        String[] columns = projection != null ? projection :
            new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
        MatrixCursor cursor = new MatrixCursor(columns);
        MatrixCursor.RowBuilder row = cursor.newRow();
        for (String column : columns) {
            if (OpenableColumns.DISPLAY_NAME.equals(column)) row.add("update.apk");
            else if (OpenableColumns.SIZE.equals(column)) row.add(file(getContext()).length());
            else row.add(null);
        }
        return cursor;
    }
    public Uri insert(Uri uri, ContentValues values) { throw new UnsupportedOperationException(); }
    public int delete(Uri uri, String where, String[] args) { throw new UnsupportedOperationException(); }
    public int update(Uri uri, ContentValues values, String where, String[] args) { throw new UnsupportedOperationException(); }
}
