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
    part('function formatCompactTokens','function formatBytes'),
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

test('model tables separate rates, measured tokens, fallback and unavailable prices',()=>{
  const {ctx,$}=setup()
  const data={cost:{totalUsd:1},prompts:[],byModel:[
    {model:'gpt-5.4-mini',measured:1,prompts:1,totalTokens:1200,inputTokens:1000,cachedReadTokens:800,
      cost:{uncachedInputTokens:200,billableOutputTokens:200},usdPerMillion:{input:0.75,cachedRead:0.075,output:4.5}},
    {model:'custom',fallback:true,rateModel:'other',prompts:1,measured:0}
  ]}
  ctx.renderSectionUsage({page:'usage',metric:'cost'},data)
  const [mini,custom]=$('sectionBreakdown').children
  assert.equal(mini.children[0].children[0].text,'gpt-5.4-mini')
  const rows=mini.children[2].children
  assert.deepEqual(rows[1].children.map(c=>c.text),['Eingabe ohne Cache','200','0,75','–'])
  assert.deepEqual(rows[2].children.map(c=>c.text),['Cache gelesen','800','0,075','–'])
  assert.match(custom.children[2].text,/Ersatztarif.*other/)
  assert.equal(custom.children[3].children[1].children[2].text,'–')
})

test('scope changes keep the chat and ignore late results, reuse cached data and restore home totals',async()=>{
  const {ctx,$,requests}=setup()
  const p={id:'p',name:'Project',model:'test',chats:[{id:'c1',name:'One',lastSeq:1}]}
  ctx.project=()=>p
  ctx.openChatOverview()
  $('sectionMini').onclick()
  $('scopeProject').onclick()
  assert.equal(requests[4].path,'/p/usage')
  const data={prompts:[],measured:0,totals:{},scope:'project',cost:{totalUsd:42}}
  requests[4].resolve(data)
  requests[0].resolve({...data,scope:'chat',cost:{totalUsd:5},windowUsage:{used:100,size:1000}})
  await new Promise(resolve=>setImmediate(resolve))
  assert.equal($('sectionUsd').textContent,'42,00 $')
  assert.equal($('sectionContext').hidden,true)
  ctx.syncChatOverview(p,ctx.selectedChat())
  assert.equal(requests.length,5)
  ctx.switchUsageScope('another/chat')
  assert.equal(requests[5].path,'/p/usage?chatId=another%2Fchat')
  assert.equal(ctx.chatId(),'c1')
  $('chatTab').onclick()
  assert.equal($('sectionUsd').textContent,'5,00 $')
  assert.equal($('sectionContext').hidden,false)
  assert.equal($('sectionHome').hidden,false)
  assert.equal(requests.length,6)
})

test('context shortcut opens only usage and paginates without additional requests',async()=>{
  const {ctx,$,requests}=setup()
  ctx.openChatOverview('usage')
  assert.equal(requests.length,1)
  requests[0].resolve({prompts:Array.from({length:51},(_,time)=>({time})),measured:0,totals:{}})
  await new Promise(resolve=>setImmediate(resolve))
  const details=$('sectionDetails')
  const count=()=>details.children.filter(child=>child.className==='metric usage-prompt').length
  assert.equal(count(),50)
  details.children.at(-1).onclick()
  assert.equal(count(),51)
  assert.equal(requests.length,1)
})

test('usage refreshes changed measurements and quota estimates without polling unchanged reports',async()=>{
  const {ctx,requests,$}=setup()
  const chat={id:'c1',name:'Chat',lastSeq:10}
  ctx.selectedChat=()=>chat
  let now=10000
  ctx.Date={now:()=>now}
  ctx.openChatOverview('usage')
  const data={prompts:[],measured:0,totals:{},cost:{totalUsd:1}}
  requests[0].resolve(data)
  await new Promise(resolve=>setImmediate(resolve))
  now+=6000
  ctx.syncChatOverview(ctx.project(),chat)
  assert.equal(requests.length,1)
  chat.lastSeq++
  ctx.syncChatOverview(ctx.project(),chat)
  assert.equal(requests.length,2)
  requests[1].resolve({...data,cost:{totalUsd:2}})
  await new Promise(resolve=>setImmediate(resolve))
  assert.equal($('sectionUsd').textContent,'2,00 $')
  ctx.refreshSectionUsage()
  assert.equal(requests.length,3)
  assert.equal($('sectionUsd').textContent,'2,00 $')
})

test('only consecutive calls with identical script, target, source and argument list form a group',()=>{
  const {ctx}=setup()
  const run={script:'check',source:'agent',target:'worker',args:['a b','c']}
  const same={...run,args:[...run.args],status:'failed'}
  for(const change of [{script:'other'},{target:'controller'},{source:'manual'},
    {args:['a','b','c']},{args:['c','a b']},{args:['a b','c','']},{args:['a b','C']}]){
    const groups=ctx.groupScriptRuns([run,same,{...run,...change},run,same])
    assert.deepEqual(Array.from(groups,g=>g.length),[2,1,2])
  }
})

test('overview and history show latest output and mixed results, with older logs in the group',async()=>{
  const {ctx,$,requests}=setup()
  ctx.openChatOverview()
  const run={project:'p',chat:'c1',script:'check',args:[],source:'agent',status:'completed'}
  const runs=Array.from({length:7},(_,i)=>({...run,startedAt:1700000000-i*60,stdout:'log '+i}))
  runs[2].status='failed'
  requests[3].resolve({enabled:[],runs:[...runs,{...run,script:'other'},run,{...run,script:'last'}]})
  await new Promise(resolve=>setImmediate(resolve))
  assert.equal($('sectionRuns').childElementCount,3)
  const [link,output]=$('sectionRuns').children[0].children
  const [title,args,range,meta]=link.children[0].children
  assert.equal(title.text,'7 × check')
  assert.equal(args.text,'Keine Parameter')
  assert.match(range.text,/\d+:\d+:\d+.*–.*\d+:\d+:\d+/)
  assert.equal(meta.children[0].text,'6 erfolgreich')
  assert.equal(meta.children[2].text,'1 fehlgeschlagen')
  function expand(panel,expected){
    const [toggle,reveal]=panel.children
    assert.equal(toggle['aria-expanded'],'false')
    reveal.getClientRects=()=>[]
    toggle.onclick()
    assert.equal(reveal.children[0].children[1].text,expected)
  }
  assert.equal(output.children[0].text,'Neueste Ausgabe')
  expand(output,'log 0')
  link.onclick()
  assert.equal($('sectionGroup').hidden,false)
  $('chatTab').onclick()
  assert.equal($('sectionHome').hidden,false)
  $('sectionRunHistory').onclick()
  assert.equal($('sectionHistoryList').childElementCount,4)
  $('sectionHistoryList').children[0].children[0].onclick()
  const rows=$('sectionGroup').children.slice(2)
  assert.equal(rows.length,7)
  const [oldLink,oldOutput]=rows[2].children
  expand(oldOutput,'log 2')
  $('sections').scrollTop=150
  oldLink.onclick()
  assert.equal($('sectionRunDetail').hidden,false)
  assert.equal($('sectionRunDetail').children.at(-1).children[1].children[0].children[1].text,'log 2')
  $('chatTab').onclick()
  assert.equal($('sectionGroup').hidden,false)
  assert.equal($('sections').scrollTop,150)
  assert.equal(oldOutput.children[0]['aria-expanded'],'true')
  $('chatTab').onclick()
  assert.equal($('sectionHistory').hidden,false)
  $('chatTab').onclick()
  assert.equal(output.children[0]['aria-expanded'],'true')
})
