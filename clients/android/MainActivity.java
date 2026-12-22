package de.fkz.aicontroller;

import android.app.Activity;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.security.KeyStore;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.spec.GCMParameterSpec;
import android.content.Intent;

import android.net.Uri;
import android.os.Bundle;
import android.view.WindowInsets;
import android.webkit.*;
import android.widget.FrameLayout;
import java.io.*;
import java.net.*;
import java.util.concurrent.*;
import org.json.*;

public class MainActivity extends Activity {
    private WebView ui;
    private final ExecutorService pool = Executors.newFixedThreadPool(6);
    // Long-running prompts must not starve polling and question answers.
    private final ExecutorService prompts = Executors.newCachedThreadPool();
    private JSONObject saving;
    private int saveId;
    private int permissionRequest;
    private long pendingCode;

    private void installUpdate(int id, long code) {
        pool.execute(() -> {
            try {
                Updates.prepare(this,code);
                runOnUiThread(() -> {
                    if (isDestroyed()) return;
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW)
                            .setDataAndType(UpdateProvider.APK, UpdateProvider.MIME)
                            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION));
                        finishRequest(id,null,null);
                    } catch (Exception e) { finishRequest(id,null,"Installer nicht verfügbar"); }
                });
            } catch (Exception e) { finishRequest(id,null,"Download oder Prüfung fehlgeschlagen. Bitte erneut prüfen."); }
        });
    }


    @Override public void onCreate(Bundle bundle) {
        super.onCreate(bundle);
        ui = new WebView(this);
        ui.setBackgroundColor(0xffffffff);
        // WebView padding doesn't reliably move the HTML viewport. Resize the
        // entire WebView, including fixed elements like the project drawer.
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(0xffffffff);
        root.addView(ui, FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT);
        if (android.os.Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((view, insets) -> {
                android.graphics.Insets edges = insets.getInsets(WindowInsets.Type.systemBars()
                    | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(edges.left, edges.top, edges.right, edges.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        setContentView(root);
        if (android.os.Build.VERSION.SDK_INT >= 30) {
            android.view.WindowInsetsController bars = getWindow().getInsetsController();
            if (bars != null) {
                int light = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                    | android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                bars.setSystemBarsAppearance(light, light);
            }
        }
        root.requestApplyInsets();
        ui.getSettings().setDomStorageEnabled(true);
        ui.getSettings().setJavaScriptEnabled(true);
        ui.getSettings().setDomStorageEnabled(true);
        ui.getSettings().setAllowFileAccess(false);
        ui.getSettings().setAllowContentAccess(false);
        ui.getSettings().setBlockNetworkLoads(true);
        ui.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView w, WebResourceRequest r) {return true;}
        });
        ui.addJavascriptInterface(new Bridge(), "Android");
        ui.loadUrl("file:///android_asset/index.html");
    }

    private void finishRequest(int id, Object result, String failure) {
        String script = "window.receive("+id+","+(result==null?"null":"JSON.parse("+JSONObject.quote(result.toString())+")")+","+
            (failure==null ? "null" : JSONObject.quote(failure))+")";
        runOnUiThread(() -> { if (!isDestroyed()) ui.evaluateJavascript(script, null); });
    }

    private int speechRequest;
    private Scrib scrib;

    @Override public void onRequestPermissionsResult(int code,String[] names,int[] grants) {
        super.onRequestPermissionsResult(code,names,grants);
        if (code!=11 || speechRequest==0) return;
        if (grants.length>0 && grants[0]==0) recordSpeech();
        else {
            finishRequest(speechRequest,null,"Mikrofonzugriff erforderlich.");
            speechRequest=0;
        }
    }

    private void recordSpeech() {
        int id=speechRequest;
        scrib=new Scrib(this,(state,words)->ui.evaluateJavascript(
            "window.speechProgress("+id+","+JSONObject.quote(state)+","+JSONObject.quote(words)+")",null),
            (text,error)->{
            finishRequest(speechRequest,text==null ? null : JSONObject.quote(text),error);
            speechRequest=0;
            scrib=null;
        });
        scrib.start();
    }

    @Override protected void onStop() {
        if (scrib!=null) scrib.finish(null,null);
        super.onStop();
    }

    public class Bridge {
        @JavascriptInterface public void request(int id, String json) {
            runOnUiThread(() -> {
                try {
                    JSONObject msg = new JSONObject(json);
                    if (msg.has("stopSpeech")) {
                        if (scrib==null && msg.optBoolean("cancel") && speechRequest==msg.getInt("stopSpeech")) {
                            finishRequest(speechRequest,null,null);
                            speechRequest=0;
                        }
                        if (scrib!=null && speechRequest==msg.getInt("stopSpeech")) {
                            if (msg.optBoolean("cancel")) scrib.finish(null,null);
                            else scrib.stop();
                        }
                        finishRequest(id,null,null);
                    } else if (msg.optBoolean("dictate")) {
                        if (speechRequest!=0) throw new IOException("Diktat läuft bereits");
                        speechRequest=id;
                        if (checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)==0) recordSpeech();
                        else requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO},11);
                    } else if (msg.optBoolean("checkUpdate")) {
                        pool.execute(() -> {
                            try { finishRequest(id,Updates.check(),null); }
                            catch (Exception e) { finishRequest(id,null,"Update-Prüfung fehlgeschlagen"); }
                        });
                    } else if (msg.has("installUpdate")) {
                        long code = msg.getLong("installUpdate");
                        if (getPackageManager().canRequestPackageInstalls()) installUpdate(id,code);
                        else {
                            permissionRequest=id;
                            pendingCode=code;
                            startActivityForResult(new Intent(android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                Uri.parse("package:"+getPackageName())),10);
                        }
                    } else if (msg.optBoolean("version")) {
                        android.content.pm.PackageInfo info = getPackageManager().getPackageInfo(getPackageName(), 0);
                        finishRequest(id, new JSONObject().put("name", info.versionName)
                            .put("code", info.getLongVersionCode()), null);
                    } else if (msg.has("external")) {
                        Uri uri=Uri.parse(msg.getString("external"));
                        if (!("https".equals(uri.getScheme()) || "http".equals(uri.getScheme())) || uri.getHost()==null)
                            throw new IOException("Ungültiger Link");
                        startActivity(new Intent(Intent.ACTION_VIEW, uri));
                        finishRequest(id, null, null);
                    } else if (msg.optBoolean("login")) {
                        startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse("https://auth.openai.com/codex/device")));
                        finishRequest(id, null, null);
                    } else if (!msg.optString("download").isEmpty()) {
                        if (saving!=null) throw new IOException("Speicherdialog bereits geöffnet");
                        saving=msg;
                        saveId=id;
                        Intent save=new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                            .setType("application/octet-stream").putExtra(Intent.EXTRA_TITLE,msg.getString("download"));
                        startActivityForResult(save, 9);
                    } else execute(id,msg,null);
                } catch (Exception e) { finishRequest(id,null,e.getMessage()); }
            });
        }
    }

    @Override protected void onActivityResult(int requestCode,int resultCode,Intent data) {
        super.onActivityResult(requestCode,resultCode,data);
        if (requestCode==10) {
            if (getPackageManager().canRequestPackageInstalls()) installUpdate(permissionRequest,pendingCode);
            else finishRequest(permissionRequest,null,"Installation nicht erlaubt");
            return;
        }
        if (requestCode==9 && saving!=null) {
            if (resultCode==RESULT_OK && data!=null && data.getData()!=null) execute(saveId,saving,data.getData());
            else finishRequest(saveId,null,null);
            saving=null;
        }
    }

    private synchronized JSONObject credentials(JSONObject msg) throws Exception {
        String action=msg.getString("vault");
        android.content.SharedPreferences prefs=getSharedPreferences("controller", MODE_PRIVATE);
        if ("forget".equals(action)) {
            if (!prefs.edit().clear().commit()) throw new IOException("Löschen fehlgeschlagen");
            return null;
        }
        boolean load="load".equals(action);
        if (load && !prefs.contains("data")) return null;
        String alias="controller";
        KeyStore store=KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (!load && !store.containsAlias(alias)) {
            KeyGenerator generator=KeyGenerator.getInstance("AES","AndroidKeyStore");
            generator.init(new KeyGenParameterSpec.Builder(alias,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
            generator.generateKey();
        }
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
        if (load) {
            byte[] iv=Base64.decode(prefs.getString("iv",""),Base64.NO_WRAP);
            cipher.init(Cipher.DECRYPT_MODE,store.getKey(alias,null),new GCMParameterSpec(128,iv));
            byte[] data=Base64.decode(prefs.getString("data",""),Base64.NO_WRAP);
            return new JSONObject(new String(cipher.doFinal(data),"UTF-8"));
        }
        cipher.init(Cipher.ENCRYPT_MODE,store.getKey(alias,null));
        byte[] data=cipher.doFinal(msg.getJSONObject("data").toString().getBytes("UTF-8"));
        if (!prefs.edit().putString("iv",Base64.encodeToString(cipher.getIV(),Base64.NO_WRAP))
                .putString("data",Base64.encodeToString(data,Base64.NO_WRAP)).commit())
            throw new IOException("Speichern fehlgeschlagen");
        return null;
    }

    private void execute(int id,JSONObject msg,Uri target) {
        ExecutorService executor = msg.optString("path").endsWith("/chat") ? prompts : pool;
        executor.execute(() -> {
            HttpURLConnection conn=null;
            try {
                if (msg.has("vault")) {
                    try { finishRequest(id,credentials(msg),null); }
                    catch (Exception e) { finishRequest(id,null,"Zugriff auf gespeicherte Anmeldung fehlgeschlagen"); }
                    return;
                }
                URL base=new URL(msg.getString("url"));
                String route=msg.getString("path");
                if (!base.getProtocol().equals("https") || base.getHost().isEmpty() ||
                    base.getUserInfo()!=null || !base.getFile().isEmpty() || base.getRef()!=null ||
                    !route.startsWith("/projects")) throw new IOException("HTTPS-Adresse ohne Pfad angeben");
                conn=(HttpURLConnection)new URL(base,route).openConnection();
                conn.setInstanceFollowRedirects(false);
                conn.setUseCaches(false);
                conn.setConnectTimeout(15000);
                conn.setReadTimeout(3600000);
                conn.setRequestProperty("Authorization","Bearer "+msg.getString("token"));
                if (!msg.isNull("body")) {
                    conn.setDoOutput(true);
                    conn.setRequestProperty("Content-Type","application/json");
                    try (OutputStream out=conn.getOutputStream()) {
                        out.write(msg.getJSONObject("body").toString().getBytes("UTF-8"));
                    }
                }
                int status=conn.getResponseCode();
                if (status<200 || status>=300) throw new IOException(status==401?"Controller-Token ungültig":"HTTP "+status);
                ByteArrayOutputStream text=new ByteArrayOutputStream();
                try(InputStream in=conn.getInputStream();
                    OutputStream out=target==null?text:getContentResolver().openOutputStream(target,"wt")) {
                    byte[] buf=new byte[32768];
                    int count;
                    while ((count=in.read(buf))!=-1) out.write(buf,0,count);
                }
                Object result = target==null ? new JSONTokener(text.toString("UTF-8")).nextValue() : null;
                if(result!=null && !(result instanceof JSONObject || result instanceof JSONArray))
                    throw new IOException("Ungültige Serverantwort");
                finishRequest(id,result,null);
            } catch (Exception ex) {finishRequest(id,null,ex.toString());}
            finally { if(conn!=null)conn.disconnect(); }
        });
    }
    @Override protected void onDestroy() {
        prompts.shutdownNow();
        pool.shutdownNow();
        ui.destroy();
        super.onDestroy();
    }
}
