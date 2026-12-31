package de.fkz.aicontroller;

import android.app.Activity;
import android.content.ClipData;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.util.Base64;
import android.view.WindowInsets;
import android.webkit.*;
import android.widget.FrameLayout;
import java.io.*;
import java.net.*;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.*;
import org.json.*;

public class MainActivity extends Activity {
    private WebView ui;
    private final ExecutorService pool = Executors.newFixedThreadPool(6);
    // Long-running prompts must not starve polling and question answers.
    private final ExecutorService prompts = Executors.newCachedThreadPool();
    private JSONObject saving;
    private int saveId;
    private int pickImagesId;
    private int updateRequest;
    private long pendingCode;
    private int updateSession = -1;
    private Intent updateConfirmation;
    private int pushPermissionRequest;
    private String pendingDistributor;
    private boolean pendingCompletion;
    private String pendingProjectId;
    private String pendingChatId;
    private ValueCallback<Uri[]> fileChooser;
    private ImageStore imageStore;
    private final List<String> pendingShared = new ArrayList<>();
    private volatile boolean pageLoaded;
    private boolean resumed;
    private boolean pendingRefresh;

    private static final class RawJson {
        final String raw;
        RawJson(String raw) { this.raw = raw; }
        @Override public String toString() { return raw; }
    }

    private void installUpdate(long code) {
        pool.execute(() -> {
            try {
                int sessionId = Updates.prepare(this,code);
                runOnUiThread(() -> {
                    if (isDestroyed() || isFinishing()) {
                        Updates.abandon(this, sessionId);
                        return;
                    }
                    updateSession = sessionId;
                    try {
                        UpdateReceiver.commit(this, sessionId);
                    } catch (Exception e) {
                        Updates.abandon(this, sessionId);
                        finishUpdate("Installation konnte nicht gestartet werden.");
                    }
                });
            } catch (Exception e) {
                runOnUiThread(() -> finishUpdate("Update konnte nicht vorbereitet werden. Bitte erneut prüfen."));
            }
        });
    }

    private void finishUpdate(String error) {
        updateSession = -1;
        updateConfirmation = null;
        finishRequest(updateRequest, null, error);
        updateRequest = 0;
    }

    boolean handleUpdateStatus(int sessionId, int status, Intent result) {
        if (sessionId < 0 || sessionId != updateSession) return false;
        if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
            updateConfirmation = Build.VERSION.SDK_INT >= 33
                ? result.getParcelableExtra(Intent.EXTRA_INTENT, Intent.class)
                : result.getParcelableExtra(Intent.EXTRA_INTENT);
            confirmUpdate();
        } else if (status == PackageInstaller.STATUS_SUCCESS) {
            finishUpdate(null);
        } else if (status == PackageInstaller.STATUS_FAILURE_ABORTED) {
            finishUpdate("Installation abgebrochen.");
        } else {
            finishUpdate("Installation fehlgeschlagen. Bitte erneut prüfen.");
        }
        return true;
    }

    private void confirmUpdate() {
        if (updateConfirmation != null) {
            if (!resumed) return;
            try {
                startActivity(updateConfirmation);
                updateConfirmation = null;
                return;
            } catch (RuntimeException ignored) { /* Cannot launch the system dialog. */ }
        }
        Updates.abandon(this, updateSession);
        finishUpdate("Installationsdialog nicht verfügbar.");
    }

    private void handleNotificationIntent(Intent intent) {
        if (intent == null) return;
        String pid = intent.getStringExtra("projectId");
        boolean completion = intent.getBooleanExtra("openLatestCompletion", false);
        if (!completion && (pid == null || pid.isEmpty())) return;
        intent.removeExtra("openLatestCompletion");
        pendingCompletion = completion;
        String cid = intent.getStringExtra("chatId");
        if (cid == null || cid.isEmpty()) cid = "main";
        intent.removeExtra("projectId");
        intent.removeExtra("chatId");
        pendingProjectId = pid;
        pendingChatId = cid;
        deliverPendingChat();
    }

    private void deliverPendingChat() {
        if (!pageLoaded || isDestroyed()) return;
        if (pendingCompletion) {
            pendingCompletion = false;
            ui.evaluateJavascript("window.openLatestCompletion()", null);
            return;
        }
        if (pendingProjectId == null) return;
        ui.evaluateJavascript("window.openChat(" + JSONObject.quote(pendingProjectId)
            + "," + JSONObject.quote(pendingChatId) + ")", null);
        pendingProjectId = null;
        pendingChatId = null;
    }

    private static void applySystemInsets(android.view.Window window, android.view.View root) {
        if (Build.VERSION.SDK_INT >= 30) {
            window.setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((view, insets) -> {
                android.graphics.Insets edges = insets.getInsets(WindowInsets.Type.systemBars()
                    | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(edges.left, edges.top, edges.right, edges.bottom);
                return WindowInsets.CONSUMED;
            });
        }
    }

    @Override public void onCreate(Bundle bundle) {
        super.onCreate(bundle);
        handleNotificationIntent(getIntent());
        imageStore = new ImageStore(this);
        ui = new WebView(this);
        ui.setBackgroundColor(0xffffffff);
        // WebView padding doesn't reliably move the HTML viewport. Resize the
        // entire WebView, including fixed elements like the project drawer.
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(0xffffffff);
        root.addView(ui, FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT);
        applySystemInsets(getWindow(), root);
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
        ui.getSettings().setAllowFileAccess(false);
        ui.getSettings().setAllowContentAccess(false);
        ui.getSettings().setBlockNetworkLoads(true);
        ui.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView w, WebResourceRequest r) {return true;}
            @Override public void onPageFinished(WebView w, String url) {
                pageLoaded = true;
                deliverPendingChat();
                notifySharedImages();
                if (pendingRefresh && resumed && !isDestroyed()) {
                    pendingRefresh = false;
                    ui.evaluateJavascript("window.refreshNow && window.refreshNow()", null);
                }
            }
        });
        ui.setWebChromeClient(new WebChromeClient() {
            @Override public boolean onShowFileChooser(WebView w, ValueCallback<Uri[]> cb, FileChooserParams params) {
                if (fileChooser != null) fileChooser.onReceiveValue(null);
                fileChooser = cb;
                try {
                    Intent pick = new Intent(Intent.ACTION_OPEN_DOCUMENT)
                        .addCategory(Intent.CATEGORY_OPENABLE)
                        .setType("*/*");
                    startActivityForResult(pick, 12);
                    return true;
                } catch (Exception e) {
                    fileChooser = null;
                    return false;
                }
            }
        });
        ui.addJavascriptInterface(new Bridge(), "Android");
        Push.setUiListener(() -> runOnUiThread(() -> {
            if (!isDestroyed() && ui != null) {
                ui.evaluateJavascript("window.pushStatusChanged && window.pushStatusChanged()", null);
            }
        }));
        Push.setRefreshListener(() -> runOnUiThread(() -> {
            if (isDestroyed() || ui == null) return;
            if (!resumed) {
                pendingRefresh = true;
                return;
            }
            ui.evaluateJavascript("window.refreshNow && window.refreshNow()", null);
        }));
        ui.loadUrl("file:///android_asset/index.html");
        handleShareIntent(getIntent());
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleNotificationIntent(intent);
        handleShareIntent(intent);
    }

    @SuppressWarnings("deprecation")
    private List<Uri> extractSharedUris(Intent intent) {
        List<Uri> uris = new ArrayList<>();
        if (intent == null) return uris;
        String action = intent.getAction();
        String type = intent.getType();
        if (type == null || !type.startsWith("image/")) return uris;
        if (Intent.ACTION_SEND.equals(action)) {
            Uri uri = Build.VERSION.SDK_INT >= 33
                ? intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri.class)
                : (Uri) intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (uri != null) uris.add(uri);
        } else if (Intent.ACTION_SEND_MULTIPLE.equals(action)) {
            ArrayList<Uri> list = Build.VERSION.SDK_INT >= 33
                ? intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri.class)
                : intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if (list != null) uris.addAll(list);
        }
        if (uris.isEmpty() && intent.getClipData() != null) {
            ClipData clip = intent.getClipData();
            for (int i = 0; i < clip.getItemCount(); i++) {
                Uri uri = clip.getItemAt(i).getUri();
                if (uri != null) uris.add(uri);
            }
        }
        return uris;
    }

    private void handleShareIntent(Intent intent) {
        List<Uri> uris = extractSharedUris(intent);
        if (uris.isEmpty()) return;
        // Clear action so configuration changes or relaunches don't re-import.
        intent.setAction(Intent.ACTION_MAIN);
        pool.execute(() -> {
            List<String> imported = new ArrayList<>();
            for (Uri uri : uris) {
                try {
                    JSONObject item = imageStore.importUri(getContentResolver(), uri);
                    imported.add(item.getString("id"));
                } catch (Exception ignored) {}
            }
            if (imported.isEmpty()) return;
            synchronized (pendingShared) {
                pendingShared.addAll(imported);
            }
            notifySharedImages();
        });
    }

    private void notifySharedImages() {
        boolean hasPending;
        synchronized (pendingShared) {
            hasPending = !pendingShared.isEmpty();
        }
        if (!hasPending || !pageLoaded) return;
        runOnUiThread(() -> {
            if (!isDestroyed()) ui.evaluateJavascript("window.onSharedImages&&window.onSharedImages()", null);
        });
    }

    @Override public void onBackPressed() {
        if (!pageLoaded || ui == null) {
            super.onBackPressed();
            return;
        }
        ui.evaluateJavascript("window.chatOverviewBack && window.chatOverviewBack()", handled -> {
            if (!"true".equals(handled) && !isDestroyed() && !isFinishing()) {
                super.onBackPressed();
            }
        });
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        if (updateConfirmation != null) confirmUpdate();
        Push.setForeground(true);
        if (pageLoaded && ui != null && !isDestroyed()) {
            pendingRefresh = false;
            ui.evaluateJavascript("window.refreshNow && window.refreshNow()", null);
        }
    }

    @Override protected void onPause() {
        resumed = false;
        Push.setForeground(false);
        super.onPause();
    }

    private void finishRequest(int id, Object result, String failure) {
        String script = "window.receive("+id+","+(result==null?"null":"JSON.parse("+JSONObject.quote(result.toString())+")")+","+
            (failure==null ? "null" : JSONObject.quote(failure))+")";
        runOnUiThread(() -> { if (!isDestroyed()) ui.evaluateJavascript(script, null); });
    }

    private int speechRequest;
    private Scrib scrib;

    private void enablePush(int id, String distributor) {
        pool.execute(() -> {
            try { finishRequest(id, Push.enable(this, distributor), null); }
            catch (Exception e) { finishRequest(id, null, e.getMessage() != null ? e.getMessage() : "Aktivierung fehlgeschlagen"); }
        });
    }

    @Override public void onRequestPermissionsResult(int code,String[] names,int[] grants) {
        super.onRequestPermissionsResult(code,names,grants);
        if (code==12 && pushPermissionRequest!=0) {
            int reqId = pushPermissionRequest;
            String dist = pendingDistributor;
            pushPermissionRequest = 0;
            pendingDistributor = null;
            if (grants.length>0 && grants[0]==PackageManager.PERMISSION_GRANTED) enablePush(reqId, dist);
            else finishRequest(reqId, null, "Benachrichtigungsberechtigung erforderlich.");
            return;
        }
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
                    } else if (msg.has("historyCache")) {
                        final String action = msg.optString("historyCache", "");
                        final String url = msg.optString("url", "");
                        final String projectId = msg.optString("projectId", "");
                        final String chatId = msg.optString("chatId", "main");
                        final JSONObject data = msg.optJSONObject("data");
                        pool.execute(() -> {
                            try {
                                if ("get".equals(action)) {
                                    String raw = HistoryCache.getRaw(MainActivity.this, url, projectId, chatId);
                                    finishRequest(id, raw == null ? null : new RawJson(raw), null);
                                } else if ("put".equals(action)) {
                                    HistoryCache.put(MainActivity.this, url, projectId, chatId, data);
                                    finishRequest(id, new JSONObject().put("ok", true), null);
                                } else if ("delete".equals(action)) {
                                    HistoryCache.delete(MainActivity.this, url, projectId, chatId);
                                    finishRequest(id, new JSONObject().put("ok", true), null);
                                } else if ("clear".equals(action)) {
                                    HistoryCache.clear(MainActivity.this);
                                    finishRequest(id, new JSONObject().put("ok", true), null);
                                } else {
                                    finishRequest(id, null, null);
                                }
                            } catch (Exception e) { finishRequest(id, null, null); }
                        });
                    } else if (msg.optBoolean("pushStatus")) {
                        pool.execute(() -> {
                            try { finishRequest(id, Push.status(MainActivity.this), null); }
                            catch (Exception e) { finishRequest(id, null, e.getMessage()); }
                        });
                    } else if (msg.has("pushEnable")) {
                        String distributor = msg.optString("pushEnable", "");
                        if (Build.VERSION.SDK_INT >= 33 &&
                            checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                            pushPermissionRequest = id;
                            pendingDistributor = distributor;
                            requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS}, 12);
                        } else {
                            enablePush(id, distributor);
                        }
                    } else if (msg.optBoolean("pushDisable")) {
                        pool.execute(() -> {
                            try { finishRequest(id, Push.disable(MainActivity.this), null); }
                            catch (Exception e) { finishRequest(id, null, e.getMessage()); }
                        });
                    } else if (msg.has("pushSync")) {
                        JSONObject sync = msg.getJSONObject("pushSync");
                        String activePid = sync.isNull("activeProject") ? null : sync.optString("activeProject", null);
                        String activeCid = sync.isNull("activeChat") ? null : sync.optString("activeChat", null);
                        JSONArray list = sync.optJSONArray("projects");
                        Push.setActiveChat(MainActivity.this, activePid, activeCid);
                        pool.execute(() -> {
                            try {
                                if (list != null) Push.syncProjects(MainActivity.this, list, false);
                                Push.syncRegistration(MainActivity.this);
                                finishRequest(id, null, null);
                            } catch (Exception e) { finishRequest(id, null, null); }
                        });
                    } else if (msg.has("pushActive")) {
                        JSONObject active = msg.getJSONObject("pushActive");
                        String activePid = active.isNull("projectId") ? null : active.optString("projectId", null);
                        String activeCid = active.isNull("chatId") ? null : active.optString("chatId", null);
                        Push.setActiveChat(MainActivity.this, activePid, activeCid);
                        finishRequest(id, null, null);
                    } else if (msg.optBoolean("checkUpdate")) {
                        pool.execute(() -> {
                            try { finishRequest(id,Updates.check(),null); }
                            catch (Exception e) { finishRequest(id,null,"Update-Prüfung fehlgeschlagen"); }
                        });
                    } else if (msg.has("installUpdate")) {
                        if (updateRequest != 0) throw new IOException("Update läuft bereits.");
                        long code = msg.getLong("installUpdate");
                        updateRequest = id;
                        try {
                            if (getPackageManager().canRequestPackageInstalls()) installUpdate(code);
                            else {
                                pendingCode=code;
                                startActivityForResult(new Intent(android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                    Uri.parse("package:"+getPackageName())),10);
                            }
                        } catch (RuntimeException e) {
                            finishUpdate("Installation nicht verfügbar.");
                        }
                    } else if (msg.optBoolean("version")) {
                        android.content.pm.PackageInfo info = getPackageManager().getPackageInfo(getPackageName(), 0);
                        finishRequest(id, new JSONObject().put("name", info.versionName)
                            .put("code", info.getLongVersionCode()), null);
                    } else if (msg.has("htmlPreview")) {
                        // Never load generated scripts in the WebView containing the Android bridge.
                        WebView preview = new WebView(MainActivity.this);
                        WebSettings settings = preview.getSettings();
                        settings.setAllowFileAccess(false);
                        settings.setAllowContentAccess(false);
                        settings.setBlockNetworkLoads(true);
                        settings.setJavaScriptEnabled(true);
                        preview.setWebViewClient(new WebViewClient() {
                            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                                return true;
                            }
                        });
                        android.app.Dialog dialog = new android.app.Dialog(MainActivity.this,
                            android.R.style.Theme_Material_Light_NoActionBar);
                        android.widget.LinearLayout layout = new android.widget.LinearLayout(MainActivity.this);
                        layout.setOrientation(android.widget.LinearLayout.VERTICAL);
                        android.widget.Button close = new android.widget.Button(MainActivity.this);
                        close.setText("Vorschau schließen");
                        close.setOnClickListener(v -> dialog.dismiss());
                        layout.addView(close);
                        layout.addView(preview, new android.widget.LinearLayout.LayoutParams(-1, 0, 1));
                        applySystemInsets(dialog.getWindow(), layout);
                        dialog.setContentView(layout);
                        dialog.setOnDismissListener(d -> { layout.removeView(preview); preview.destroy(); });
                        dialog.show();
                        layout.requestApplyInsets();
                        preview.loadData(Base64.encodeToString(msg.getString("htmlPreview").getBytes("UTF-8"),
                            Base64.NO_WRAP), "text/html;charset=utf-8", "base64");
                        finishRequest(id, null, null);
                    } else if (msg.has("external")) {
                        Uri uri=Uri.parse(msg.getString("external"));
                        if (!("https".equals(uri.getScheme()) || "http".equals(uri.getScheme())) || uri.getHost()==null)
                            throw new IOException("Ungültiger Link");
                        startActivity(new Intent(Intent.ACTION_VIEW, uri));
                        finishRequest(id, null, null);
                    } else if (msg.optBoolean("login")) {
                        startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse("https://auth.openai.com/codex/device")));
                        finishRequest(id, null, null);
                    } else if (msg.has("images")) {
                        String action = msg.getString("images");
                        if ("pick".equals(action)) {
                            if (pickImagesId != 0) throw new IOException("Bildauswahl bereits geöffnet");
                            pickImagesId = id;
                            Intent pick = new Intent(Intent.ACTION_OPEN_DOCUMENT)
                                .addCategory(Intent.CATEGORY_OPENABLE)
                                .setType("image/*")
                                .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                            startActivityForResult(pick, 13);
                        } else if ("list".equals(action)) {
                            pool.execute(() -> {
                                try { finishRequest(id, imageStore.list(), null); }
                                catch (Exception e) { finishRequest(id, null, e.getMessage()); }
                            });
                        } else if ("preview".equals(action)) {
                            String imageId = msg.getString("id");
                            pool.execute(() -> {
                                try { finishRequest(id, imageStore.preview(imageId), null); }
                                catch (Exception e) { finishRequest(id, null, e.getMessage()); }
                            });
                        } else if ("pendingShared".equals(action)) {
                            pool.execute(() -> {
                                try {
                                    List<String> ids;
                                    synchronized (pendingShared) {
                                        ids = new ArrayList<>(pendingShared);
                                        pendingShared.clear();
                                    }
                                    JSONArray out = new JSONArray();
                                    for (String itemId : ids) {
                                        JSONObject item = imageStore.get(itemId);
                                        if (item != null) out.put(item);
                                    }
                                    finishRequest(id, out, null);
                                } catch (Exception e) { finishRequest(id, null, e.getMessage()); }
                            });
                        } else if ("delete".equals(action)) {
                            String imageId = msg.getString("id");
                            pool.execute(() -> {
                                try {
                                    imageStore.delete(imageId);
                                    finishRequest(id, new JSONObject().put("ok", true), null);
                                } catch (Exception e) { finishRequest(id, null, e.getMessage()); }
                            });
                        } else if ("import".equals(action)) {
                            String data = msg.getString("data");
                            String name = msg.optString("name", "");
                            pool.execute(() -> {
                                try {
                                    byte[] raw = Base64.decode(data, Base64.DEFAULT);
                                    finishRequest(id, imageStore.importBytes(raw, name), null);
                                } catch (Exception e) { finishRequest(id, null, e.getMessage()); }
                            });
                        } else {
                            throw new IOException("Unbekannte Bildaktion");
                        }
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
            if (updateRequest == 0) return;
            if (getPackageManager().canRequestPackageInstalls()) installUpdate(pendingCode);
            else finishUpdate("Installation nicht erlaubt");
            return;
        }
        if (requestCode==12 && fileChooser!=null) {
            Uri[] picked = (resultCode==RESULT_OK && data!=null && data.getData()!=null)
                ? new Uri[]{data.getData()} : null;
            fileChooser.onReceiveValue(picked);
            fileChooser=null;
            return;
        }
        if (requestCode==9 && saving!=null) {
            if (resultCode==RESULT_OK && data!=null && data.getData()!=null) execute(saveId,saving,data.getData());
            else finishRequest(saveId,null,null);
            saving=null;
        }
        if (requestCode==13 && pickImagesId!=0) {
            int reqId = pickImagesId;
            pickImagesId = 0;
            if (resultCode!=RESULT_OK || data==null) {
                finishRequest(reqId, new JSONArray(), null);
                return;
            }
            List<Uri> uris = new ArrayList<>();
            if (data.getClipData() != null) {
                ClipData clip = data.getClipData();
                for (int i = 0; i < clip.getItemCount(); i++) {
                    Uri u = clip.getItemAt(i).getUri();
                    if (u != null) uris.add(u);
                }
            } else if (data.getData() != null) {
                uris.add(data.getData());
            }
            pool.execute(() -> {
                try {
                    JSONArray imported = new JSONArray();
                    String lastError = null;
                    for (Uri uri : uris) {
                        try {
                            imported.put(imageStore.importUri(getContentResolver(), uri));
                        } catch (Exception e) { lastError = e.getMessage(); }
                    }
                    if (imported.length() == 0 && lastError != null) finishRequest(reqId, null, lastError);
                    else finishRequest(reqId, imported, null);
                } catch (Exception e) { finishRequest(reqId, null, e.getMessage()); }
            });
        }
    }

    private synchronized JSONObject credentials(JSONObject msg) throws Exception {
        String action=msg.getString("vault");
        if ("forget".equals(action)) {
            try { Push.disable(this); } catch (Exception ignored) {}
            HistoryCache.clear(this);
            Vault.forget(this);
            return null;
        }
        if ("load".equals(action)) return Vault.load(this);
        Vault.save(this, msg.getJSONObject("data"));
        Push.syncRegistration(this);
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
                if (!msg.optString("uploadImage").isEmpty()) {
                    String localId = msg.getString("uploadImage");
                    JSONObject meta = imageStore.getMeta(localId);
                    if (meta == null) throw new IOException("Bild im App-Bereich nicht gefunden");
                    File file = imageStore.getFile(localId);
                    conn.setDoOutput(true);
                    conn.setRequestProperty("Content-Type", meta.getString("mimeType"));
                    String encodedName = URLEncoder.encode(meta.optString("name", "bild"), "UTF-8").replace("+", "%20");
                    conn.setRequestProperty("X-Image-Name", encodedName);
                    conn.setFixedLengthStreamingMode(file.length());
                    try (InputStream src = new FileInputStream(file); OutputStream out = conn.getOutputStream()) {
                        byte[] buf = new byte[32768];
                        int count;
                        while ((count = src.read(buf)) != -1) out.write(buf, 0, count);
                    }
                } else if (!msg.isNull("body")) {
                    conn.setDoOutput(true);
                    conn.setRequestProperty("Content-Type","application/json");
                    try (OutputStream out=conn.getOutputStream()) {
                        out.write(msg.getJSONObject("body").toString().getBytes("UTF-8"));
                    }
                }
                int status=conn.getResponseCode();
                if (status<200 || status>=300) {
                    String detail=null;
                    try (InputStream err=conn.getErrorStream()) {
                        if (err!=null) {
                            ByteArrayOutputStream out=new ByteArrayOutputStream();
                            byte[] buf=new byte[4096];
                            int count;
                            while ((count=err.read(buf))!=-1 && out.size()<8192) out.write(buf,0,count);
                            String body=out.toString("UTF-8").trim();
                            if (!body.isEmpty()) {
                                try { detail=new JSONObject(body).optString("error",""); } catch (Exception ignored) {}
                                if (detail==null || detail.isEmpty()) {
                                    String flat=body.replaceAll("\\s+"," ");
                                    detail=flat.length()>200?flat.substring(0,200)+"…":flat;
                                }
                            }
                        }
                    } catch (Exception ignored) {}
                    throw new IOException(status==401?"Controller-Token ungültig":detail!=null&&!detail.isEmpty()?"HTTP "+status+" "+detail:"HTTP "+status);
                }
                if (msg.optBoolean("binaryDataUrl")) {
                    String contentType = conn.getContentType();
                    if (contentType == null) contentType = "";
                    int semi = contentType.indexOf(';');
                    if (semi >= 0) contentType = contentType.substring(0, semi);
                    contentType = contentType.trim().toLowerCase();
                    if (!contentType.startsWith("image/")) throw new IOException("Ungültiger Bildinhalt");
                    ByteArrayOutputStream raw = new ByteArrayOutputStream();
                    try (InputStream in = conn.getInputStream()) {
                        byte[] buf = new byte[32768];
                        int count, total = 0;
                        while ((count = in.read(buf)) != -1) {
                            total += count;
                            if (total > ImageStore.MAX_IMAGE_BYTES) throw new IOException("Bild zu groß");
                            raw.write(buf, 0, count);
                        }
                    }
                    String b64 = Base64.encodeToString(raw.toByteArray(), Base64.NO_WRAP);
                    finishRequest(id, new JSONObject().put("dataUrl", "data:" + contentType + ";base64," + b64), null);
                    return;
                }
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
        if (updateConfirmation != null) Updates.abandon(this, updateSession);
        resumed = false;
        pendingRefresh = false;
        Push.setUiListener(null);
        Push.setRefreshListener(null);
        Push.setForeground(false);
        if (fileChooser!=null) { fileChooser.onReceiveValue(null); fileChooser=null; }
        prompts.shutdownNow();
        pool.shutdownNow();
        ui.destroy();
        super.onDestroy();
    }
}
