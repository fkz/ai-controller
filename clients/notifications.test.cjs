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
      {id:'waitingQuota',name:'Wartet',completedAt:10,quotaResume:true},
      {id:'quotaErr',name:'Limit',completedAt:11,quotaFailure:true,lastReplyPreview:'Nutzungslimit erreicht. Du kannst die Fortsetzung vormerken.'},
      {id:'arch',name:'Alt',completedAt:10,archived:true}
    ]
  }]
  const map=collectAttention(projects,new Set())
  assert.deepEqual([...map.keys()].sort(),['p1/main','p1/perm','p1/q','p1/quotaErr'])
  assert.equal(map.get('p1/main').reason,'Antwort fertig')
  assert.equal(map.get('p1/main').title,'Hauptchat · Alpha')
  assert.equal(map.get('p1/q').reason,'Rückfrage offen')
  assert.equal(map.get('p1/perm').reason,'Freigabe erforderlich')
  assert.equal(map.get('p1/quotaErr').reason,'Nutzungslimit erreicht. Du kannst die Fortsetzung vormerken.')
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

  // The WebView can receive a tap before the connection has loaded projects.
  assert.equal(notifier.requestOpenChat('p1','c2',[]),false)
  const loaded=[{id:'p1',chats:[{id:'c2'}]}]
  notifier.sync(loaded,{seed:true})
  notifier.sync(loaded)
  assert.deepEqual(opened,[['p1','c2']])

  // A stale project list must not redirect a new chat to the main chat.
  opened.length=0
  assert.equal(notifier.requestOpenChat('p1','c2',[{id:'p1',chats:[{id:'main'}]}]),false)
  assert.deepEqual(opened,[])
  notifier.sync(loaded)
  assert.deepEqual(opened,[['p1','c2']])
})

test('rich notifications include unread previews, question choices, permission actions and handle direct replies',async()=>{
  const {collectAttention,createNotifier}=load()
  const projects=[{
    id:'p1',name:'Werkstatt',chats:[
      {
        id:'unread',name:'Analyse',completedAt:100.5,
        lastReplyPreview:'Alle Tests laufen jetzt wieder grün.'
      },
      {
        id:'q_small',name:'Datenbank',
        progress:{
          step:'working',
          question:{
            id:'q-1',chatId:'q_small',
            fields:{
              db:{
                type:'string',title:'Welche Datenbank sollen wir nutzen?',
                oneOf:[
                  {const:'sqlite',title:'SQLite',description:'Lokal und einfach'},
                  {const:'pg',title:'PostgreSQL',description:'Skalierbar'},
                  {const:'None of the above',title:'None of the above'}
                ],
                _meta:{codex:{isSecret:false}}
              },
              db_note:{type:'string',_meta:{codex:{role:'user_note',questionId:'db',isSecret:false}}}
            }
          }
        }
      },
      {
        id:'q_many',name:'Farbe',
        progress:{
          step:'working',
          question:{
            id:'q-2',chatId:'q_many',
            fields:{
              color:{
                type:'string',title:'Welche Farbe?',
                oneOf:[
                  {const:'a',title:'Rot'},{const:'b',title:'Blau'},
                  {const:'c',title:'Grün'},{const:'d',title:'Gelb'}
                ],
                _meta:{codex:{isSecret:false}}
              }
            }
          }
        }
      },
      {
        id:'perm',name:'Build',
        progress:{
          step:'working',
          question:{
            id:'p-1',chatId:'perm',permission:true,
            permissionSummary:'Run command: npm test',
            fields:{
              permission:{
                type:'string',title:'Run command\n{"command":"npm test"}',
                oneOf:[
                  {const:'once-id',title:'Einmal erlauben'},
                  {const:'always-id',title:'Dauerhaft erlauben (Antigravity)'},
                  {const:'task-id',title:'Identischen Befehl für diesen Auftrag erlauben'}
                ],
                _meta:{codex:{isSecret:false}}
              }
            }
          }
        }
      },
      {
        id:'sec',name:'Deploy',
        progress:{
          step:'working',
          question:{
            id:'s-1',chatId:'sec',
            secretRequest:{supportsDuration:true,name:'gh-token',reason:'Für Release-Upload',exists:true}
          }
        }
      },
      {
        id:'scr',name:'Release',
        progress:{
          step:'working',
          question:{
            id:'sc-1',chatId:'scr',
            scriptRequest:{supportsDuration:true,supportsExact:true,name:'deploy-prod',reason:'Version 2.0 ausrollen',target:'controller'}
          }
        }
      }
    ]
  }]

  const map=collectAttention(projects,new Set())
  assert.equal(map.get('p1/unread').reason,'Alle Tests laufen jetzt wieder grün.')
  assert.deepEqual(plain(map.get('p1/unread').actions),[
    {id:'read',label:'Als gelesen',type:'read',completedAt:100.5}
  ])

  const qSmall=map.get('p1/q_small')
  assert.match(qSmall.reason,/Welche Datenbank sollen wir nutzen\?/)
  assert.match(qSmall.reason,/SQLite – Lokal und einfach/)
  assert.deepEqual(plain(qSmall.actions),[
    {id:'opt_0',label:'SQLite',type:'answer',questionId:'q-1',action:'accept',content:{db:'sqlite'}},
    {id:'opt_1',label:'PostgreSQL',type:'answer',questionId:'q-1',action:'accept',content:{db:'pg'}}
  ])

  const qMany=map.get('p1/q_many')
  assert.match(qMany.reason,/Optionen: Rot, Blau, Grün, Gelb/)
  assert.deepEqual(plain(qMany.actions),[])

  const perm=map.get('p1/perm')
  assert.equal(perm.reason,'Freigabe: Run command: npm test')
  assert.deepEqual(plain(perm.actions).map(a=>[a.label,a.action,a.content]),[
    ['Einmal erlauben','accept',{permission:'once-id'}],
    ['Für Auftrag','accept',{permission:'task-id'}],
    ['Ablehnen','cancel',{}]
  ])

  const sec=map.get('p1/sec')
  assert.equal(sec.reason,'Secret „gh-token“ angefragt: Für Release-Upload')
  assert.deepEqual(plain(sec.actions).map(a=>[a.label,a.action,a.content]),[
    ['Chat · 1 Std.','accept',{mode:'grant_existing',name:'gh-token',scope:'chat',durationMinutes:60}],
    ['Ablehnen','cancel',{}]
  ])

  const scr=map.get('p1/scr')
  assert.equal(scr.reason,'Skript „deploy-prod“ ausführen: Version 2.0 ausrollen')
  assert.deepEqual(plain(scr.actions).map(a=>[a.label,a.action,a.content]),[
    ['Ausführen','accept',{autoApprove:false,scope:'once'}],
    ['Chat · exakt · 1 Std.','accept',{autoApprove:true,scope:'chat',exact:true,durationMinutes:60}],
    ['Ablehnen','cancel',{}]
  ])

  // Test handleNotificationAction for answer and read.
  const apiCalls=[], cleared=[], opened=[]
  let refreshed=0, failNext=false
  const notifier=createNotifier({
    $:()=>({}),
    transport:async input=>{cleared.push(input);return {ok:true}},
    request:async(path,body)=>{
      apiCalls.push([path,body])
      if(failNext){failNext=false;throw Error('HTTP 502 Netzwerkfehler')}
      return {ok:true}
    },
    isDesktop:true,isAndroid:false,
    storage:{getItem:()=>null,setItem(){}},
    getConfig:()=>({url:'http://127.0.0.1:8765'}),
    onOpenChat:(pid,cid)=>opened.push([pid,cid]),
    onRefresh:()=>{refreshed++}
  })

  await notifier.handleNotificationAction({
    projectId:'p1',chatId:'q_small',action:qSmall.actions[0]
  })
  assert.deepEqual(plain(apiCalls.at(-1)),['/p1/answer',{id:'q-1',chatId:'q_small',action:'accept',content:{db:'sqlite'}}])
  assert.equal(refreshed,1)
  assert.deepEqual(opened,[])

  await notifier.handleNotificationAction({
    projectId:'p1',chatId:'unread',action:map.get('p1/unread').actions[0]
  })
  assert.deepEqual(plain(apiCalls.at(-1)),['/p1/read',{chatId:'unread',completedAt:100.5}])
  assert.equal(refreshed,2)

  // Failed answer opens the chat as fallback.
  failNext=true
  await notifier.handleNotificationAction({
    projectId:'p1',chatId:'q_small',action:qSmall.actions[1]
  })
  assert.deepEqual(opened,[['p1','q_small']])
})

test('Android completion fallback resolves once on fresh sync, including cold start',()=>{
  const {createNotifier}=load()
  const opened=[]
  const notifier=createNotifier({isAndroid:true,transport:async()=>{},onOpenChat:(...ids)=>opened.push(ids)})
  const list=[{id:'p',chats:[
    {id:'old',completedAt:9},{id:'new',completedAt:10},
    {id:'read',completedAt:11,readThrough:11},{id:'busy',completedAt:12},
    {id:'saved',completedAt:13,savedForLater:true}
  ]}]
  notifier.requestLatestCompletion()
  notifier.sync(list,{seed:true,actions:new Set(['p/busy'])})
  notifier.sync(list)
  assert.deepEqual(opened,[['p','new']])
  notifier.requestLatestCompletion()
  notifier.sync([])
  notifier.sync(list)
  assert.equal(opened.length,1)
  notifier.requestLatestCompletion()
  notifier.requestOpenChat('p','old',list)
  notifier.sync(list)
  assert.deepEqual(opened.at(-1),['p','old'])
})
