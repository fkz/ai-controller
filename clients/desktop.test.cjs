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
