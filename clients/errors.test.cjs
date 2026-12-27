const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')
const source=fs.readFileSync(__dirname+'/ui/app.js','utf8')
const part=(from,to)=>source.slice(source.indexOf(from),source.indexOf(to,source.indexOf(from)))

function createEnv(options={}){
  const nodes={}
  const makeNode=(tag='div',text='',cls='')=>({
    tag,textContent:text,className:cls,children:[],hidden:false,open:false,
    append(...items){this.children.push(...items)},
    replaceChildren(...items){this.children=items}
  })
  const $=id=>nodes[id]??=makeNode('div')
  const storage=new Map(options.storage||[])
  const localStorage={
    getItem:k=>storage.has(k)?storage.get(k):null,
    setItem:(k,v)=>storage.set(k,String(v)),
    removeItem:k=>storage.delete(k)
  }
  let now=options.now??Date.UTC(2026,11,22,9,56,40)
  let perf=0
  const pending=new Map()
  const context=vm.createContext({
    $,pending,localStorage,URLSearchParams,WeakSet,Set,Map,Error,Number,String,Array,JSON,Math,Object,
    Date:class extends Date{
      constructor(...args){super(...(args.length?args:[now]))}
      static now(){return now}
    },
    performance:{now:()=>perf},
    console:{info(){},error(){}},
    setInterval(){},
    updateLoading(){},
    el:(tag,text,cls='')=>makeNode(tag,text,cls),
    window:options.window||{desktop:{request:options.desktopRequest||(()=>Promise.resolve({}))}}
  })
  vm.runInContext(
    part("let account={state:'disconnected'}",'if(window.Android){')+
    '\n;({cleanError,extractStatus,recordError,showErrors,request,transport,getErrors:()=>errorLogs,setConfig:c=>{config=c},setProjects:p=>{projects=p}})',
    context
  )
  const api=vm.runInContext('({cleanError,extractStatus,recordError,showErrors,request,transport,getErrors:()=>errorLogs,setConfig:c=>{config=c},setProjects:p=>{projects=p}})',context)
  return {
    $,storage,context,api,
    setNow:v=>{now=v},
    setPerf:v=>{perf=v}
  }
}

test('cleanError and extractStatus normalize desktop and android error messages',()=>{
  const {api}=createEnv()
  assert.equal(api.cleanError(new Error("Error invoking remote method 'controller': Error: HTTP 502 Bad Gateway")),'HTTP 502 Bad Gateway')
  assert.equal(api.cleanError('java.io.IOException: HTTP 409 Chat wurde aktualisiert'),'HTTP 409 Chat wurde aktualisiert')
  assert.equal(api.cleanError('java.net.SocketTimeoutException: timeout'),'java.net.SocketTimeoutException: timeout')
  assert.equal(api.cleanError(''),'Unbekannter Fehler')
  assert.equal(api.extractStatus('HTTP 502 Bad Gateway'),502)
  assert.equal(api.extractStatus('Controller-Token ungültig'),401)
  assert.equal(api.extractStatus('connect ECONNREFUSED 127.0.0.1:8765'),null)
})

test('request logs HTTP error with target URL, status, context, duration and timestamp',async()=>{
  const env=createEnv({
    desktopRequest:async()=>{
      env.setPerf(420)
      throw new Error("Error invoking remote method 'controller': Error: HTTP 502 Worker nicht erreichbar")
    }
  })
  env.api.setConfig({url:'https://controller.example.org',token:'secret-token'})
  env.api.setProjects([{id:'p1',name:'Meine Webseite',chats:[{id:'main',name:'Hauptchat'},{id:'c2',name:'Tests'}]}])
  await assert.rejects(
    env.api.request('/p1/chat',{chatId:'c2',prompt:'Hallo'}),
    /HTTP 502 Worker nicht erreichbar/
  )
  const logs=env.api.getErrors()
  assert.equal(logs.length,1)
  const entry=logs[0]
  assert.equal(entry.operation,'POST Chat-Auftrag')
  assert.equal(entry.method,'POST')
  assert.equal(entry.url,'https://controller.example.org/projects/p1/chat')
  assert.equal(entry.status,502)
  assert.equal(entry.message,'HTTP 502 Worker nicht erreichbar')
  assert.equal(entry.ms,420)
  assert.equal(entry.context,'Projekt: Meine Webseite · Chat: Tests')
  assert.equal(entry.time,Date.UTC(2026,11,22,9,56,40))
  assert.ok(!JSON.stringify(logs).includes('secret-token'))
  assert.ok(!JSON.stringify(logs).includes('Hallo'))
  assert.equal(env.$('errorsTabLabel').textContent,'Fehler (1)')

  // Render in Settings -> Fehler
  env.$('connection').open=true
  env.$('errors').hidden=false
  env.api.showErrors()
  assert.equal(env.$('noErrors').hidden,true)
  assert.equal(env.$('errorList').children.length,1)
  const row=env.$('errorList').children[0]
  assert.equal(row.children[0].textContent,'POST Chat-Auftrag')
  assert.equal(row.children[1].textContent,'HTTP 502')
  assert.equal(row.children[2].textContent,'HTTP 502 Worker nicht erreichbar')
  const meta=row.children[3]
  assert.equal(meta.children[0].textContent,'POST https://controller.example.org/projects/p1/chat')
  assert.match(meta.children[1].textContent,/Projekt: Meine Webseite · Chat: Tests · Dauer: 420 ms/)
  assert.equal(row.children[4].dateTime,'2026-12-22T09:56:40.000Z')
})

test('repeated identical polling errors group within 60s without evicting earlier errors',async()=>{
  const env=createEnv({
    desktopRequest:async()=>{throw new Error('connect ECONNREFUSED 127.0.0.1:8765')}
  })
  env.api.setConfig({url:'http://127.0.0.1:8765',token:'tok'})
  const t0=Date.UTC(2026,11,22,9,56,0)
  env.setNow(t0)
  env.api.recordError({operation:'POST Chat-Auftrag',message:'HTTP 500 Interner Fehler',method:'POST',url:'http://127.0.0.1:8765/projects/p1/chat'})

  for(let i=0;i<5;i++){
    env.setNow(t0+(i+1)*2500)
    await assert.rejects(env.api.request(''))
    await assert.rejects(env.api.request('/account'))
  }
  const logs=env.api.getErrors()
  assert.equal(logs.length,3)
  assert.equal(logs[0].url,'http://127.0.0.1:8765/projects/account')
  assert.equal(logs[0].count,5)
  assert.equal(logs[0].firstTime,t0+2500)
  assert.equal(logs[0].time,t0+12500)
  assert.equal(logs[1].url,'http://127.0.0.1:8765/projects')
  assert.equal(logs[1].count,5)
  assert.equal(logs[2].status,500)

  // After >60s, the same error starts a fresh entry
  env.setNow(t0+12500+61000)
  await assert.rejects(env.api.request('/account'))
  assert.equal(env.api.getErrors().length,4)
  assert.equal(env.api.getErrors()[0].count,1)

  // Duplicate Error instance is not double-logged
  const err=new Error('HTTP 503 Unavailable')
  env.api.recordError({operation:'A',error:err})
  env.api.recordError({operation:'B',error:err})
  assert.equal(env.api.getErrors().length,5)

  // Clearing removes all entries and resets tab label
  env.$('connection').open=true
  env.$('errors').hidden=false
  env.$('clearErrors').onclick()
  assert.equal(env.api.getErrors().length,0)
  assert.equal(env.storage.has('errorLog'),false)
  assert.equal(env.$('errorsTabLabel').textContent,'Fehler')
  assert.equal(env.$('noErrors').hidden,true===false)
})

test('top warning banner is only used for active server/account states, not transient errors',()=>{
  assert.ok(!source.includes('error=e.message'))
  assert.ok(!source.includes("error=''"))
  assert.match(source,/\$\('warning'\)\.textContent=p\?\.idle_error\?/)
})
