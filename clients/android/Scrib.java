package de.fkz.aicontroller;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.*;
import android.content.pm.ResolveInfo;
import android.media.MediaRecorder;
import android.os.*;
import java.io.File;
import java.util.function.BiConsumer;
import org.opentranscribe.api.*;

final class Scrib implements ServiceConnection {
    private final Activity host;
    private final BiConsumer<String,String> result;
    private final Handler main = new Handler(Looper.getMainLooper());
    private MediaRecorder recorder;
    private File file;
    private AlertDialog dialog;
    private boolean bound, done;
    private ITranscriptionSession session;

    Scrib(Activity host, BiConsumer<String,String> result) {
        this.host=host;
        this.result=result;
    }

    void start() {
        Intent intent=new Intent("org.opentranscribe.api.ITranscriptionService")
            .setPackage("org.scrib.transcriber");
        ResolveInfo info=host.getPackageManager().resolveService(intent,0);
        if (info==null || info.serviceInfo==null) {
            finish(null,"Bitte Scrib (org.scrib.transcriber) installieren und einrichten.");
            return;
        }
        intent.setClassName(info.serviceInfo.packageName,info.serviceInfo.name);
        try {
            file=File.createTempFile("dictation-", ".m4a",host.getCacheDir());
            recorder=new MediaRecorder();
            recorder.setAudioSource(MediaRecorder.AudioSource.MIC);
            recorder.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4);
            recorder.setAudioEncoder(MediaRecorder.AudioEncoder.AAC);
            recorder.setOutputFile(file.getPath());
            recorder.setOnErrorListener((r,w,e)->finish(null,"Aufnahme fehlgeschlagen."));
            recorder.prepare();
            recorder.start();
            dialog=new AlertDialog.Builder(host).setTitle("Scrib · Aufnahme läuft")
                .setMessage("Die Aufnahme wird auf diesem Gerät transkribiert.")
                .setNegativeButton("Abbrechen",(d,i)->finish(null,null))
                .setOnCancelListener(d->finish(null,null))
                .setPositiveButton("Transkribieren",(d,i)->submit(intent)).show();
        } catch (Exception e) {
            finish(null,"Mikrofonaufnahme nicht möglich.");
        }
    }

    private void submit(Intent intent) {
        if (done) return;
        try {
            recorder.stop();
            recorder.release();
            recorder=null;
            dialog=new AlertDialog.Builder(host).setMessage("Scrib transkribiert …")
                .setNegativeButton("Abbrechen",(d,i)->finish(null,null))
                .setOnCancelListener(d->finish(null,null)).show();
            bound=host.bindService(intent,this,Context.BIND_AUTO_CREATE);
            if (!bound) finish(null,"Scrib ist nicht verfügbar.");
            else main.postDelayed(()->finish(null,"Scrib antwortet nicht."),180000);
        } catch (Exception e) {
            finish(null,"Aufnahme zu kurz oder Scrib nicht verfügbar.");
        }
    }

    @Override public void onServiceConnected(ComponentName name, IBinder binder) {
        if (done) return;
        new Thread(()->{
            try (ParcelFileDescriptor fd=ParcelFileDescriptor.open(file,ParcelFileDescriptor.MODE_READ_ONLY)) {
                TranscriptionRequest request=new TranscriptionRequest();
                request.fileName="dictation.m4a";
                request.mimeType="audio/mp4";
                ITranscriptionSession handle=ITranscriptionService.Stub.asInterface(binder)
                    .transcribe(fd,request,new ITranscriptionCallback.Stub(){
                        public void onTranscriptionProgress(String text) {}
                        public void onTranscriptionSegment(long start,long end,String text) {}
                        public void onTranscriptionResult(String text) {
                            main.post(()->finish(text,text==null || text.trim().isEmpty()
                                ? "Keine Sprache erkannt." : null));
                        }
                        public void onTranscriptionError(TranscriptionError error) {
                            main.post(()->finish(null,"Transkription fehlgeschlagen. Bitte Modell in Scrib prüfen."));
                        }
                    });
                main.post(()->{
                    if (done) cancel(handle);
                    else session=handle;
                });
            } catch (Exception e) {
                main.post(()->finish(null,"Scrib konnte die Aufnahme nicht verarbeiten."));
            }
        }).start();
    }

    @Override public void onServiceDisconnected(ComponentName name) {
        finish(null,"Verbindung zu Scrib unterbrochen.");
    }

    private void cancel(ITranscriptionSession handle) {
        try { if (handle!=null) handle.cancel(); } catch (RemoteException ignored) {}
    }

    void finish(String text,String error) {
        if (done) return;
        done=true;
        main.removeCallbacksAndMessages(null);
        if (dialog!=null) dialog.dismiss();
        if (recorder!=null) recorder.release();
        if (text==null) cancel(session);
        if (bound) host.unbindService(this);
        if (file!=null) file.delete();
        result.accept(text,error);
    }
}
