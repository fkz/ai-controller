// Keep audio in the renderer until the user chooses Stop or Send.
function desktopDictation(ready, upload){
  let stream, recorder, cancelled=false, stopped=false, timer
  function release(){
    clearTimeout(timer)
    stream?.getTracks().forEach(track=>track.stop())
  }
  function stop(cancel=false){
    cancelled ||= cancel
    stopped=true
    if(recorder?.state==='recording')recorder.stop()
    release()
  }
  async function record(){
    try{
      stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1}})
      if(cancelled)return null
      recorder=new MediaRecorder(stream)
      const chunks=[]
      await new Promise((resolve,reject)=>{
        recorder.ondataavailable=e=>chunks.push(e.data)
        recorder.onerror=()=>reject(Error('Mikrofonaufnahme fehlgeschlagen.'))
        recorder.onstop=resolve
        recorder.start()
        ready()
        timer=setTimeout(()=>{stop(true);reject(Error('Diktat nach 5 Minuten abgebrochen.'))},300000)
      })
      if(cancelled)return null
      if(!stopped)throw Error('Mikrofonverbindung unterbrochen.')
      const context=new OfflineAudioContext(1,1,16000)
      const audio=await context.decodeAudioData(await new Blob(chunks).arrayBuffer())
      const samples=audio.getChannelData(0), parts=[]
      // Each request stays under the controller's 1 MiB JSON limit.
      for(let start=0;start<samples.length;){
        if(cancelled)return null
        let end=Math.min(samples.length,start+320000)
        if(end<samples.length){
          let quiet=Infinity
          const limit=end-64000; for(let pos=end;pos>limit;pos-=800){
            let power=0
            for(let i=pos-800;i<pos;i++)power+=samples[i]*samples[i]
            if(power<quiet){quiet=power;end=pos}
          }
        }
        const bytes=new DataView(new ArrayBuffer((end-start)*2))
        for(let i=start;i<end;i++)bytes.setInt16((i-start)*2,Math.max(-32768,Math.min(32767,Math.round(samples[i]*32768))),true)
        let binary=''
        const data=new Uint8Array(bytes.buffer)
        for(let i=0;i<data.length;i+=8192)binary+=String.fromCharCode(...data.subarray(i,i+8192))
        const response=await upload(btoa(binary))
        parts.push(response.text)
        start=end
      }
      return cancelled?null:parts.join(' ').trim()
    }finally{release()}
  }
  return {stop,result:record()}
}
