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
import android.os.Build;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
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

    private static final String PREFS = "push";
    private static final String CHANNEL_QUESTIONS = "questions";
    private static final String CHANNEL_COMPLETED = "completed";
    private static final int FALLBACK_ID = 1000;
    private static final int TEST_ID = 1001;

    private static volatile Runnable uiListener;
    private static volatile boolean foreground;
    private static volatile String activeProject;
    private static volatile String activeChat;

    static void setUiListener(Runnable listener) {
        uiListener = listener;
    }

    static void setForeground(boolean isForeground) {
        foreground = isForeground;
    }

    static void setActiveChat(Context context, String projectId, String chatId) {
        activeProject = projectId;
        activeChat = chatId;
        if (projectId != null && chatId != null) {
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
        intent.putExtra("message", "AI Controller");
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
            if (!url.equals(registeredUrl) || !"registered".equals(state)) {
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
            apiRequest(creds, "/projects/push", body);
            synchronized (Push.class) {
                SharedPreferences p = prefs(context);
                if (token.equals(p.getString("token", "")) && endpoint.equals(p.getString("endpoint", ""))) {
                    p.edit()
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

        String event = "attention";
        try {
            String raw = bytes != null ? new String(bytes, "UTF-8") : (text != null ? text : "");
            if (!raw.trim().isEmpty()) {
                JSONObject payload = new JSONObject(raw);
                event = payload.optString("event", "attention");
            }
        } catch (Exception ignored) {}

        if ("test".equals(event)) {
            postNotification(app, TEST_ID, CHANNEL_COMPLETED, "AI Controller",
                "UnifiedPush-Benachrichtigungen funktionieren.", null, null);
            return;
        }

        try {
            JSONObject creds = Vault.load(app);
            if (creds != null) {
                Object result = apiRequest(creds, "/projects", null);
                if (result instanceof JSONArray) {
                    syncProjects(app, (JSONArray) result, true);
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
        postNotification(app, FALLBACK_ID, channel, "AI Controller", body, null, null);
    }

    static synchronized void syncProjects(Context context, JSONArray projects, boolean alertNew) {
        Context app = context.getApplicationContext();
        ensureChannels(app);
        NotificationManager nm = (NotificationManager) app.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm != null) nm.cancel(FALLBACK_ID);

        Map<String, JSONObject> currentAttention = new HashMap<String, JSONObject>();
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
                boolean savedForLater = chat.optBoolean("savedForLater", false);
                boolean hasCompleted = chat.has("completedAt") && !chat.isNull("completedAt");
                boolean read = hasCompleted && chat.has("readThrough") && !chat.isNull("readThrough")
                    && chat.optString("readThrough").equals(chat.optString("completedAt"));
                boolean unread = !active && !savedForLater && hasCompleted && !read;

                String attentionKey = null;
                String reason = null;
                String channel = CHANNEL_COMPLETED;
                if (question != null) {
                    attentionKey = "q:" + question.optString("id", "open");
                    reason = question.optBoolean("permission", false) ? "Freigabe erforderlich" : "Rückfrage offen";
                    channel = CHANNEL_QUESTIONS;
                } else if (unread) {
                    attentionKey = "c:" + chat.optString("completedAt");
                    reason = "Antwort fertig";
                }
                if (attentionKey != null) {
                    JSONObject item = new JSONObject();
                    try {
                        item.put("projectId", pid);
                        item.put("chatId", cid);
                        item.put("title", cname + " · " + pname);
                        item.put("body", reason);
                        item.put("channel", channel);
                        item.put("attentionKey", attentionKey);
                    } catch (Exception ignored) {}
                    currentAttention.put(pid + "/" + cid, item);
                }
            }
        }

        SharedPreferences p = prefs(app);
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
            if (!currentAttention.containsKey(key)) {
                if (nm != null) nm.cancel(notificationId(key));
            } else {
                try { next.put(key, notified.getString(key)); } catch (Exception ignored) {}
            }
        }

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
            if (alertNew && !attentionKey.equals(previous) && !viewing && hasNotificationPermission(app)) {
                postNotification(app, notificationId(key), item.optString("channel", CHANNEL_COMPLETED),
                    item.optString("title", "AI Controller"), item.optString("body", ""),
                    item.optString("projectId"), item.optString("chatId"));
            }
            try { next.put(key, attentionKey); } catch (Exception ignored) {}
        }

        p.edit().putString("notified", next.toString()).apply();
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
            String projectId, String chatId) {
        NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;
        Intent open = new Intent(context, MainActivity.class);
        open.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        if (projectId != null) open.putExtra("projectId", projectId);
        if (chatId != null) open.putExtra("chatId", chatId);
        PendingIntent content = PendingIntent.getActivity(context, id, open,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        int icon = context.getResources().getIdentifier("notify_icon", "drawable", context.getPackageName());
        if (icon == 0) icon = android.R.drawable.ic_dialog_info;
        Notification notification = new Notification.Builder(context, channel)
            .setSmallIcon(icon)
            .setColor(0xff99e5cb)
            .setContentTitle(title)
            .setContentText(body)
            .setContentIntent(content)
            .setAutoCancel(true)
            .build();
        nm.notify(id, notification);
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
        URL base = new URL(creds.getString("url"));
        if (!"https".equals(base.getProtocol()) || base.getHost().isEmpty() ||
            base.getUserInfo() != null || !base.getFile().isEmpty() || base.getRef() != null) {
            throw new IOException("Ungültige Controller-Adresse");
        }
        HttpURLConnection conn = (HttpURLConnection) new URL(base, route).openConnection();
        conn.setInstanceFollowRedirects(false);
        conn.setUseCaches(false);
        conn.setConnectTimeout(15000);
        conn.setReadTimeout(20000);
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
                throw new IOException(status == 401 ? "Controller-Token ungültig" : "HTTP " + status);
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
