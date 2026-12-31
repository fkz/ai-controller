package de.fkz.aicontroller;

import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.os.Build;
import java.io.IOException;
import java.lang.ref.WeakReference;

// Only the private installer callback may supply a confirmation intent.
public final class UpdateReceiver extends BroadcastReceiver {
    private static WeakReference<MainActivity> owner = new WeakReference<>(null);

    static void commit(MainActivity activity, int sessionId) throws IOException {
        PackageInstaller installer = activity.getPackageManager().getPackageInstaller();
        try (PackageInstaller.Session session = installer.openSession(sessionId)) {
            // Android fills in the status extras and may send more than one result.
            int flags = Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0;
            PendingIntent result = PendingIntent.getBroadcast(activity, sessionId,
                new Intent(activity, UpdateReceiver.class), flags);
            owner = new WeakReference<>(activity);
            session.commit(result.getIntentSender());
        }
    }

    @Override public void onReceive(Context context, Intent intent) {
        int sessionId = intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1);
        int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
        MainActivity activity = owner.get();
        if (activity != null && !activity.isDestroyed() && !activity.isFinishing()
                && activity.handleUpdateStatus(sessionId, status, intent)) return;
        // The user closed the app or the process died before confirmation.
        if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) Updates.abandon(context, sessionId);
    }
}
