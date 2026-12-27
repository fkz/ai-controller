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
      append(...kids){this.children.push(...kids)},
      replaceChildren(...kids){this.children=kids},
      setAttribute(k,v){this[k]=v},focus(){},querySelector(){return this},
      showModal(){this.open=true},close(){this.open=false;this.onclose()}
    }
  }
  const $=key=>nodes[key]??=el(key)
  const requests=[]
  const ctx=vm.createContext({
    $,el,fmtDeInt:n=>n.toLocaleString('de-DE'),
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

test('overview ignores stale results, isolates failures, and limits project runs to three',async()=>{
  const {ctx,$,requests}=setup()
  ctx.openChatOverview()
  assert.deepEqual(requests.map(r=>r.path),['/p/usage?chatId=c1','/p/files?live=1&scope=c1','/p/secrets?chatId=c1','/p/scripts?chatId=c1'])
  ctx.cid='c2'
  ctx.syncChatOverview(ctx.project(),ctx.selectedChat())
  assert.equal($('sections').open,false)
  ctx.openChatOverview()
  const runs=Array.from({length:5},(_,i)=>({script:'test'+i,status:'completed',exitCode:0}))
  requests[4].reject(Error('offline'))
  requests[6].resolve({granted:['new']})
  requests[7].resolve({enabled:[{}],runs,cronJobs:[{enabled:true},{enabled:false}]})
  requests[2].resolve({granted:['old','old2']})
  await new Promise(resolve=>setImmediate(resolve))
  assert.equal($('sectionTokens').children[0],'Nicht verfügbar')
  assert.equal($('secretsCount').textContent,1)
  assert.equal($('scriptsDetail').textContent,'1 geplanter Job')
  assert.equal($('sectionRuns').children.length,3)
  $('sectionMini').onclick()
  assert.equal($('sectionHome').hidden,true)
  $('chatTab').onclick()
  assert.equal($('sectionHome').hidden,false)
})
