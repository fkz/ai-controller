const test=require('node:test')
const assert=require('node:assert/strict')
const http=require('node:http')
const fs=require('node:fs')
const vm=require('node:vm')

test('desktop controller responses',async t=>{
  const app={whenReady:()=>({then(){}}),on(){}}
  const request=vm.runInNewContext(
    fs.readFileSync(require.resolve('./desktop/main.cjs'),'utf8')+'\nrequest',
    {URL,require:name=>name==='electron'?{app}:require(name)})
  let status,body
  const server=http.createServer((req,res)=>res.writeHead(status).end(body))
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  t.after(()=>server.close())
  function respond(code,text){
    status=code
    body=text
    return request({url:'http://127.0.0.1:'+server.address().port,path:'/projects'})
  }
  assert.equal((await respond(200,'{"ok":true}')).ok,true)
  await assert.rejects(respond(401,''),/Controller-Token ungültig/)
  await assert.rejects(respond(403,'{"error":"denied"}'),/HTTP 403 denied/)
  await assert.rejects(respond(502,''),/HTTP 502.*Leere Antwort/)
  await assert.rejects(respond(503,'<html>'),/HTTP 503.*Ungültige JSON/)
  await assert.rejects(respond(200,'  '),/HTTP 200.*Leere Antwort/)
  await assert.rejects(respond(200,'{"ok":'),/HTTP 200.*Ungültige JSON/)
})

test('desktop notifications suppress focused viewed chat, clear and open chat on click',async()=>{
  let handler,focused=true,shown=0,focusedWin=0,restored=0
  const sent=[],created=[]
  const mainFrame={}
  class MockNotification{
    static isSupported(){return true}
    constructor(opts){this.opts=opts;this.events={};this.closed=false;created.push(this)}
    on(name,fn){this.events[name]=fn}
    show(){this.shown=true}
    close(){this.closed=true;this.events.close?.()}
  }
  class MockWindow{
    constructor(){
      this.webContents={
        mainFrame,
        setWindowOpenHandler(){},
        on(){},
        session:{setPermissionRequestHandler(){}},
        send:(ch,data)=>sent.push([ch,data])
      }
    }
    on(){}
    loadFile(){}
    isFocused(){return focused}
    isDestroyed(){return false}
    isMinimized(){return true}
    restore(){restored++}
    show(){shown++}
    focus(){focusedWin++}
  }
  let ready
  const electron={
    app:{whenReady:()=>({then(fn){ready=fn}}),on(){}},
    BrowserWindow:MockWindow,
    ipcMain:{handle(_ch,fn){handler=fn}},
    Notification:MockNotification,
    safeStorage:{},dialog:{},shell:{}
  }
  vm.runInNewContext(
    fs.readFileSync(require.resolve('./desktop/main.cjs'),'utf8'),
    {URL,__dirname:require('node:path').resolve(__dirname,'desktop'),require:name=>name==='electron'?electron:require(name)}
  )
  ready()
  const event={senderFrame:mainFrame}
  const plain=v=>JSON.parse(JSON.stringify(v))
  assert.deepEqual(plain(handler(event,{notificationSupport:true})),{supported:true})
  // Suppressed when focused and viewing the same chat.
  assert.deepEqual(plain(handler(event,{notify:{key:'p1/main',projectId:'p1',chatId:'main',title:'T',body:'B',viewing:true}})),
    {supported:true,shown:false})
  assert.equal(created.length,0)
  // Shown when window unfocused.
  focused=false
  assert.deepEqual(plain(handler(event,{notify:{key:'p1/main',projectId:'p1',chatId:'main',title:'T',body:'B',viewing:true}})),
    {supported:true,shown:true})
  assert.equal(created.length,1)
  assert.equal(created[0].shown,true)
  // Clicking restores, focuses and opens the target chat.
  created[0].events.click()
  assert.equal(restored,1)
  assert.equal(shown,1)
  assert.equal(focusedWin,1)
  assert.deepEqual(plain(sent),[['open-chat',{projectId:'p1',chatId:'main'}]])
  // Clearing closes active notification.
  handler(event,{clearNotification:'p1/main'})
  assert.equal(created[0].closed,true)
})

test('desktop request decompresses gzip and historyCache persists and clears on forget',async t=>{
  const zlib=require('node:zlib')
  const os=require('node:os')
  const path=require('node:path')
  const tmpDir=fs.mkdtempSync(path.join(os.tmpdir(),'aic-desktop-test-'))
  t.after(()=>fs.rmSync(tmpDir,{recursive:true,force:true}))

  let handler
  const mainFrame={}
  let ready
  const electron={
    app:{whenReady:()=>({then(fn){ready=fn}}),on(){},getPath:()=>tmpDir},
    BrowserWindow:class{
      constructor(){this.webContents={mainFrame,setWindowOpenHandler(){},on(){},session:{setPermissionRequestHandler(){}},send(){}}}
      on(){} loadFile(){} isFocused(){return false} isDestroyed(){return false}
    },
    ipcMain:{handle(_ch,fn){handler=fn}},
    Notification:{isSupported:()=>true},
    safeStorage:{},dialog:{},shell:{}
  }
  const request=vm.runInNewContext(
    fs.readFileSync(require.resolve('./desktop/main.cjs'),'utf8')+'\nrequest',
    {URL,__dirname:path.resolve(__dirname,'desktop'),require:name=>name==='electron'?electron:require(name)}
  )
  ready()

  // Gzip response decompression.
  const server=http.createServer((req,res)=>{
    assert.match(req.headers['accept-encoding']||'',/gzip/)
    const gz=zlib.gzipSync(Buffer.from(JSON.stringify({events:[{seq:1}],lastSeq:1})))
    res.writeHead(200,{'Content-Type':'application/json','Content-Encoding':'gzip'})
    res.end(gz)
  })
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  t.after(()=>server.close())
  const resp=await request({url:'http://127.0.0.1:'+server.address().port,path:'/projects/p1/history?compact=1'})
  assert.equal(resp.lastSeq,1)
  assert.equal(resp.events.length,1)

  // Persistent historyCache put/get/delete/clear.
  const ev={senderFrame:mainFrame}
  const base={url:'https://one',projectId:'p1',chatId:'main'}
  assert.equal(await handler(ev,{historyCache:'get',...base}),null)
  await handler(ev,{historyCache:'put',...base,data:{v:2,lastSeq:9,events:[{seq:9}]}})
  const loaded=await handler(ev,{historyCache:'get',...base})
  assert.equal(loaded.lastSeq,9)
  assert.equal(loaded.events.length,1)

  // Vault forget also clears history cache.
  handler(ev,{vault:'forget'})
  assert.equal(await handler(ev,{historyCache:'get',...base}),null)
})

test('desktop linux action notifications dispatch notification-action without stealing focus',async t=>{
  const os=require('node:os')
  const path=require('node:path')
  const tmpDir=fs.mkdtempSync(path.join(os.tmpdir(),'aic-notify-test-'))
  t.after(()=>fs.rmSync(tmpDir,{recursive:true,force:true}))
  const fakeNotify=path.join(tmpDir,'notify-send')
  fs.writeFileSync(fakeNotify,'#!/bin/sh\necho 42\necho opt_0\n',{mode:0o755})
  const prevEnv=process.env.AI_CONTROLLER_NOTIFY_SEND
  process.env.AI_CONTROLLER_NOTIFY_SEND=fakeNotify
  t.after(()=>{
    if(prevEnv===undefined)delete process.env.AI_CONTROLLER_NOTIFY_SEND
    else process.env.AI_CONTROLLER_NOTIFY_SEND=prevEnv
  })

  let handler,focusedWin=0
  const sent=[]
  const mainFrame={}
  let ready
  const electron={
    app:{whenReady:()=>({then(fn){ready=fn}}),on(){},getPath:()=>tmpDir},
    BrowserWindow:class{
      constructor(){
        this.webContents={
          mainFrame,setWindowOpenHandler(){},on(){},session:{setPermissionRequestHandler(){}},
          send:(ch,data)=>sent.push([ch,data])
        }
      }
      on(){} loadFile(){} isFocused(){return false} isDestroyed(){return false}
      isMinimized(){return false} restore(){} show(){} focus(){focusedWin++}
    },
    ipcMain:{handle(_ch,fn){handler=fn}},
    Notification:{isSupported:()=>true},
    safeStorage:{},dialog:{},shell:{}
  }
  vm.runInNewContext(
    fs.readFileSync(require.resolve('./desktop/main.cjs'),'utf8'),
    {URL,__dirname:path.resolve(__dirname,'desktop'),require:name=>name==='electron'?electron:require(name)}
  )
  ready()

  const action={id:'opt_0',label:'SQLite',type:'answer',questionId:'q1',action:'accept',content:{db:'sqlite'}}
  handler({senderFrame:mainFrame},{
    notify:{key:'p1/main',projectId:'p1',chatId:'main',title:'DB · App',body:'Welche DB?',actions:[action],viewing:false}
  })
  await new Promise(resolve=>setTimeout(resolve,150))
  const plain=v=>JSON.parse(JSON.stringify(v))
  assert.equal(focusedWin,0)
  assert.deepEqual(plain(sent),[['notification-action',{projectId:'p1',chatId:'main',action}]])
})

test('desktop sets Wayland/X11 desktop name and passes PNG window and notification icon',async t=>{
  const os=require('node:os')
  const path=require('node:path')
  const tmpDir=fs.mkdtempSync(path.join(os.tmpdir(),'aic-icon-test-'))
  t.after(()=>fs.rmSync(tmpDir,{recursive:true,force:true}))
  const iconFile=path.join(tmpDir,'icon.png')
  fs.writeFileSync(iconFile,Buffer.from([0x89,0x50,0x4e,0x47,0x0d,0x0a,0x1a,0x0a]))
  const argsFile=path.join(tmpDir,'notify-args.txt')
  const fakeNotify=path.join(tmpDir,'notify-send')
  fs.writeFileSync(fakeNotify,'#!/bin/sh\nprintf "%s\\n" "$@" > '+JSON.stringify(argsFile)+'\necho 7\n',{mode:0o755})
  const prevEnv=process.env.AI_CONTROLLER_NOTIFY_SEND
  process.env.AI_CONTROLLER_NOTIFY_SEND=fakeNotify
  t.after(()=>{
    if(prevEnv===undefined)delete process.env.AI_CONTROLLER_NOTIFY_SEND
    else process.env.AI_CONTROLLER_NOTIFY_SEND=prevEnv
  })

  const desktopNames=[]
  const winOpts=[]
  const notifOpts=[]
  const mainFrame={}
  let handler,ready
  const electron={
    app:{
      setDesktopName(name){desktopNames.push(name)},
      whenReady:()=>({then(fn){ready=fn}}),
      on(){}
    },
    BrowserWindow:class{
      constructor(opts){
        winOpts.push(opts)
        this.webContents={mainFrame,setWindowOpenHandler(){},on(){},session:{setPermissionRequestHandler(){}},send(){}}
      }
      on(){} loadFile(){} isFocused(){return false} isDestroyed(){return false}
    },
    ipcMain:{handle(_ch,fn){handler=fn}},
    Notification:class{
      static isSupported(){return true}
      constructor(opts){notifOpts.push(opts)}
      on(){} show(){} close(){}
    },
    safeStorage:{},dialog:{},shell:{}
  }
  vm.runInNewContext(
    fs.readFileSync(require.resolve('./desktop/main.cjs'),'utf8'),
    {URL,__dirname:tmpDir,require:name=>name==='electron'?electron:require(name)}
  )
  ready()

  if(process.platform==='linux'){
    assert.deepEqual(desktopNames,['ai-controller.desktop'])
  }
  assert.equal(winOpts.length,1)
  assert.equal(winOpts[0].icon,iconFile)

  handler({senderFrame:mainFrame},{
    notify:{key:'p1/main',projectId:'p1',chatId:'main',title:'Fertig',body:'Antwort bereit',viewing:false,useElectron:true}
  })
  assert.equal(notifOpts.length,1)
  assert.equal(notifOpts[0].icon,iconFile)

  if(process.platform==='linux'){
    handler({senderFrame:mainFrame},{
      notify:{key:'p1/act',projectId:'p1',chatId:'main',title:'Frage',body:'Weiter?',actions:[{id:'yes',label:'Ja'}],viewing:false}
    })
    await new Promise(resolve=>setTimeout(resolve,150))
    const args=fs.readFileSync(argsFile,'utf8').trim().split('\n')
    assert.ok(args.includes('--icon='+iconFile))
    assert.ok(args.includes('--hint=string:desktop-entry:ai-controller'))
  }
})
