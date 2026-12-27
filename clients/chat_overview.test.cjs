const test=require('node:test')
const assert=require('node:assert/strict')
const fs=require('node:fs')
const vm=require('node:vm')
const app=fs.readFileSync(__dirname+'/ui/app.js','utf8')
const overview=fs.readFileSync(__dirname+'/ui/chat_overview.js','utf8')
const part=(start,end)=>app.slice(app.indexOf(start),app.indexOf(end,app.indexOf(start)))

function setup(){
  const nodes={}
  function el(tag,text='',cls=''){
    return {tag,text,className:cls,children:[],style:{},dataset:{},
      get childElementCount(){return this.children.length},
      append(...kids){this.children.push(...kids)},
      replaceChildren(...kids){this.children=kids},
      setAttribute(k,v){this[k]=v},focus(){},querySelector(){return this},
      showModal(){this.open=true},close(){this.open=false;this.onclose()}
    }
  }
  const $=key=>nodes[key]??=el(key)
  const requests=[]
  const ctx=vm.createContext({
    $,el,document:{activeElement:null},fmtDeInt:n=>n.toLocaleString('de-DE'),
    config:{},current:'p',cid:'c1',chatId:()=>ctx.cid,
    project:()=>({id:'p',name:'Project',status:'running',model:'test'}),
    selectedChat:()=>({name:'Chat'}),draftKey:()=>ctx.cid,choices:new Map(),
    authLabel:()=>'auth',stamp(){},formatRunTimestamp:()=>'start',
    request:path=>new Promise((resolve,reject)=>requests.push({path,resolve,reject}))
  })
  vm.runInContext([
    part('function scopeFilesForDisplay','function worktreeFolderInfo'),
    part('function formatBytes','function fileBadge'),
    part('function formatCompactTokens','function renderContextUsage'),
    part('function uncachedInputTokens','function formatPromptTokenBreakdown'),
    part('function formatUsd','function formatBudgetPercent'),
    part('function formatRunSource','function openTriggeredChat'),
    overview
  ].join('\n'),ctx)
  return {ctx,$,requests}
}

test('overview scopes file and folder counts to the chat and marks incomplete snapshots',()=>{
  const {ctx}=setup()
  const files={'main.txt':{size:12},'worktrees/c1/d/sub/a':{size:1000},
    'worktrees/c1/d/b':{size:24},'worktrees/c2/c':{size:100}}
  assert.deepEqual([...ctx.sectionFiles({files},'c1')],['2','2 Ordner · 1,0 KB'])
  assert.deepEqual([...ctx.sectionFiles({files,truncated:true},'main')],['1+','0 Ordner · 12 B · Auszug'])
  assert.deepEqual([...ctx.sectionFiles({source:'snapshot',hasSnapshot:false},'main')],['–','Noch keine Sicherung'])
  assert.deepEqual([...ctx.sectionSecrets({granted:['a','b'],chatGranted:['a','c']})],[3,'2 im Projekt · 1 nur im Chat'])
})

test('mixed inclusive and exclusive cache accounting, missing metrics and price shares',()=>{
  const {ctx,$}=setup()
  const u={inputTokens:1000,cachedReadTokens:800,outputTokens:200}
  const data={totals:{inputTokens:2000,cachedReadTokens:1600,outputTokens:400,totalTokens:3200},
    prompts:[{usage:{...u,totalTokens:1200}},{usage:{...u,totalTokens:2000}}],
    measured:2,cost:{totalUsd:1.28,inputUsd:0.24,cachedReadUsd:0.18,outputUsd:0.86}}
  const state={metric:'cost'}
  ctx.renderSectionUsage(state,data)
  assert.equal(state.metrics[0].tokens,1200)
  assert.equal($('sectionUsd').textContent,'1,28 $')
  assert.equal($('sectionPlot').children[2].text,'18,8 %')
  ctx.renderSectionShares(state,'tokens')
  assert.equal($('sectionPlot').children[2].text,'37,5 %')
  assert.equal($('sectionPlot').children[8].text,'–')
  ctx.renderSectionUsage(state,{totals:{},cost:{},prompts:[]})
  assert.equal($('sectionUsd').textContent,'–')
  assert.equal($('sectionPlot').textContent,'Keine Werte für die Verteilung')
})

test('overview ignores stale results, isolates failures, and limits matching runs to three',async()=>{
  const {ctx,$,requests}=setup()
  ctx.openChatOverview()
  assert.deepEqual(requests.map(r=>r.path),['/p/usage?chatId=c1','/p/files?live=1&scope=c1','/p/secrets?chatId=c1','/p/scripts?chatId=c1&runScope=chat'])
  ctx.cid='c2'
  ctx.syncChatOverview(ctx.project(),ctx.selectedChat())
  assert.equal($('sections').open,false)
  ctx.openChatOverview()
  const runs=Array.from({length:5},(_,i)=>({project:'p',chat:'c2',source:'agent',script:'test'+i,status:'completed',exitCode:0}))
  requests[4].reject(Error('offline'))
  requests[6].resolve({granted:['new']})
  requests[7].resolve({enabled:[{}],runs,cronJobs:[{enabled:true},{enabled:false}]})
  requests[2].resolve({granted:['old','old2']})
  await new Promise(resolve=>setImmediate(resolve))
  assert.equal($('sectionTokens').children[0],'Nicht verfügbar')
  assert.equal($('secretsCount').textContent,1)
  assert.equal($('scriptsDetail').textContent,'1 geplanter Job')
  assert.equal($('sectionRuns').children.length,3)
  $('sectionRunHistory').onclick()
  assert.equal($('sectionHistoryList').children.length,5)
  $('chatTab').onclick()
  $('sectionMini').onclick()
  assert.equal($('sectionHome').hidden,true)
  $('chatTab').onclick()
  assert.equal($('sectionHome').hidden,false)
})

test('legacy project data cannot show other chats, downstream triggers or scheduled jobs',()=>{
  const {ctx}=setup()
  const run={project:'p',chat:'main',source:'agent'}
  const manual={...run,source:'manual'}
  const mixed=[{...run,chat:'other',triggers:[{chatId:'main'}]},run,
    {...manual,job:'job'}, {...run,source:'cron'}, {...run,chat:null},
    {...run,project:'other'},manual]
  assert.deepEqual(ctx.chatScriptRuns(mixed,'p','main'),[run,manual])
})

test('parameters keep argument boundaries, output and errors are plain expandable text',()=>{
  const {ctx}=setup()
  const run={args:['--path','two words','','<b>'],stdout:'<img src=x>',stderr:'bad',error:'failed',truncated:true}
  assert.equal(ctx.sectionArgs(run),'--path "two words" "" "<b>"')
  assert.equal(ctx.sectionArgs({}),'Keine Parameter')
  const [toggle,wrapper]=ctx.sectionRunOutput(run).children
  assert.equal(toggle.text,'Ausgabe (gekürzt)')
  assert.equal(toggle['aria-expanded'],'false')
  assert.equal(wrapper.inert,true)
  wrapper.getClientRects=()=>[]
  toggle.onclick()
  assert.equal(wrapper.inert,false)
  assert.equal(toggle['aria-expanded'],'true')
  assert.deepEqual(wrapper.children[0].children.map(n=>n.text),['Fehler','failed','stdout','<img src=x>','stderr','bad'])
  toggle.onclick()
  assert.equal(wrapper.inert,true)
  assert.equal(ctx.sectionRunOutput({}).textContent,'Keine Ausgabe')
})

test('back from run detail restores history, focus, overview and its scroll position',async()=>{
  const {ctx,$,requests}=setup()
  ctx.openChatOverview()
  const run={project:'p',chat:'c1',source:'manual',script:'test',status:'failed',args:['--test'],exitCode:1}
  requests[3].resolve({enabled:[],runs:[run]})
  await new Promise(resolve=>setImmediate(resolve))
  $('sections').scrollTop=220
  $('sectionRunHistory').onclick()
  assert.equal($('sectionHistory').hidden,false)
  $('sections').scrollTop=330
  const link=$('sectionHistoryList').children[0].children[0]
  ctx.document.activeElement=link
  link.isConnected=true
  let focused=false
  link.focus=()=>{focused=true}
  link.onclick()
  assert.equal($('sectionRunDetail').hidden,false)
  assert.equal($('sectionRunDetail').children[3].text,'--test')
  $('sections').oncancel({preventDefault(){}})
  assert.equal($('sectionHistory').hidden,false)
  assert.equal($('sections').scrollTop,330)
  assert.ok(focused)
  $('chatTab').onclick()
  assert.equal($('sectionHome').hidden,false)
  assert.equal($('sections').scrollTop,220)
  $('sectionRuns').children[0].children[0].onclick()
  $('chatTab').onclick()
  assert.equal($('sectionHome').hidden,false)
})
