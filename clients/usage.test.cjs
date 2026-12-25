const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')
const source=fs.readFileSync(__dirname+'/ui/app.js','utf8')

function loadUsageHelpers(extra={}){
  const nodes={}
  const make=(tag,text='',cls='')=>({
    tag,text,cls,className:cls,title:'',hidden:false,style:{},attrs:{},children:[],disabled:false,
    append(...items){this.children.push(...items)},
    replaceChildren(...items){this.children=[...items]},
    setAttribute(k,v){this.attrs[k]=v}
  })
  const $=id=>nodes[id]??=make('button')
  const part=(from,to)=>source.slice(source.indexOf(from),source.indexOf(to,source.indexOf(from)))
  const selectedChats=new Map()
  const calls=[]
  const ctx=vm.createContext({
    $,
    el:make,
    current:'p1',
    usage:true,
    files:false,
    secretsTab:false,
    scriptsTab:false,
    usageScope:'chat',
    selectedChats,
    fileBrowser:{scope:''},
    chatId:()=>selectedChats.get('p1')||'main',
    limitsNodes:()=>[make('div','LIMITS','quota-section')],
    loadLimits(){calls.push('loadLimits')},
    render(){calls.push('render')},
    resetView(){calls.push('resetView')},
    refreshView(){calls.push('refreshView')},
    ...extra
  })
  vm.runInNewContext(part('const tabName=','function resetView(')+';this.viewKey=viewKey;',ctx)
  vm.runInNewContext(part('function formatCompactTokens','function formatBytes'),ctx)
  return {ctx,calls,selectedChats,$}
}

function collectText(node){
  if(!node)return ''
  const parts=[node.text||'',...(node.children||[]).map(collectText)]
  return parts.filter(Boolean).join(' ')
}

function findAll(nodes,pred){
  const out=[]
  const walk=n=>{
    if(!n)return
    if(pred(n))out.push(n)
    for(const c of n.children||[])walk(c)
  }
  for(const n of Array.isArray(nodes)?nodes:[nodes])walk(n)
  return out
}

test('formatUsd and formatBudgetPercent format edge values cleanly',()=>{
  const {ctx}=loadUsageHelpers()
  assert.equal(ctx.formatUsd(null),'–')
  assert.equal(ctx.formatUsd(0),'0,00 $')
  assert.equal(ctx.formatUsd(0.0004),'< 0,001 $')
  assert.equal(ctx.formatUsd(0.004),'0,004 $')
  assert.equal(ctx.formatUsd(1.42),'1,42 $')

  assert.equal(ctx.formatBudgetPercent(null),'–')
  assert.equal(ctx.formatBudgetPercent(0),'0 %')
  assert.equal(ctx.formatBudgetPercent(0.04),'< 0,1 %')
  assert.equal(ctx.formatBudgetPercent(3.45),'~3,5 %')
  assert.equal(ctx.formatBudgetPercent(24.6),'~25 %')
})

test('viewKey includes chatId in chat scope and omits it in project scope',()=>{
  const {ctx,selectedChats}=loadUsageHelpers()
  assert.equal(ctx.viewKey(),'p1/usage?chatId=main')
  selectedChats.set('p1','c2')
  assert.equal(ctx.viewKey(),'p1/usage?chatId=c2')
  ctx.setUsageScope('project')
  assert.equal(ctx.viewKey(),'p1/usage')
  ctx.setUsageScope('chat')
  assert.equal(ctx.viewKey(),'p1/usage?chatId=c2')
})

test('usageViewNodes renders per-chat view with API cost and weekly budget heuristic',()=>{
  const {ctx,calls,selectedChats}=loadUsageHelpers()
  selectedChats.set('p1','c2')
  const proj={
    id:'p1',auth:'chatgpt',
    chats:[
      {id:'main',name:'Hauptchat',auth:'chatgpt'},
      {id:'c2',name:'Refactor',auth:'chatgpt'}
    ]
  }
  const data={
    scope:'chat',
    chatId:'c2',
    measured:1,
    vmSeconds:3600,
    vmHours:1,
    totals:{totalTokens:500000,inputTokens:200000,cachedReadTokens:200000,cachedWriteTokens:0,outputTokens:100000,thoughtTokens:20000},
    cost:{currency:'USD',totalUsd:2.05,inputUsd:0.5,cachedReadUsd:0.05,cachedWriteUsd:0,outputUsd:1.5,pricedPrompts:1,fallbackPrompts:0,unpricedPrompts:0},
    weeklyBudget:{
      providers:[{
        provider:'chatgpt',label:'ChatGPT (Codex)',plan:'Plus',
        estimatedWeeklyUsd:100,source:'calibrated',
        usd:2.05,percent:2.05,windowUsd:2.05,windowPercent:2.05
      }],
      apiKeyUsd:0,
      hasSubscriptionUsage:true
    },
    prompts:[{
      seq:10,chatId:'c2',chatName:'Refactor',time:1766400000,model:'gpt-5.4',auth:'chatgpt',
      purpose:'user',toolCalls:2,compacted:false,reason:'Nutzereingabe · inkl. 2 Tool-Aufrufe',
      usage:{totalTokens:500000,inputTokens:200000,cachedReadTokens:200000,outputTokens:100000,thoughtTokens:20000},
      cost:{usd:2.05,rateModel:'gpt-5.4',fallback:false},
      weeklyBudgetPercent:2.05
    },{
      seq:11,chatId:'c2',chatName:'Refactor',time:1766400020,model:'gpt-5.4',auth:'chatgpt',
      purpose:'suggestion',toolCalls:0,compacted:false,reason:'Vorschlag nächste Chateingabe',
      usage:{totalTokens:600,inputTokens:500,outputTokens:100},
      cost:{usd:0.002,rateModel:'gpt-5.4',fallback:false},
      weeklyBudgetPercent:0.002
    }],
    byModel:[
      {model:'gpt-5.4',prompts:2,measured:2,totalTokens:500600,inputTokens:200500,cachedReadTokens:200000,outputTokens:100100,thoughtTokens:20000,costUsd:2.052,weeklyBudgetPercent:2.05}
    ],
    byPurpose:[
      {purpose:'user_tools',label:'Nutzereingabe mit Tool-Aufrufen',prompts:1,measured:1,totalTokens:500000,costUsd:2.05,weeklyBudgetPercent:2.05},
      {purpose:'suggestion',label:'Vorschlag nächste Chateingabe',prompts:1,measured:1,totalTokens:600,costUsd:0.002,weeklyBudgetPercent:0.0}
    ],
    windowUsage:{used:210000,size:1050000,percent:20,estimated:false,sizeEstimated:false}
  }

  const nodes=ctx.usageViewNodes(data,proj)
  const text=nodes.map(collectText).join(' ')
  assert.match(text,/Aktueller Chat · Refactor/)
  assert.match(text,/Ganzes Projekt/)
  assert.match(text,/≈ 2,05 \$/)
  assert.match(text,/~2,1 %/)
  assert.match(text,/Kalibriert aus aktuellem Wochenfenster/)
  assert.match(text,/Kontextfenster/)
  assert.match(text,/210\.000 \/ 1\.050\.000 Token belegt/)
  assert.match(text,/NACH MODELL/)
  assert.match(text,/NACH BENUTZUNGSART/)
  assert.match(text,/Nutzereingabe mit Tool-Aufrufen/)
  assert.match(text,/Cache gelesen: 200\.000/)
  assert.match(text,/Eingabe: 200\.000/)
  assert.match(text,/Ausgabe: 100\.000/)
  assert.match(text,/Reasoning: 20\.000/)
  assert.match(text,/Nutzereingabe · inkl\. 2 Tool-Aufrufe/)
  assert.match(text,/Vorschlag nächste Chateingabe/)
  assert.doesNotMatch(text,/VM-Laufzeit/)
  assert.doesNotMatch(text,/PRO CHAT/)

  // Clicking "Ganzes Projekt" switches scope and refreshes view
  const buttons=findAll(nodes,n=>n.tag==='button')
  const projBtn=buttons.find(b=>b.text==='Ganzes Projekt')
  assert.equal(projBtn.attrs['aria-pressed'],'false')
  projBtn.onclick()
  assert.equal(ctx.usageScope,'project')
  assert.deepEqual(calls,['resetView','refreshView'])
})

test('usageViewNodes renders project view with clickable per-chat breakdown and API-key notice',()=>{
  const {ctx,calls,selectedChats}=loadUsageHelpers({usageScope:'project'})
  const proj={
    id:'p1',auth:'api-key',
    chats:[
      {id:'main',name:'Hauptchat',auth:'api-key'},
      {id:'c2',name:'Bugfix',auth:'api-key'}
    ]
  }
  const data={
    scope:'project',
    chatId:null,
    measured:2,
    vmSeconds:5400,
    vmHours:2,
    totals:{totalTokens:300000,inputTokens:200000,cachedReadTokens:0,cachedWriteTokens:0,outputTokens:100000,thoughtTokens:null},
    cost:{currency:'USD',totalUsd:2.0,inputUsd:0.5,cachedReadUsd:0,cachedWriteUsd:0,outputUsd:1.5,pricedPrompts:2,fallbackPrompts:0,unpricedPrompts:0},
    weeklyBudget:{providers:[],apiKeyUsd:2.0,hasSubscriptionUsage:false},
    chats:[
      {chatId:'c2',name:'Bugfix',auth:'api-key',prompts:1,measured:1,totalTokens:200000,costUsd:1.4,weeklyBudgetPercent:null,lastTime:200},
      {chatId:'main',name:'Hauptchat',auth:'api-key',prompts:1,measured:1,totalTokens:100000,costUsd:0.6,weeklyBudgetPercent:null,lastTime:100}
    ],
    prompts:[
      {seq:1,chatId:'main',chatName:'Hauptchat',time:1766400000,model:'gpt-5.4',auth:'api-key',usage:{totalTokens:100000},cost:{usd:0.6},weeklyBudgetPercent:null},
      {seq:2,chatId:'c2',chatName:'Bugfix',time:1766400100,model:'gpt-5.4',auth:'api-key',usage:{totalTokens:200000},cost:{usd:1.4},weeklyBudgetPercent:null}
    ]
  }

  const nodes=ctx.usageViewNodes(data,proj)
  const text=nodes.map(collectText).join(' ')
  assert.match(text,/API-Kosten \(Schätzung\)/)
  assert.match(text,/Nach Verbrauch/)
  assert.match(text,/VM-Laufzeit/)
  assert.match(text,/PRO CHAT/)
  assert.match(text,/Bugfix/)

  // Clicking a chat row opens that chat's usage view directly
  const chatRows=findAll(nodes,n=>n.cls.includes('usage-chat-row'))
  assert.equal(chatRows.length,2)
  chatRows[0].onclick()
  assert.equal(selectedChats.get('p1'),'c2')
  assert.equal(ctx.usageScope,'chat')
  assert.deepEqual(calls,['render','resetView','refreshView'])
})

test('renderContextUsage shows compact fill bar, warning thresholds and hides when empty',()=>{
  const {ctx,$}=loadUsageHelpers()
  ctx.renderContextUsage({id:'main',contextUsage:null})
  assert.equal($('contextUsage').hidden,true)

  ctx.renderContextUsage({
    id:'main',
    contextUsage:{used:189420,size:1050000,percent:18.0,estimated:false,sizeEstimated:false}
  })
  assert.equal($('contextUsage').hidden,false)
  assert.equal($('contextUsage').className,'context-usage')
  assert.match(collectText($('contextUsage')),/18 % Kontext · 189k \/ 1,05M/)
  assert.match($('contextUsage').title,/189\.420 \/ 1\.050\.000/)

  ctx.renderContextUsage({
    id:'main',
    contextUsage:{used:750000,size:1000000,percent:75.0,estimated:true,sizeEstimated:false}
  })
  assert.equal($('contextUsage').className,'context-usage warn')
  assert.match(collectText($('contextUsage')),/~75 % Kontext · 750k \/ 1M/)

  ctx.renderContextUsage({
    id:'main',
    contextUsage:{used:950000,size:1000000,percent:95.0,estimated:false,sizeEstimated:false}
  })
  assert.equal($('contextUsage').className,'context-usage high')
})

test('usageViewNodes paginates large prompt lists and expands on demand',()=>{
  let shown=0
  const proj={id:'p1',auth:'chatgpt',chats:[{id:'main',name:'Hauptchat',auth:'chatgpt'}]}
  const prompts=Array.from({length:75},(_,i)=>({
    seq:i+1,chatId:'main',chatName:'Hauptchat',time:1766400000+i*10,model:'gpt-6.2-sol',auth:'chatgpt',
    purpose:'user',toolCalls:0,compacted:false,
    usage:{totalTokens:1000+i,inputTokens:900,outputTokens:100+i},
    cost:{usd:0.01},weeklyBudgetPercent:0.01
  }))
  const data={
    scope:'chat',chatId:'main',measured:75,vmSeconds:0,vmHours:0,
    totals:{totalTokens:75000,inputTokens:67500,cachedReadTokens:0,cachedWriteTokens:0,outputTokens:7500,thoughtTokens:null},
    cost:{currency:'USD',totalUsd:0.75,inputUsd:0.1,cachedReadUsd:0,cachedWriteUsd:0,outputUsd:0.65,pricedPrompts:75,fallbackPrompts:0,unpricedPrompts:0},
    weeklyBudget:{providers:[],apiKeyUsd:0,hasSubscriptionUsage:false},
    prompts
  }
  const {ctx}=loadUsageHelpers({
    lastUsageData:data,
    project:()=>proj,
    show(){shown++}
  })
  const first=ctx.usageViewNodes(data,proj)
  const firstRows=findAll(first,n=>n.cls==='metric usage-prompt')
  assert.equal(firstRows.length,50)
  const moreBtn=findAll(first,n=>n.cls==='usage-more-btn')[0]
  assert.ok(moreBtn)
  assert.match(moreBtn.text,/25 weitere/)

  moreBtn.onclick()
  assert.equal(shown,1)
  const expanded=ctx.usageViewNodes(data,proj)
  assert.equal(findAll(expanded,n=>n.cls==='metric usage-prompt').length,75)
  assert.equal(findAll(expanded,n=>n.cls==='usage-more-btn').length,0)
})

test('refreshView caches usage responses and skips redundant polling when unchanged',async()=>{
  const part=(from,to)=>source.slice(source.indexOf(from),source.indexOf(to,source.indexOf(from)))
  const requests=[]
  const shown=[]
  const proj={
    id:'p1',auth:'chatgpt',status:'off',busy:false,
    chats:[{id:'main',name:'Hauptchat',auth:'chatgpt',lastSeq:10,progress:null,contextUsage:null}]
  }
  const ctx=vm.createContext({
    performance,
    config:{url:'https://a',token:'t'},
    current:'p1',
    usage:true,files:false,secretsTab:false,scriptsTab:false,
    usageScope:'chat',
    fileBrowser:{scope:''},
    chatId:()=>'main',
    project:()=>proj,
    actions:new Map(),
    viewRequests:new Map(),
    historyCache:null,
    lastView:'',
    loadedView:'',
    viewFailed:false,
    limitsLoadedAt:1000,
    updateLoading(){},
    render(){},
    show(data){shown.push(data);ctx.lastView='shown'},
    request:async path=>{requests.push(path);return {scope:'chat',prompts:[],totals:{},seqTag:requests.length}}
  })
  vm.runInNewContext(part('const tabName=','function resetView('),ctx)
  vm.runInNewContext(part('const usageCache=','function refresh('),ctx)

  await ctx.refreshView()
  assert.deepEqual(requests,['/p1/usage?chatId=main'])
  assert.equal(shown.length,1)

  // Second poll with identical lastSeq and limitsLoadedAt must skip the HTTP request.
  await ctx.refreshView()
  assert.deepEqual(requests,['/p1/usage?chatId=main'])

  // Switching away and back (lastView reset) renders cached data immediately without re-fetching.
  ctx.lastView=''
  await ctx.refreshView()
  assert.deepEqual(requests,['/p1/usage?chatId=main'])
  assert.equal(shown.length,2)

  // Advancing lastSeq triggers a fresh fetch.
  proj.chats[0].lastSeq=15
  await ctx.refreshView()
  assert.deepEqual(requests,['/p1/usage?chatId=main','/p1/usage?chatId=main'])
  assert.equal(shown.length,3)
})

test('usageViewNodes renders multi-week history notes and separate Google model pools',()=>{
  const {ctx}=loadUsageHelpers({usageScope:'project'})
  const proj={
    id:'p1',auth:'google',
    chats:[
      {id:'main',name:'Gemini Chat',auth:'google'},
      {id:'c2',name:'Claude Chat',auth:'google'}
    ]
  }
  const data={
    scope:'project',chatId:null,measured:2,vmSeconds:0,vmHours:0,
    totals:{totalTokens:100000,inputTokens:90000,outputTokens:10000},
    cost:{currency:'USD',totalUsd:15.0,inputUsd:10.0,cachedReadUsd:0,cachedWriteUsd:0,outputUsd:5.0,pricedPrompts:2,fallbackPrompts:0,unpricedPrompts:0},
    weeklyBudget:{
      providers:[
        {
          provider:'google',pool:'gemini',poolLabel:'Gemini',label:'Antigravity · Gemini',
          plan:'Google AI Pro',estimatedWeeklyUsd:120,source:'calibrated',
          calibratedWeeks:3,calibratedFromHistory:false,
          usd:6.0,percent:5.0,windowUsd:6.0,windowPercent:5.0
        },
        {
          provider:'google',pool:'partner',poolLabel:'Claude & GPT',label:'Antigravity · Claude & GPT',
          plan:'Google AI Pro',estimatedWeeklyUsd:36,source:'calibrated',
          calibratedWeeks:1,calibratedFromHistory:true,
          usd:9.0,percent:25.0,windowUsd:9.0,windowPercent:25.0
        }
      ],
      apiKeyUsd:0,hasSubscriptionUsage:true
    },
    prompts:[],chats:[]
  }
  const nodes=ctx.usageViewNodes(data,proj)
  const text=nodes.map(collectText).join(' ')
  assert.match(text,/Wochenbudget · Antigravity · Gemini/)
  assert.match(text,/Kalibriert aus 3 Wochenfenstern \(Google AI Pro · ≈ 120 \$\/Woche\)/)
  assert.match(text,/Wochenbudget · Antigravity · Claude & GPT/)
  assert.match(text,/Kalibriert aus früherem Wochenfenster \(Google AI Pro · ≈ 36 \$\/Woche\)/)
})
