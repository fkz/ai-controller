package de.fkz.aicontroller;

import android.content.Context;
import android.content.pm.*;
import java.io.*;
import java.net.*;
import java.security.MessageDigest;
import java.util.Arrays;
import org.json.JSONObject;

final class Updates {
    private static final String BASE = "https://github.com/fkz/ai-controller/releases/";
    private static void download(String path, OutputStream out, int limit) throws IOException {
        HttpURLConnection conn = (HttpURLConnection)new URL(BASE + path).openConnection();
        conn.setConnectTimeout(15000);
        conn.setReadTimeout(30000);
        conn.setUseCaches(false);
        try {
            if (conn.getResponseCode()!=200 || !"https".equals(conn.getURL().getProtocol()))
                throw new IOException("Download fehlgeschlagen");
            try (InputStream input = conn.getInputStream()) {
                byte[] buffer = new byte[16384];
                for (int n; (n=input.read(buffer))!=-1;) {
                    if ((limit-=n)<0) throw new IOException("Datei zu groß");
                    out.write(buffer,0,n);
                }
            }
        } finally { conn.disconnect(); }
    }

    static JSONObject check() throws Exception {
        ByteArrayOutputStream data = new ByteArrayOutputStream();
        download("latest/download/android.json",data,4096);
        JSONObject release = new JSONObject(data.toString("UTF-8"));
        if (release.getLong("code")<=0 || !release.getString("sha256").matches("[a-f0-9]{64}"))
            throw new IOException("Ungültige Versionsdaten");
        release.getString("name");
        return release;
    }

    static synchronized void prepare(Context context, long code) throws Exception {
        PackageManager pm = context.getPackageManager();
        PackageInfo installed = pm.getPackageInfo(context.getPackageName(),PackageManager.GET_SIGNING_CERTIFICATES);
        JSONObject release = check();
        if (code<=installed.getLongVersionCode() || code!=release.getLong("code"))
            throw new IOException("Bitte erneut prüfen");
        File tmp = File.createTempFile("download-", ".apk", context.getCacheDir());
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            try (OutputStream out = new java.security.DigestOutputStream(new FileOutputStream(tmp),digest)) {
                download("download/android-"+code+"/ai-controller.apk",out,64*1024*1024);
            }
            String hash = String.format(java.util.Locale.ROOT,"%064x",new java.math.BigInteger(1,digest.digest()));
            PackageInfo apk = pm.getPackageArchiveInfo(tmp.getPath(),PackageManager.GET_SIGNING_CERTIFICATES);
            if (!hash.equals(release.getString("sha256")) || apk==null ||
                !installed.packageName.equals(apk.packageName) || apk.getLongVersionCode()!=code ||
                apk.signingInfo==null || installed.signingInfo==null ||
                !Arrays.equals(installed.signingInfo.getApkContentsSigners(),apk.signingInfo.getApkContentsSigners()))
                throw new IOException("APK-Prüfung fehlgeschlagen");
            if (!tmp.renameTo(UpdateProvider.file(context))) throw new IOException("Speichern fehlgeschlagen");
        } finally { tmp.delete(); }
    }
}
