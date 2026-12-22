package de.fkz.aicontroller;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class NotifyActionReceiver extends BroadcastReceiver {
    private static final ExecutorService WORKER = Executors.newSingleThreadExecutor();

    @Override public void onReceive(Context context, Intent intent) {
        if (intent == null || !Push.ACTION_NOTIFY_ACTION.equals(intent.getAction())) return;
        final Context app = context.getApplicationContext();
        final PendingResult pending = goAsync();
        WORKER.execute(() -> {
            try { Push.handleNotificationAction(app, intent); }
            finally { pending.finish(); }
        });
    }
}
