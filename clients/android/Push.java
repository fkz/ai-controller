package de.fkz.aicontroller;

import android.app.BroadcastOptions;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.graphics.drawable.Icon;
import android.os.Build;
import android.util.Base64;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;

final class Push {
    static final String ACTION_REGISTER = "org.unifiedpush.android.distributor.REGISTER";
    static final String ACTION_UNREGISTER = "org.unifiedpush.android.distributor.UNREGISTER";
    static final String ACTION_MESSAGE_ACK = "org.unifiedpush.android.distributor.MESSAGE_ACK";
    static final String ACTION_NEW_ENDPOINT = "org.unifiedpush.android.connector.NEW_ENDPOINT";
    static final String ACTION_REGISTRATION_FAILED = "org.unifiedpush.android.connector.REGISTRATION_FAILED";
    static final String ACTION_UNREGISTERED = "org.unifiedpush.android.connector.UNREGISTERED";
    static final String ACTION_MESSAGE = "org.unifiedpush.android.connector.MESSAGE";
    static final String ACTION_NOTIFY_ACTION = "de.fkz.aicontroller.ACTION_NOTIFY_ACTION";

    private static final String PREFS = "push";
    private static final String CHANNEL_QUESTIONS = "questions";
    private static final String CHANNEL_COMPLETED = "completed";
    private static final int FALLBACK_ID = 1000;
    private static final int TEST_ID = 1001;

    private static volatile Runnable uiListener;
    private static volatile Runnable refreshListener;
    private static volatile boolean foreground;
    private static volatile String activeProject;
    private static volatile String activeChat;

    private static final class HttpStatusException extends IOException {
        final int status;
        HttpStatusException(int status, String message) {
            super(message);
            this.status = status;
        }
    }

    private static final class NotifyAction {
        final String label;
        final String type;
        final String payloadJson;
        NotifyAction(String label, String type, String payloadJson) {
            this.label = label;
            this.type = type;
            this.payloadJson = payloadJson;
        }
    }

    static void setUiListener(Runnable listener) {
        uiListener = listener;
    }

    static void setRefreshListener(Runnable listener) {
        refreshListener = listener;
    }

    private static void notifyRefresh() {
        Runnable listener = refreshListener;
        if (listener != null) listener.run();
    }

    static void setForeground(boolean isForeground) {
        foreground = isForeground;
    }

    static void setActiveChat(Context context, String projectId, String chatId) {
        activeProject = projectId;
        activeChat = chatId;
        if (foreground && projectId != null && chatId != null) {
            String key = projectId + "/" + chatId;
            NotificationManager nm = (NotificationManager) context.getApplicationContext()
                .getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) nm.cancel(notificationId(key));
        }
    }

    private static void notifyUi() {
        Runnable listener = uiListener;
        if (listener != null) listener.run();
    }

    private static SharedPreferences prefs(Context context) {
        return context.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static boolean hasNotificationPermission(Context context) {
        if (Build.VERSION.SDK_INT >= 33) {
            return context.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)
                == PackageManager.PERMISSION_GRANTED;
        }
        NotificationManager nm = (NotificationManager) context.getApplicationContext()
            .getSystemService(Context.NOTIFICATION_SERVICE);
        return nm == null || nm.areNotificationsEnabled();
    }

    static JSONArray distributors(Context context) {
        JSONArray result = new JSONArray();
        PackageManager pm = context.getPackageManager();
        List<ResolveInfo> list = pm.queryBroadcastReceivers(new Intent(ACTION_REGISTER), 0);
        Set<String> seen = new HashSet<String>();
        for (ResolveInfo info : list) {
            if (info.activityInfo == null || info.activityInfo.packageName == null) continue;
            String pkg = info.activityInfo.packageName;
            if (!seen.add(pkg)) continue;
            CharSequence label = info.loadLabel(pm);
            JSONObject item = new JSONObject();
            try {
                item.put("package", pkg);
                item.put("label", label != null && label.length() > 0 ? label.toString() : pkg);
                result.put(item);
            } catch (Exception ignored) {}
        }
        return result;
    }

    static synchronized JSONObject status(Context context) throws Exception {
        SharedPreferences p = prefs(context);
        JSONObject info = new JSONObject();
        info.put("enabled", p.getBoolean("enabled", false));
        info.put("state", p.getString("state", "unregistered"));
        info.put("distributor", p.getString("distributor", ""));
        info.put("hasEndpoint", !p.getString("endpoint", "").isEmpty());
        info.put("token", p.getString("token", ""));
        info.put("error", p.getString("error", ""));
        info.put("permission", hasNotificationPermission(context));
        info.put("distributors", distributors(context));
        return info;
    }

    private static void sendDistributorBroadcast(Context context, Intent intent) {
        if (Build.VERSION.SDK_INT >= 34) {
            context.sendBroadcast(intent, null,
                BroadcastOptions.makeBasic().setShareIdentityEnabled(true).toBundle());
        } else {
            context.sendBroadcast(intent);
        }
    }

    static JSONObject enable(Context context, String distributor) throws Exception {
        Context app = context.getApplicationContext();
        ensureChannels(app);
        JSONArray available = distributors(app);
        String chosen = distributor == null ? "" : distributor.trim();
        boolean valid = false;
        for (int i = 0; i < available.length(); i++) {
            String pkg = available.getJSONObject(i).getString("package");
            if (chosen.isEmpty()) chosen = pkg;
            if (pkg.equals(chosen)) {
                valid = true;
                break;
            }
        }
        if (!valid) throw new IOException("Kein UnifiedPush-Distributor gefunden.");
        String previousDistributor;
        String previousToken;
        boolean switched;
        String token;
        synchronized (Push.class) {
            SharedPreferences p = prefs(app);
            previousDistributor = p.getString("distributor", "");
            previousToken = p.getString("token", "");
            switched = !previousDistributor.isEmpty() && !previousDistributor.equals(chosen);
            token = (previousToken.isEmpty() || switched) ? UUID.randomUUID().toString() : previousToken;
            SharedPreferences.Editor editor = p.edit()
                .putBoolean("enabled", true)
                .putString("distributor", chosen)
                .putString("token", token)
                .putString("state", "registering")
                .putString("error", "");
            if (switched) editor.putString("endpoint", "").putString("registeredUrl", "");
            editor.apply();
        }
        if (switched && !previousToken.isEmpty()) {
            sendUnregister(app, previousDistributor, previousToken);
            try { unregisterOnController(app, previousToken); } catch (Exception ignored) {}
        }
        sendRegister(app, chosen, token);
        notifyUi();
        return status(app);
    }

    static void sendRegister(Context context, String distributor, String token) {
        Context app = context.getApplicationContext();
        Intent intent = new Intent(ACTION_REGISTER);
        intent.setPackage(distributor);
        intent.putExtra("token", token);
        intent.putExtra("application", app.getPackageName());
        intent.putExtra("message", "Controller");
        PendingIntent pi = PendingIntent.getBroadcast(app, 0,
            new Intent(app, PushReceiver.class), PendingIntent.FLAG_IMMUTABLE);
        intent.putExtra("pi", pi);
        sendDistributorBroadcast(app, intent);
    }

    private static void sendUnregister(Context context, String distributor, String token) {
        Intent intent = new Intent(ACTION_UNREGISTER);
        intent.setPackage(distributor);
        intent.putExtra("token", token);
        sendDistributorBroadcast(context.getApplicationContext(), intent);
    }

    static void sendAck(Context context, String token, String messageId) {
        String distributor = prefs(context).getString("distributor", "");
        if (distributor.isEmpty() || messageId == null || messageId.isEmpty()) return;
        Intent intent = new Intent(ACTION_MESSAGE_ACK);
        intent.setPackage(distributor);
        intent.putExtra("token", token);
        intent.putExtra("id", messageId);
        sendDistributorBroadcast(context.getApplicationContext(), intent);
    }

    static JSONObject disable(Context context) throws Exception {
        Context app = context.getApplicationContext();
        String distributor;
        String token;
        synchronized (Push.class) {
            SharedPreferences p = prefs(app);
            distributor = p.getString("distributor", "");
            token = p.getString("token", "");
            p.edit()
                .putBoolean("enabled", false)
                .putString("state", "unregistered")
                .putString("endpoint", "")
                .putString("registeredUrl", "")
                .putString("error", "")
                .remove("notified")
                .remove("fallbackActive")
                .apply();
        }
        if (!distributor.isEmpty() && !token.isEmpty()) sendUnregister(app, distributor, token);
        clearAllNotifications(app);
        if (!token.isEmpty()) {
            try { unregisterOnController(app, token); } catch (Exception ignored) {}
        }
        notifyUi();
        return status(app);
    }

    static void onNewEndpoint(Context context, String token, String endpoint) {
        Context app = context.getApplicationContext();
        synchronized (Push.class) {
            SharedPreferences p = prefs(app);
            if (!p.getBoolean("enabled", false) || !token.equals(p.getString("token", ""))) return;
            if (endpoint == null || !endpoint.startsWith("https://")) {
                p.edit().putString("state", "error").putString("error", "Ungültiger Push-Endpunkt").apply();
                notifyUi();
                return;
            }
            p.edit()
                .putString("endpoint", endpoint)
                .putString("state", "registering")
                .putString("error", "")
                .apply();
        }
        notifyUi();
        registerEndpointOnController(app, token, endpoint);
    }

    static void onRegistrationFailed(Context context, String token, String reason) {
        Context app = context.getApplicationContext();
        synchronized (Push.class) {
            SharedPreferences p = prefs(app);
            if (!token.equals(p.getString("token", ""))) return;
            String msg = reason != null && !reason.trim().isEmpty() ? reason.trim() : "Registrierung fehlgeschlagen";
            p.edit().putString("state", "error").putString("error", msg).apply();
        }
        notifyUi();
    }

    static void onUnregistered(Context context, String token) {
        Context app = context.getApplicationContext();
        synchronized (Push.class) {
            SharedPreferences p = prefs(app);
            if (!token.equals(p.getString("token", ""))) return;
            p.edit()
                .putBoolean("enabled", false)
                .putString("state", "unregistered")
                .putString("endpoint", "")
                .putString("registeredUrl", "")
                .putString("error", "")
                .apply();
        }
        try { unregisterOnController(app, token); } catch (Exception ignored) {}
        notifyUi();
    }

    static void syncRegistration(Context context) {
        Context app = context.getApplicationContext();
        boolean enabled;
        String token;
        String endpoint;
        String distributor;
        String registeredUrl;
        String state;
        synchronized (Push.class) {
            SharedPreferences p = prefs(app);
            enabled = p.getBoolean("enabled", false);
            token = p.getString("token", "");
            endpoint = p.getString("endpoint", "");
            distributor = p.getString("distributor", "");
            registeredUrl = p.getString("registeredUrl", "");
            state = p.getString("state", "unregistered");
        }
        if (!enabled || token.isEmpty()) return;
        if (endpoint.isEmpty()) {
            if (!distributor.isEmpty()) sendRegister(app, distributor, token);
            return;
        }
        try {
            JSONObject creds = Vault.load(app);
            if (creds == null) return;
            String url = creds.optString("url", "");
            SharedPreferences registration = prefs(app);
            boolean upgrade = !registration.getBoolean("webPush", false)
                && registration.getLong("retryUpgrade", 0) <= System.currentTimeMillis();
            if (upgrade || !url.equals(registeredUrl) || !"registered".equals(state)) {
                registerEndpointOnController(app, token, endpoint);
            }
        } catch (Exception ignored) {}
    }

    private static void registerEndpointOnController(Context context, String token, String endpoint) {
        try {
            JSONObject creds = Vault.load(context);
            if (creds == null) {
                synchronized (Push.class) {
                    prefs(context).edit().putString("state", "registering").putString("error", "").apply();
                }
                notifyUi();
                return;
            }
            JSONObject body = new JSONObject();
            body.put("action", "register");
            body.put("token", token);
            body.put("endpoint", endpoint);
            JSONObject keys = Vault.pushKeys(context, creds.getString("url"), token);
            byte[] pub = Base64.decode(keys.getString("pub"), Base64.NO_WRAP);
            body.put("subscription", new JSONObject()
                .put("public", Base64.encodeToString(WebPush.point(pub), Base64.NO_WRAP))
                .put("auth", keys.getString("auth")));
            JSONObject response = (JSONObject) apiRequest(creds, "/projects/push", body);
            synchronized (Push.class) {
                SharedPreferences p = prefs(context);
                if (token.equals(p.getString("token", "")) && endpoint.equals(p.getString("endpoint", ""))) {
                    p.edit()
                        .putBoolean("webPush", response.optBoolean("webPush"))
                        .putLong("retryUpgrade", System.currentTimeMillis() + 300000L)
                        .putString("state", "registered")
                        .putString("registeredUrl", creds.getString("url"))
                        .putString("error", "")
                        .apply();
                }
            }
        } catch (Exception e) {
            synchronized (Push.class) {
                SharedPreferences p = prefs(context);
                if (token.equals(p.getString("token", ""))) {
                    p.edit()
                        .putString("state", "error")
                        .putString("error", e.getMessage() != null ? e.getMessage() : "Registrierung am Controller fehlgeschlagen")
                        .apply();
                }
            }
        }
        notifyUi();
    }

    private static void unregisterOnController(Context context, String token) throws Exception {
        JSONObject creds = Vault.load(context);
        if (creds == null) return;
        JSONObject body = new JSONObject();
        body.put("action", "unregister");
        body.put("token", token);
        apiRequest(creds, "/projects/push", body);
    }

    static void onMessage(Context context, String token, byte[] bytes, String text) {
        Context app = context.getApplicationContext();
        SharedPreferences p = prefs(app);
        if (!p.getBoolean("enabled", false) || !token.equals(p.getString("token", ""))) return;
        if (!hasNotificationPermission(app)) return;
        ensureChannels(app);

        if (p.getBoolean("webPush", false) || (bytes != null && bytes.length >= 103)) {
            try {
                JSONObject creds = Vault.load(app);
                if (creds == null || bytes == null) return;
                JSONObject keys = Vault.pushKeys(app, creds.getString("url"), token);
                byte[] plain = WebPush.decrypt(bytes,
                    Base64.decode(keys.getString("pub"), Base64.NO_WRAP),
                    Base64.decode(keys.getString("priv"), Base64.NO_WRAP),
                    Base64.decode(keys.getString("auth"), Base64.NO_WRAP));
                JSONObject payload = new JSONObject(new String(plain, "UTF-8"));
                if ("test".equals(payload.getString("event"))) {
                    postNotification(app, TEST_ID, CHANNEL_COMPLETED, "Controller",
                        "Verschlüsselte Benachrichtigungen funktionieren.", null, null, null, null);
                    return;
                }
                JSONObject project = payload.getJSONObject("project");
                JSONArray projects = new JSONArray().put(project);
                String stampKey = "pushTime:" + token + ":" + project.getString("id") + "/"
                    + project.getJSONArray("chats").getJSONObject(0).getString("id");
                long stamp = payload.getLong("sentAt");
                synchronized (Push.class) {
                    if (!p.getBoolean("enabled", false) || !token.equals(p.getString("token", ""))) return;
                    if (stamp <= p.getLong(stampKey, 0)) return;
                    syncProjects(app, projects, true, true);
                    p.edit().putLong(stampKey, stamp).apply();
                }
                notifyRefresh();
                prefetchAttentionChats(app, creds, projects, null, true);
            } catch (Exception invalid) {
                android.util.Log.w("Controller", "Push konnte nicht entschlüsselt oder verarbeitet werden");
            }
            return;
        }

        String event = "attention";
        try {
            String raw = bytes != null ? new String(bytes, "UTF-8") : (text != null ? text : "");
            if (!raw.trim().isEmpty()) {
                JSONObject payload = new JSONObject(raw);
                event = payload.optString("event", "attention");
            }
        } catch (Exception ignored) {}

        if ("test".equals(event)) {
            postNotification(app, TEST_ID, CHANNEL_COMPLETED, "Controller",
                "UnifiedPush-Benachrichtigungen funktionieren.", null, null, null, null);
            return;
        }

        try {
            JSONObject creds = Vault.load(app);
            if (creds != null) {
                Object result = apiRequest(creds, "/projects", null);
                if (result instanceof JSONArray) {
                    JSONArray list = (JSONArray) result;
                    Set<String> newlyAlerted = syncProjects(app, list, true);
                    prefetchAttentionChats(app, creds, list, newlyAlerted, false);
                    notifyRefresh();
                    return;
                }
            }
        } catch (Exception ignored) {}

        String body;
        String channel = CHANNEL_COMPLETED;
        if ("permission".equals(event)) {
            body = "Freigabe erforderlich";
            channel = CHANNEL_QUESTIONS;
        } else if ("question".equals(event)) {
            body = "Rückfrage offen";
            channel = CHANNEL_QUESTIONS;
        } else if ("completed".equals(event)) {
            body = "Ein Chat ist fertig";
        } else {
            body = "Ein Chat braucht Aufmerksamkeit";
        }
        synchronized (Push.class) {
            if (!p.getBoolean("enabled", false) || !token.equals(p.getString("token", ""))) return;
            p.edit().putBoolean("fallbackActive", true).apply();
            postNotification(app, FALLBACK_ID, channel, "Controller", body, null, null, null, null);
        }
    }

    private static void prefetchAttentionChats(Context app, JSONObject creds, JSONArray projects, Set<String> priorityKeys, boolean fromPush) {
        String url = creds.optString("url", "");
        if (url.isEmpty() || projects == null) return;
        List<JSONObject> targets = new ArrayList<JSONObject>();
        List<JSONObject> secondary = new ArrayList<JSONObject>();
        for (int i = 0; i < projects.length(); i++) {
            JSONObject project = projects.optJSONObject(i);
            if (project == null) continue;
            String pid = project.optString("id", "");
            JSONArray chats = project.optJSONArray("chats");
            if (pid.isEmpty() || chats == null) continue;
            for (int j = 0; j < chats.length(); j++) {
                JSONObject chat = chats.optJSONObject(j);
                if (chat == null || chat.optBoolean("archived", false)) continue;
                long lastSeq = chat.optLong("lastSeq", 0L);
                if (lastSeq <= 0L) continue;
                String cid = chat.optString("id", "main");
                JSONObject progress = chat.optJSONObject("progress");
                JSONObject question = progress != null ? progress.optJSONObject("question") : null;
                boolean active = progress != null;
                boolean waitingQuota = chat.optBoolean("quotaResume", false);
                boolean savedForLater = chat.optBoolean("savedForLater", false);
                boolean hasCompleted = chat.has("completedAt") && !chat.isNull("completedAt");
                boolean read = hasCompleted && chat.has("readThrough") && !chat.isNull("readThrough")
                    && chat.optString("readThrough").equals(chat.optString("completedAt"));
                boolean unread = !active && !waitingQuota && !savedForLater && hasCompleted && !read;
                if (question == null && !unread) continue;
                JSONObject item = new JSONObject();
                try {
                    item.put("pid", pid);
                    item.put("cid", cid);
                    item.put("lastSeq", lastSeq);
                } catch (Exception ignored) { continue; }
                String key = pid + "/" + cid;
                if (priorityKeys != null && priorityKeys.contains(key)) targets.add(item);
                else secondary.add(item);
            }
        }
        targets.addAll(secondary);
        int fetched = 0;
        for (JSONObject item : targets) {
            if (fetched >= 3) break;
            String pid = item.optString("pid", "");
            String cid = item.optString("cid", "main");
            long serverSeq = item.optLong("lastSeq", 0L);
            long cachedSeq = HistoryCache.getLastSeq(app, url, pid, cid);
            // A queued encrypted push may predate a newer local history.
            if (cachedSeq == serverSeq || (fromPush && cachedSeq > serverSeq)) continue;
            boolean reset = cachedSeq > serverSeq;
            try {
                StringBuilder route = new StringBuilder();
                route.append("/projects/").append(URLEncoder.encode(pid, "UTF-8")).append("/history?compact=1");
                if (!"main".equals(cid)) {
                    route.append("&chatId=").append(URLEncoder.encode(cid, "UTF-8"));
                }
                if (!reset && cachedSeq > 0L) {
                    route.append("&after=").append(cachedSeq);
                }
                Object resp = apiRequest(creds, route.toString(), null, 8000, 8000);
                if (resp instanceof JSONObject) {
                    HistoryCache.mergeAndPut(app, url, pid, cid, (JSONObject) resp, reset);
                }
                fetched++;
            } catch (Exception ignored) {}
        }
    }

    private static String truncateText(String text, int maxLen) {
        if (text == null) return "";
        String s = text.trim();
        if (s.length() <= maxLen) return s;
        String cut = s.substring(0, maxLen - 1);
        int space = cut.lastIndexOf(' ');
        if (space >= maxLen - 24) cut = cut.substring(0, space);
        int end = cut.length();
        while (end > 0) {
            char c = cut.charAt(end - 1);
            if (c == ' ' || c == ',' || c == ';' || c == ':' || c == '-') end--;
            else break;
        }
        return cut.substring(0, end) + "…";
    }

    private static String cleanLines(String text, int maxLines) {
        if (text == null) return "";
        String[] raw = text.split("\\r?\\n");
        StringBuilder out = new StringBuilder();
        int count = 0;
        for (String line : raw) {
            String trimmed = line.replaceAll("[ \\t]+", " ").trim();
            if (trimmed.isEmpty()) continue;
            if (count > 0) out.append('\n');
            out.append(trimmed);
            count++;
            if (count >= maxLines) break;
        }
        return out.toString();
    }

    private static String firstLine(String text) {
        if (text == null) return "";
        String[] raw = text.split("\\r?\\n");
        for (String line : raw) {
            String trimmed = line.replaceAll("[ \\t]+", " ").trim();
            if (!trimmed.isEmpty()) return trimmed;
        }
        return "";
    }

    private static String buildAnswerPayload(String qid, String cid, String action, JSONObject content) throws Exception {
        JSONObject body = new JSONObject();
        body.put("id", qid);
        body.put("chatId", cid);
        body.put("action", action);
        body.put("content", content != null ? content : new JSONObject());
        return body.toString();
    }

    private static String describeQuestion(JSONObject question, String cid, List<NotifyAction> actionsOut) {
        if (question == null) return "Rückfrage offen";
        String qid = question.optString("id", "");

        JSONObject secretReq = question.optJSONObject("secretRequest");
        if (secretReq != null) {
            String name = secretReq.optString("name", "").trim();
            String why = cleanLines(secretReq.optString("reason", ""), 2);
            String body = !name.isEmpty()
                ? "Secret „" + name + "“ angefragt" + (!why.isEmpty() ? ": " + truncateText(why, 200) : "")
                : "Secret-Freigabe erforderlich";
            if (!qid.isEmpty()) {
                try {
                    if (secretReq.optBoolean("exists") && !name.isEmpty() && secretReq.optBoolean("supportsDuration")) {
                        JSONObject content = new JSONObject();
                        content.put("mode", "grant_existing");
                        content.put("name", name);
                        content.put("scope", "chat");
                        content.put("durationMinutes", 60);
                        actionsOut.add(new NotifyAction("Chat · 1 Std.", "answer",
                            buildAnswerPayload(qid, cid, "accept", content)));
                    }
                    actionsOut.add(new NotifyAction("Ablehnen", "answer",
                        buildAnswerPayload(qid, cid, "cancel", new JSONObject())));
                } catch (Exception ignored) {}
            }
            return body;
        }

        JSONObject scriptReq = question.optJSONObject("scriptRequest");
        if (scriptReq != null) {
            String name = scriptReq.optString("name", "").trim();
            String why = cleanLines(scriptReq.optString("reason", ""), 2);
            String body = !name.isEmpty()
                ? "Skript „" + name + "“ ausführen" + (!why.isEmpty() ? ": " + truncateText(why, 200) : "")
                : "Skript-Freigabe erforderlich";
            if (!qid.isEmpty()) {
                try {
                    JSONObject onceContent = new JSONObject();
                    onceContent.put("autoApprove", false);
                    onceContent.put("scope", "once");
                    actionsOut.add(new NotifyAction("Ausführen", "answer",
                        buildAnswerPayload(qid, cid, "accept", onceContent)));
                    if (scriptReq.optBoolean("supportsDuration") && scriptReq.optBoolean("supportsExact")) {
                        JSONObject chatContent = new JSONObject();
                        chatContent.put("autoApprove", true);
                        chatContent.put("scope", "chat");
                        chatContent.put("exact", true);
                        chatContent.put("durationMinutes", 60);
                        actionsOut.add(new NotifyAction("Chat · exakt · 1 Std.", "answer",
                            buildAnswerPayload(qid, cid, "accept", chatContent)));
                    }
                    actionsOut.add(new NotifyAction("Ablehnen", "answer",
                        buildAnswerPayload(qid, cid, "cancel", new JSONObject())));
                } catch (Exception ignored) {}
            }
            return body;
        }

        if (question.optBoolean("permission", false)) {
            JSONObject fields = question.optJSONObject("fields");
            JSONObject permField = fields != null ? fields.optJSONObject("permission") : null;
            String summary = question.optString("permissionSummary", "").trim();
            if (summary.isEmpty() && permField != null) {
                summary = firstLine(permField.optString("title", ""));
            }
            String body = !summary.isEmpty() ? "Freigabe: " + truncateText(summary, 220) : "Freigabe erforderlich";
            JSONArray oneOf = permField != null ? permField.optJSONArray("oneOf") : null;
            if (!qid.isEmpty() && oneOf != null && oneOf.length() > 0) {
                JSONObject once = null;
                JSONObject task = null;
                JSONObject always = null;
                for (int i = 0; i < oneOf.length(); i++) {
                    JSONObject o = oneOf.optJSONObject(i);
                    if (o == null) continue;
                    String t = o.optString("title", "").toLowerCase();
                    if (once == null && t.contains("einmal")) once = o;
                    if (task == null && t.contains("auftrag")) task = o;
                    if (always == null && t.contains("dauerhaft")) always = o;
                }
                if (once == null) once = oneOf.optJSONObject(0);
                try {
                    String onceConst = once != null ? once.optString("const", "") : "";
                    if (!onceConst.isEmpty()) {
                        JSONObject c = new JSONObject();
                        c.put("permission", onceConst);
                        actionsOut.add(new NotifyAction("Einmal erlauben", "answer",
                            buildAnswerPayload(qid, cid, "accept", c)));
                    }
                    String taskConst = task != null ? task.optString("const", "") : "";
                    String alwaysConst = always != null ? always.optString("const", "") : "";
                    if (!taskConst.isEmpty() && !taskConst.equals(onceConst)) {
                        JSONObject c = new JSONObject();
                        c.put("permission", taskConst);
                        actionsOut.add(new NotifyAction("Für Auftrag", "answer",
                            buildAnswerPayload(qid, cid, "accept", c)));
                    } else if (!alwaysConst.isEmpty() && !alwaysConst.equals(onceConst)) {
                        JSONObject c = new JSONObject();
                        c.put("permission", alwaysConst);
                        actionsOut.add(new NotifyAction("Dauerhaft", "answer",
                            buildAnswerPayload(qid, cid, "accept", c)));
                    }
                    actionsOut.add(new NotifyAction("Ablehnen", "answer",
                        buildAnswerPayload(qid, cid, "cancel", new JSONObject())));
                } catch (Exception ignored) {}
            }
            return body;
        }

        JSONObject fields = question.optJSONObject("fields");
        if (fields == null || fields.length() == 0) return "Rückfrage offen";
        List<String> mainKeys = new ArrayList<String>();
        Set<String> noteTargets = new HashSet<String>();
        Iterator<String> it = fields.keys();
        while (it.hasNext()) {
            String key = it.next();
            JSONObject f = fields.optJSONObject(key);
            if (f == null) continue;
            JSONObject meta = f.optJSONObject("_meta");
            JSONObject codex = meta != null ? meta.optJSONObject("codex") : null;
            if (codex != null && "user_note".equals(codex.optString("role", ""))) {
                String target = codex.optString("questionId", "");
                if (!target.isEmpty()) noteTargets.add(target);
            } else {
                mainKeys.add(key);
            }
        }
        if (mainKeys.isEmpty()) return "Rückfrage offen";

        if (mainKeys.size() == 1) {
            String fieldKey = mainKeys.get(0);
            JSONObject field = fields.optJSONObject(fieldKey);
            boolean hasNote = noteTargets.contains(fieldKey);
            JSONArray oneOf = field != null ? field.optJSONArray("oneOf") : null;
            List<JSONObject> directOptions = new ArrayList<JSONObject>();
            if (oneOf != null) {
                for (int i = 0; i < oneOf.length(); i++) {
                    JSONObject o = oneOf.optJSONObject(i);
                    if (o == null) continue;
                    String cVal = o.optString("const", "");
                    if (cVal.isEmpty()) continue;
                    if (hasNote && "None of the above".equals(cVal)) continue;
                    directOptions.add(o);
                }
            }
            String qText = truncateText(cleanLines(field != null ? field.optString("title", fieldKey) : fieldKey, 3), 200);
            if (directOptions.size() >= 1 && directOptions.size() <= 3) {
                StringBuilder details = new StringBuilder();
                boolean needsDetail = false;
                for (int i = 0; i < directOptions.size(); i++) {
                    JSONObject opt = directOptions.get(i);
                    String cVal = opt.optString("const", "");
                    String fullTitle = opt.optString("title", cVal).replaceAll("\\s+", " ").trim();
                    String desc = opt.optString("description", "").replaceAll("\\s+", " ").trim();
                    String label = truncateText(fullTitle, 32);
                    if (!label.equals(fullTitle) || !desc.isEmpty()) needsDetail = true;
                    if (details.length() > 0) details.append('\n');
                    details.append("• ").append(fullTitle);
                    if (!desc.isEmpty()) details.append(" – ").append(desc);
                    if (!qid.isEmpty()) {
                        try {
                            JSONObject content = new JSONObject();
                            content.put(fieldKey, cVal);
                            actionsOut.add(new NotifyAction(label, "answer",
                                buildAnswerPayload(qid, cid, "accept", content)));
                        } catch (Exception ignored) {}
                    }
                }
                if (needsDetail) {
                    return truncateText(qText + "\n" + details.toString(), 360);
                }
                return qText;
            }
            if (directOptions.size() > 3) {
                StringBuilder names = new StringBuilder();
                for (int i = 0; i < directOptions.size(); i++) {
                    JSONObject opt = directOptions.get(i);
                    String t = opt.optString("title", opt.optString("const", "")).replaceAll("\\s+", " ").trim();
                    if (i > 0) names.append(", ");
                    names.append(t);
                }
                return truncateText(qText + "\nOptionen: " + names.toString(), 320);
            }
            return qText.isEmpty() ? "Rückfrage offen" : qText;
        }

        JSONObject firstField = fields.optJSONObject(mainKeys.get(0));
        String firstTitle = cleanLines(firstField != null ? firstField.optString("title", mainKeys.get(0)) : mainKeys.get(0), 2);
        return truncateText("Rückfrage (" + mainKeys.size() + " Fragen): " + firstTitle, 240);
    }

    static void handleNotificationAction(Context context, Intent intent) {
        Context app = context.getApplicationContext();
        String type = intent.getStringExtra("type");
        String projectId = intent.getStringExtra("projectId");
        String chatId = intent.getStringExtra("chatId");
        String payloadJson = intent.getStringExtra("payloadJson");
        String title = intent.getStringExtra("title");
        int notifId = intent.getIntExtra("notificationId", 0);
        if (type == null || projectId == null || projectId.isEmpty() || payloadJson == null) return;
        if (chatId == null || chatId.isEmpty()) chatId = "main";

        NotificationManager nm = (NotificationManager) app.getSystemService(Context.NOTIFICATION_SERVICE);
        String key = projectId + "/" + chatId;
        String endpoint = "read".equals(type) ? "/read" : "/answer";
        try {
            JSONObject creds = Vault.load(app);
            if (creds == null) throw new IOException("Keine gespeicherte Anmeldung");
            String route = "/projects/" + URLEncoder.encode(projectId, "UTF-8") + endpoint;
            apiRequest(creds, route, new JSONObject(payloadJson), 12000, 15000);
            if (nm != null && notifId != 0) nm.cancel(notifId);
            notifyRefresh();
        } catch (HttpStatusException httpEx) {
            if (httpEx.status == 409) {
                if (nm != null && notifId != 0) nm.cancel(notifId);
                notifyRefresh();
            } else {
                ensureChannels(app);
                postNotification(app, notifId != 0 ? notifId : notificationId(key),
                    "read".equals(type) ? CHANNEL_COMPLETED : CHANNEL_QUESTIONS,
                    title != null ? title : "Controller",
                    "Aktion fehlgeschlagen (" + httpEx.getMessage() + ") – tippen zum Öffnen",
                    projectId, chatId, null, null);
            }
        } catch (Exception e) {
            ensureChannels(app);
            postNotification(app, notifId != 0 ? notifId : notificationId(key),
                "read".equals(type) ? CHANNEL_COMPLETED : CHANNEL_QUESTIONS,
                title != null ? title : "Controller",
                "Aktion konnte nicht gesendet werden – tippen zum Öffnen",
                projectId, chatId, null, null);
        }
    }

    static synchronized Set<String> syncProjects(Context context, JSONArray projects, boolean alertNew) {
        return syncProjects(context, projects, alertNew, false);
    }

    private static Set<String> syncProjects(Context context, JSONArray projects, boolean alertNew, boolean partial) {
        Context app = context.getApplicationContext();
        ensureChannels(app);
        NotificationManager nm = (NotificationManager) app.getSystemService(Context.NOTIFICATION_SERVICE);
        SharedPreferences p = prefs(app);
        boolean fallbackActive = p.getBoolean("fallbackActive", false);
        boolean effectiveAlert = alertNew || (!foreground && fallbackActive && p.getBoolean("enabled", false));

        Map<String, JSONObject> currentAttention = new HashMap<String, JSONObject>();
        Map<String, List<NotifyAction>> currentActions = new HashMap<String, List<NotifyAction>>();
        for (int i = 0; i < projects.length(); i++) {
            JSONObject project = projects.optJSONObject(i);
            if (project == null) continue;
            String pid = project.optString("id", "");
            String pname = project.optString("name", "Projekt");
            JSONArray chats = project.optJSONArray("chats");
            if (pid.isEmpty() || chats == null) continue;
            for (int j = 0; j < chats.length(); j++) {
                JSONObject chat = chats.optJSONObject(j);
                if (chat == null || chat.optBoolean("archived", false)) continue;
                String cid = chat.optString("id", "main");
                String cname = chat.optString("name", "Hauptchat");
                JSONObject progress = chat.optJSONObject("progress");
                JSONObject question = progress != null ? progress.optJSONObject("question") : null;
                boolean active = progress != null;
                boolean waitingQuota = chat.optBoolean("quotaResume", false);
                boolean savedForLater = chat.optBoolean("savedForLater", false);
                boolean hasCompleted = chat.has("completedAt") && !chat.isNull("completedAt");
                boolean read = hasCompleted && chat.has("readThrough") && !chat.isNull("readThrough")
                    && chat.optString("readThrough").equals(chat.optString("completedAt"));
                boolean unread = !active && !waitingQuota && !savedForLater && hasCompleted && !read;

                String attentionKey = null;
                String reason = null;
                String channel = CHANNEL_COMPLETED;
                List<NotifyAction> actions = new ArrayList<NotifyAction>();
                if (question != null) {
                    attentionKey = "q:" + question.optString("id", "open");
                    reason = describeQuestion(question, cid, actions);
                    channel = CHANNEL_QUESTIONS;
                } else if (unread) {
                    attentionKey = "c:" + chat.optString("completedAt");
                    String preview = chat.optString("lastReplyPreview", "").trim();
                    reason = !preview.isEmpty() ? truncateText(preview, 280) : "Antwort fertig";
                    try {
                        JSONObject readBody = new JSONObject();
                        readBody.put("chatId", cid);
                        readBody.put("completedAt", chat.opt("completedAt"));
                        actions.add(new NotifyAction("Als gelesen", "read", readBody.toString()));
                    } catch (Exception ignored) {}
                }
                if (attentionKey != null) {
                    String mapKey = pid + "/" + cid;
                    JSONObject item = new JSONObject();
                    try {
                        item.put("projectId", pid);
                        item.put("chatId", cid);
                        item.put("title", cname + " · " + pname);
                        item.put("body", reason);
                        item.put("channel", channel);
                        item.put("attentionKey", attentionKey);
                    } catch (Exception ignored) {}
                    currentAttention.put(mapKey, item);
                    currentActions.put(mapKey, actions);
                }
            }
        }

        JSONObject notified;
        try {
            notified = new JSONObject(p.getString("notified", "{}"));
        } catch (Exception e) {
            notified = new JSONObject();
        }

        JSONObject next = new JSONObject();
        Iterator<String> keys = notified.keys();
        while (keys.hasNext()) {
            String key = keys.next();
            if (!partial && !currentAttention.containsKey(key)) {
                if (nm != null) nm.cancel(notificationId(key));
            } else {
                try { next.put(key, notified.getString(key)); } catch (Exception ignored) {}
            }
        }

        Set<String> alerted = new HashSet<String>();
        for (Map.Entry<String, JSONObject> entry : currentAttention.entrySet()) {
            String key = entry.getKey();
            JSONObject item = entry.getValue();
            String attentionKey = item.optString("attentionKey", "");
            String previous = next.optString(key, "");
            boolean viewing = foreground && item.optString("projectId").equals(activeProject)
                && item.optString("chatId").equals(activeChat);
            if (viewing && nm != null) {
                nm.cancel(notificationId(key));
            }
            if (effectiveAlert && !attentionKey.equals(previous) && !viewing && hasNotificationPermission(app)) {
                alerted.add(key);
                postNotification(app, notificationId(key), item.optString("channel", CHANNEL_COMPLETED),
                    item.optString("title", "Controller"), item.optString("body", ""),
                    item.optString("projectId"), item.optString("chatId"),
                    attentionKey, currentActions.get(key));
            }
            if (effectiveAlert || foreground) {
                try { next.put(key, attentionKey); } catch (Exception ignored) {}
            }
        }

        boolean clearFallback = alertNew || foreground || !alerted.isEmpty();
        if (clearFallback && nm != null) nm.cancel(FALLBACK_ID);
        SharedPreferences.Editor editor = p.edit().putString("notified", next.toString());
        if (clearFallback && fallbackActive) editor.putBoolean("fallbackActive", false);
        editor.apply();
        return alerted;
    }

    private static void ensureChannels(Context context) {
        NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;
        NotificationChannel questions = new NotificationChannel(
            CHANNEL_QUESTIONS, "Rückfragen & Freigaben", NotificationManager.IMPORTANCE_HIGH);
        questions.setDescription("Wenn ein Agent auf eine Antwort oder Freigabe wartet");
        nm.createNotificationChannel(questions);
        NotificationChannel completed = new NotificationChannel(
            CHANNEL_COMPLETED, "Fertige Chats", NotificationManager.IMPORTANCE_DEFAULT);
        completed.setDescription("Wenn ein Chat fertig und ungelesen ist");
        nm.createNotificationChannel(completed);
    }

    private static void postNotification(Context context, int id, String channel, String title, String body,
            String projectId, String chatId, String attentionKey, List<NotifyAction> actions) {
        NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;
        Intent open = new Intent(context, MainActivity.class);
        open.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        if (id == FALLBACK_ID && CHANNEL_COMPLETED.equals(channel)) {
            open.putExtra("openLatestCompletion", true);
        }
        if (projectId != null) open.putExtra("projectId", projectId);
        if (chatId != null) open.putExtra("chatId", chatId);
        PendingIntent content = PendingIntent.getActivity(context, id, open,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        int icon = context.getResources().getIdentifier("notify_icon", "drawable", context.getPackageName());
        if (icon == 0) icon = android.R.drawable.ic_dialog_info;
        String collapsed = truncateText(firstLine(body), 120);
        if (collapsed.isEmpty()) collapsed = body;
        Notification.Builder builder = new Notification.Builder(context, channel)
            .setSmallIcon(icon)
            .setColor(0xff99e5cb)
            .setContentTitle(title)
            .setContentText(collapsed)
            .setStyle(new Notification.BigTextStyle().bigText(body))
            .setContentIntent(content)
            .setAutoCancel(true);
        if (actions != null && !actions.isEmpty() && projectId != null) {
            int limit = Math.min(3, actions.size());
            for (int i = 0; i < limit; i++) {
                NotifyAction act = actions.get(i);
                Intent actIntent = new Intent(context, NotifyActionReceiver.class);
                actIntent.setAction(ACTION_NOTIFY_ACTION);
                actIntent.putExtra("type", act.type);
                actIntent.putExtra("projectId", projectId);
                actIntent.putExtra("chatId", chatId != null ? chatId : "main");
                actIntent.putExtra("notificationId", id);
                actIntent.putExtra("title", title);
                if (attentionKey != null) actIntent.putExtra("attentionKey", attentionKey);
                actIntent.putExtra("payloadJson", act.payloadJson);
                int reqCode = id * 4 + i + 1;
                PendingIntent actPi = PendingIntent.getBroadcast(context, reqCode, actIntent,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
                builder.addAction(new Notification.Action.Builder((Icon) null, act.label, actPi).build());
            }
        }
        nm.notify(id, builder.build());
    }

    static void clearAllNotifications(Context context) {
        NotificationManager nm = (NotificationManager) context.getApplicationContext()
            .getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm != null) nm.cancelAll();
    }

    private static int notificationId(String key) {
        return 2000 + (key.hashCode() & 0x7fffffff) % 100000;
    }

    private static Object apiRequest(JSONObject creds, String route, JSONObject body) throws Exception {
        return apiRequest(creds, route, body, 15000, 20000);
    }

    private static Object apiRequest(JSONObject creds, String route, JSONObject body,
            int connectTimeoutMs, int readTimeoutMs) throws Exception {
        URL base = new URL(creds.getString("url"));
        if (!"https".equals(base.getProtocol()) || base.getHost().isEmpty() ||
            base.getUserInfo() != null || !base.getFile().isEmpty() || base.getRef() != null) {
            throw new IOException("Ungültige Controller-Adresse");
        }
        HttpURLConnection conn = (HttpURLConnection) new URL(base, route).openConnection();
        conn.setInstanceFollowRedirects(false);
        conn.setUseCaches(false);
        conn.setConnectTimeout(connectTimeoutMs);
        conn.setReadTimeout(readTimeoutMs);
        conn.setRequestProperty("Authorization", "Bearer " + creds.getString("token"));
        try {
            if (body != null) {
                conn.setDoOutput(true);
                conn.setRequestProperty("Content-Type", "application/json");
                try (OutputStream out = conn.getOutputStream()) {
                    out.write(body.toString().getBytes("UTF-8"));
                }
            }
            int status = conn.getResponseCode();
            if (status < 200 || status >= 300) {
                throw new HttpStatusException(status,
                    status == 401 ? "Controller-Token ungültig" : "HTTP " + status);
            }
            ByteArrayOutputStream text = new ByteArrayOutputStream();
            try (InputStream in = conn.getInputStream()) {
                byte[] buf = new byte[16384];
                int n;
                while ((n = in.read(buf)) != -1) text.write(buf, 0, n);
            }
            return new JSONTokener(text.toString("UTF-8")).nextValue();
        } finally {
            conn.disconnect();
        }
    }
}
