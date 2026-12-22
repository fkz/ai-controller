package de.fkz.aicontroller;

import android.app.Activity;
import android.media.*;
import android.content.*;
import android.content.pm.ResolveInfo;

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
    private final BiConsumer<String,String> progress;
    private volatile boolean stopped, done;
    private volatile ITranscriptionStream stream;
    private final Runnable timeout=()->finish(null,"Scrib antwortet nicht.");
    private boolean bound;
    private ITranscriptionSession session;

    Scrib(Activity host, BiConsumer<String,String> progress, BiConsumer<String,String> result) {
        this.host=host;
        this.progress=progress;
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
            bound=host.bindService(intent,this,Context.BIND_AUTO_CREATE);
            if (!bound) finish(null,"Scrib ist nicht verfügbar.");
            else main.postDelayed(timeout,30000);
        } catch (Exception e) { finish(null,"Scrib ist nicht verfügbar."); }
    }

    private ITranscriptionService service;
    private final ITranscriptionCallback callback=new ITranscriptionCallback.Stub(){
        public void onTranscriptionProgress(String text) {
            main.post(()->{ if (!done && text!=null) progress.accept("text",text); });
        }
        public void onTranscriptionSegment(long start,long end,String text) {}
        public void onTranscriptionResult(String text) {
            main.post(()->finish(text,text==null || text.trim().isEmpty()
                ? "Keine Sprache erkannt." : null));
        }
        public void onTranscriptionError(TranscriptionError error) {
            main.post(()->finish(null,"Transkription fehlgeschlagen. Bitte Modell in Scrib prüfen."));
        }
    };

    @Override public void onServiceConnected(ComponentName name, IBinder binder) {
        if (done) return;
        service=ITranscriptionService.Stub.asInterface(binder);
        new Thread(()->{
            try {
                if (service.getCapabilities().streaming) streamAudio();
                else main.post(this::recordFile);
            } catch (Exception e) {
                main.post(()->finish(null,"Aufnahme fehlgeschlagen. Bitte Scrib und Mikrofon prüfen."));
            }
        }).start();
    }

    private void ready(String mode) {
        if (done) return;
        main.removeCallbacks(timeout);
        progress.accept(mode,"");
    }

    private void streamAudio() throws Exception {
        StreamRequest request=new StreamRequest();
        request.sampleRate=16000;
        request.channels=1;
        request.maxSegmentDurationMs=5000;
        stream=service.openStream(request,callback);
        if (done) { stream.cancel(); return; }
        int mono=AudioFormat.CHANNEL_IN_MONO, pcm=AudioFormat.ENCODING_PCM_16BIT;
        int size=AudioRecord.getMinBufferSize(16000,mono,pcm);
        AudioRecord audio=new AudioRecord(MediaRecorder.AudioSource.MIC,16000,mono,pcm,Math.max(size,32000));
        try {
            if (done) return;
            audio.startRecording();
            main.post(()->ready("live"));
            byte[] buffer=new byte[3200];
            while (!stopped && !done) {
                int n=audio.read(buffer,0,buffer.length);
                if (n<=0) throw new java.io.IOException();
                if (!done) stream.write(buffer,n);
            }
        } finally { audio.release(); }
        if (!done) stream.endOfStream();
    }

    private void recordFile() {
        if (done) return;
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
            ready("file");
        } catch (Exception e) { finish(null,"Mikrofonaufnahme nicht möglich."); }
    }

    void stop() {
        if (stopped || done) return;
        stopped=true;
        main.postDelayed(timeout,180000);
        if (recorder==null) return;
        try {
            recorder.stop();
            recorder.release();
            recorder=null;
        } catch (Exception e) {
            finish(null,"Aufnahme zu kurz.");
            return;
        }
        new Thread(()->{
            try (ParcelFileDescriptor fd=ParcelFileDescriptor.open(file,ParcelFileDescriptor.MODE_READ_ONLY)) {
                TranscriptionRequest request=new TranscriptionRequest();
                request.fileName="dictation.m4a";
                request.mimeType="audio/mp4";
                ITranscriptionSession handle=service
                    .transcribe(fd,request,callback);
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
        try { if (text==null && stream!=null) stream.cancel(); } catch (RemoteException ignored) {}
        if (recorder!=null) recorder.release();
        if (text==null) cancel(session);
        if (bound) host.unbindService(this);
        if (file!=null) file.delete();
        result.accept(text,error);
    }
}
