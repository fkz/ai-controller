const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const source=require('fs').readFileSync(__dirname+'/ui/app.js','utf8')
function setup({running=false}={}){
  const nodes={}, $=id=>nodes[id]??={classList:{add(){},remove(){}}}
  $('turnActions').hidden=!running
  const field=$('prompt')
  Object.assign(field,{value:'Hallo',selectionStart:5,selectionEnd:5,dispatchEvent(){},
    setRangeText(text,a,b){this.value=this.value.slice(0,a)+text+this.value.slice(b)}})
  const sent=[], steered=[], queued=[]
  $('composer').requestSubmit=()=>sent.push(field.value)
  $('steer').click=()=>steered.push(field.value)
  $('queue').click=()=>queued.push(field.value)
  let resolve
  const context={window:{Android:{}},$,seq:0,Event,setInterval:()=>1,clearInterval(){},
    draftKey:()=>context.chat,chat:'a',transport(input){
      context.seq++
      return input.dictate?new Promise(r=>resolve=r):Promise.resolve()
    }}
  vm.runInNewContext(source.slice(source.lastIndexOf('if(window.Android || window.desktop){')),context)
  const done=$('dictate').onclick()
  const progress=context.window.speechProgress
  progress(1,'live','')
  return {context,$,field,sent,steered,queued,progress,click:id=>$(id).onclick({currentTarget:$(id)}),
    finish:text=>{resolve(text);return done}}
}
test('live text replaces previous preview and stop keeps a draft',async()=>{
  const s=setup()
  assert.equal(s.$('sendSpeech').hidden,false)
  assert.equal(s.$('steerSpeech').hidden,true)
  assert.equal(s.$('queueSpeech').hidden,true)
  s.progress(1,'text','eins')
  assert.equal(s.field.value,'Hallo eins')
  s.progress(1,'text','eins zwei')
  s.click('stopSpeech')
  await s.finish('eins zwei drei')
  assert.equal(s.field.value,'Hallo eins zwei drei')
  assert.deepEqual(s.sent,[])
})
test('send waits for final text',async()=>{
  const s=setup()
  s.click('sendSpeech')
  assert.deepEqual(s.sent,[])
  await s.finish('Welt')
  assert.deepEqual(s.sent,['Hallo Welt'])
})
test('active turn shows steer and queue speech buttons and triggers steer or queue',async()=>{
  const a=setup({running:true})
  assert.equal(a.$('sendSpeech').hidden,true)
  assert.equal(a.$('steerSpeech').hidden,false)
  assert.equal(a.$('queueSpeech').hidden,false)
  a.click('steerSpeech')
  await a.finish('sofort')
  assert.deepEqual(a.steered,['Hallo sofort'])
  assert.deepEqual(a.queued,[])
  assert.deepEqual(a.sent,[])
  assert.equal(a.$('steerSpeech').hidden,true)
  assert.equal(a.$('queueSpeech').hidden,true)

  const b=setup({running:true})
  b.click('queueSpeech')
  await b.finish('danach')
  assert.deepEqual(b.queued,['Hallo danach'])
  assert.deepEqual(b.steered,[])
  assert.deepEqual(b.sent,[])

  // If the running turn finishes while transcribing, fall back to normal send.
  const c=setup({running:true})
  c.click('steerSpeech')
  c.$('turnActions').hidden=true
  c.context.window.updateSpeechActions()
  assert.equal(c.$('sendSpeech').hidden,false)
  assert.equal(c.$('steerSpeech').hidden,true)
  await c.finish('fertig')
  assert.deepEqual(c.sent,['Hallo fertig'])
  assert.deepEqual(c.steered,[])
})
for(const action of ['cancel','switch','empty'])test(action+' prevents submission',async()=>{
  const s=setup()
  s.click('sendSpeech')
  if(action==='cancel')s.click('discardSpeech')
  if(action==='switch')s.context.chat='b'
  await s.finish(action==='empty'?'':'late')
  assert.deepEqual(s.sent,[])
  assert.equal(s.field.value,'Hallo')
})

for(const cancel of [true,false])test('desktop recording '+(cancel?'cancels locally':'uploads on stop'),async()=>{
  let ready
  const started=new Promise(resolve=>{ready=resolve})
  const calls=[]
  const context={
    navigator:{mediaDevices:{getUserMedia:async()=>({getTracks:()=>[]})}},
    MediaRecorder:class {
      start(){this.state='recording'}
      stop(){this.state='inactive';this.onstop()}
    },
    OfflineAudioContext:class {
      async decodeAudioData(){return {getChannelData:()=>new Float32Array(400000)}}
    },Blob,btoa,setTimeout,clearTimeout
  }
  vm.runInNewContext(require('fs').readFileSync(__dirname+'/ui/dictation.js','utf8'),context)
  const recording=context.desktopDictation(ready,async audio=>{
    calls.push(Buffer.from(audio,'base64').length)
    return {text:'test'}
  })
  await started
  assert.deepEqual(calls,[])
  recording.stop(cancel)
  assert.equal(await recording.result,cancel?null:'test test')
  assert.deepEqual(calls,cancel?[]:[640000,160000])
})
