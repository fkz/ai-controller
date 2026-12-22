package de.fkz.aicontroller;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class PushReceiver extends BroadcastReceiver {
    private static final ExecutorService WORKER = Executors.newSingleThreadExecutor();

    @Override public void onReceive(Context context, Intent intent) {
        if (intent == null || intent.getAction() == null) return;
        final String action = intent.getAction();
        final String token = intent.getStringExtra("token");
        if (token == null || token.isEmpty()) return;
        final Context app = context.getApplicationContext();

        if (Push.ACTION_NEW_ENDPOINT.equals(action)) {
            final String endpoint = intent.getStringExtra("endpoint");
            final PendingResult pending = goAsync();
            WORKER.execute(() -> {
                try { Push.onNewEndpoint(app, token, endpoint); }
                finally { pending.finish(); }
            });
        } else if (Push.ACTION_REGISTRATION_FAILED.equals(action)) {
            String reason = intent.getStringExtra("message");
            if (reason == null || reason.isEmpty()) reason = intent.getStringExtra("reason");
            Push.onRegistrationFailed(app, token, reason);
        } else if (Push.ACTION_UNREGISTERED.equals(action)) {
            final PendingResult pending = goAsync();
            WORKER.execute(() -> {
                try { Push.onUnregistered(app, token); }
                finally { pending.finish(); }
            });
        } else if (Push.ACTION_MESSAGE.equals(action)) {
            final byte[] bytes = intent.getByteArrayExtra("bytesMessage");
            final String text = intent.getStringExtra("message");
            final String id = intent.getStringExtra("id");
            if (id != null && !id.isEmpty()) Push.sendAck(app, token, id);
            final PendingResult pending = goAsync();
            WORKER.execute(() -> {
                try { Push.onMessage(app, token, bytes, text); }
                finally { pending.finish(); }
            });
        }
    }
}
