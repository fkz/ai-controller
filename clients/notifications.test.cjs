const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')
const source=fs.readFileSync(__dirname+'/ui/notifications.js','utf8')

const plain=v=>JSON.parse(JSON.stringify(v))

function load(){
  const ctx=vm.createContext({Map,Set,Option:class{constructor(text,value){this.text=text;this.value=value}}})
  vm.runInContext(source,ctx)
  return ctx
}

test('collectAttention matches Aufmerksamkeit criteria and ignores archived, active, read and savedForLater',()=>{
  const {collectAttention}=load()
  const projects=[{
    id:'p1',name:'Alpha',chats:[
      {id:'main',name:'Hauptchat',completedAt:10},
      {id:'q',name:'Frage',progress:{step:'working',question:{id:'q1'}}},
      {id:'perm',name:'Freigabe',progress:{step:'working',question:{id:'p1',permission:true}}},
      {id:'busy',name:'Läuft',completedAt:5,progress:{step:'working'}},
      {id:'read',name:'Gelesen',completedAt:10,readThrough:10},
      {id:'later',name:'Später',completedAt:10,savedForLater:true},
      {id:'arch',name:'Alt',completedAt:10,archived:true}
    ]
  }]
  const map=collectAttention(projects,new Set())
  assert.deepEqual([...map.keys()].sort(),['p1/main','p1/perm','p1/q'])
  assert.equal(map.get('p1/main').reason,'Antwort fertig')
  assert.equal(map.get('p1/main').title,'Hauptchat · Alpha')
  assert.equal(map.get('p1/q').reason,'Rückfrage offen')
  assert.equal(map.get('p1/perm').reason,'Freigabe erforderlich')
})

test('desktop notifier seeds without alerting, alerts on new attention, clears on read and opens chat',async()=>{
  const {createNotifier}=load()
  const store=new Map()
  const calls=[]
  const opened=[]
  const nodes={}
  const $=id=>nodes[id]??={dataset:{},replaceChildren(...items){this.children=items}}
  const notifier=createNotifier({
    $,
    transport:async input=>{calls.push(input);return {supported:true,shown:true}},
    request:async()=>({}),
    isDesktop:true,
    isAndroid:false,
    storage:{getItem:k=>store.get(k)??null,setItem:(k,v)=>store.set(k,v)},
    getConfig:()=>({url:'http://127.0.0.1:8765'}),
    onOpenChat:(pid,cid)=>opened.push([pid,cid])
  })
  notifier.bindSettings()

  const initial=[{id:'p1',name:'Demo',chats:[{id:'main',name:'Hauptchat',completedAt:1}]}]
  notifier.sync(initial,{seed:true,current:null,chatId:null,viewingChat:false,actions:new Set()})
  assert.deepEqual(plain(calls),[{clearNotification:true}])

  // Polling same state does not notify.
  calls.length=0
  notifier.sync(initial,{current:null,chatId:null,viewingChat:false,actions:new Set()})
  assert.deepEqual(calls,[])

  // New chat finishes -> notifies.
  const finished=[{id:'p1',name:'Demo',chats:[
    {id:'main',name:'Hauptchat',completedAt:1},
    {id:'c2',name:'Tests',completedAt:2}
  ]}]
  notifier.sync(finished,{current:'p1',chatId:'main',viewingChat:true,actions:new Set()})
  assert.equal(calls.length,1)
  assert.equal(calls[0].notify.key,'p1/c2')
  assert.equal(calls[0].notify.title,'Tests · Demo')
  assert.equal(calls[0].notify.body,'Antwort fertig')
  assert.equal(calls[0].notify.viewing,false)

  // Question arrives on currently viewed chat -> passes viewing:true.
  calls.length=0
  const withQuestion=[{id:'p1',name:'Demo',chats:[
    {id:'main',name:'Hauptchat',completedAt:1,progress:{question:{id:'q1'}}},
    {id:'c2',name:'Tests',completedAt:2,readThrough:2}
  ]}]
  notifier.sync(withQuestion,{current:'p1',chatId:'main',viewingChat:true,actions:new Set()})
  assert.deepEqual(plain(calls[0]),{clearNotification:'p1/c2'})
  assert.equal(calls[1].notify.key,'p1/main')
  assert.equal(calls[1].notify.body,'Rückfrage offen')
  assert.equal(calls[1].notify.viewing,true)

  // Disabling desktop notifications suppresses further alerts.
  calls.length=0
  $('desktopNotifyEnabled').checked=false
  $('desktopNotifyEnabled').onchange()
  assert.deepEqual(plain(calls),[{clearNotification:true}])
  calls.length=0
  notifier.sync([{id:'p1',name:'Demo',chats:[{id:'main',name:'Hauptchat',completedAt:3}]}],
    {current:null,chatId:null,viewingChat:false,actions:new Set()})
  assert.deepEqual(calls,[])

  // Pending open chat waits until project exists.
  notifier.requestOpenChat('p2','c9',finished)
  assert.deepEqual(opened,[])
  notifier.sync([{id:'p2',name:'Zwei',chats:[{id:'c9',name:'Chat 9'}]}],{actions:new Set()})
  assert.deepEqual(opened,[['p2','c9']])
})

test('android UnifiedPush settings manage distributor selection, enable, test and disable',async()=>{
  const {createNotifier}=load()
  const transportCalls=[]
  const apiCalls=[]
  const opened=[]
  const nodes={}
  const $=id=>nodes[id]??={dataset:{},replaceChildren(...items){this.options=items;if(!this.value&&items[0])this.value=items[0].value}}
  let state={
    enabled:false,state:'unregistered',distributor:'',token:'',error:'',permission:true,
    distributors:[{package:'io.heckel.ntfy',label:'ntfy'},{package:'org.nextpush',label:'NextPush'}]
  }
  const notifier=createNotifier({
    $,
    transport:async input=>{
      transportCalls.push(input)
      if(input.pushStatus)return structuredClone(state)
      if(input.pushEnable){
        state={...state,enabled:true,state:'registered',distributor:input.pushEnable,token:'tok-1'}
        return structuredClone(state)
      }
      if(input.pushDisable){
        state={...state,enabled:false,state:'unregistered',token:''}
        return structuredClone(state)
      }
      if(input.takePendingChat)return {projectId:'p1',chatId:'c2'}
      return null
    },
    request:async(path,body)=>{
      apiCalls.push([path,body])
      return path.startsWith('/push?')?{count:1,registered:true}:{ok:true,sent:1}
    },
    isDesktop:false,
    isAndroid:true,
    storage:{getItem:()=>null,setItem(){}},
    getConfig:()=>({url:'https://controller.example'}),
    onOpenChat:(pid,cid)=>opened.push([pid,cid])
  })
  notifier.bindSettings()
  await notifier.refreshSettings()
  assert.equal($('pushStatus').textContent,'Deaktiviert')
  assert.equal($('pushToggle').textContent,'Aktivieren')
  assert.equal($('pushTest').hidden,true)

  $('pushDistributor').value='io.heckel.ntfy'
  await $('pushToggle').onclick()
  assert.equal(transportCalls.at(-1).pushEnable,'io.heckel.ntfy')
  assert.equal($('pushStatus').textContent,'Aktiv über ntfy')
  assert.equal($('pushToggle').textContent,'Deaktivieren')
  assert.equal($('pushTest').hidden,false)

  await $('pushTest').onclick()
  assert.deepEqual(plain(apiCalls.at(-1)),['/push',{action:'test',token:'tok-1'}])

  $('pushDistributor').value='org.nextpush'
  $('pushDistributor').onchange()
  assert.equal($('pushToggle').textContent,'Distributor wechseln')
  await $('pushToggle').onclick()
  assert.equal(transportCalls.at(-1).pushEnable,'org.nextpush')
  assert.equal($('pushStatus').textContent,'Aktiv über NextPush')

  await $('pushToggle').onclick()
  assert.equal(transportCalls.at(-1).pushDisable,true)
  assert.equal($('pushStatus').textContent,'Deaktiviert')

  // Seed sync checks pending chat intent on Android.
  notifier.sync([{id:'p1',name:'Proj',chats:[{id:'c2',name:'Chat 2'}]}],{seed:true})
  await new Promise(resolve=>setImmediate(resolve))
  assert.deepEqual(opened,[['p1','c2']])
})
