const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')
const source=fs.readFileSync(__dirname+'/ui/app.js','utf8')

function loadHelpers(extra={}){
  const nodes={}
  const make=(tag,text='',cls='')=>({
    tag,text,cls,style:{},children:[],disabled:false,open:false,
    append(...items){this.children.push(...items)},
    replaceChildren(...items){this.children=[...items]},
    showModal(){this.open=true},
    close(){this.open=false}
  })
  const $=id=>nodes[id]??=make('div')
  const part=source.slice(source.indexOf('let limitsData='),source.indexOf('async function manageLogin'))
  const ctx=vm.createContext({
    $,el:make,config:{url:'https://a',token:'t'},usage:false,current:null,project:()=>null,show(){},
    request:async()=>({fetchedAt:100,chatgpt:{state:'disconnected'},antigravity:{state:'disconnected'}}),
    ...extra
  })
  vm.runInNewContext(part,ctx)
  return {ctx,$}
}

test('formatReset formats minutes, hours and days cleanly',()=>{
  const {ctx}=loadHelpers()
  const now=Date.UTC(2026,11,22,10,0,0)
  assert.equal(ctx.formatReset(null,now),'')
  assert.equal(ctx.formatReset(0,now),'')
  assert.equal(ctx.formatReset(now/1000-10,now),'Reset in Kürze')
  assert.match(ctx.formatReset(now/1000+25*60,now),/^Reset in 25 Min\. \(/)
  assert.match(ctx.formatReset(now/1000+135*60,now),/^Reset in 2 Std\. 15 Min\. \(/)
  assert.match(ctx.formatReset(now/1000+3*86400,now),/in 3 Tagen\)$/)
})

test('providerCard renders percentage bars, warning thresholds and disconnected states',()=>{
  const {ctx}=loadHelpers()
  const now=Date.UTC(2026,11,22,10,0,0)
  const disconnected=ctx.providerCard('ChatGPT (Codex)',{state:'disconnected'},now)
  assert.match(disconnected.children[1].text,/Nicht angemeldet/)

  const card=ctx.providerCard('Antigravity (Google)',{
    state:'connected',
    plan:'Google AI Pro',
    groups:[{
      name:'Gemini',
      windows:[
        {label:'5-Stunden-Fenster',usedPercent:75,resetsAt:now/1000+3600},
        {label:'Wochenfenster',usedPercent:95,resetsAt:now/1000+5*86400}
      ]
    }]
  },now)
  assert.equal(card.children[0].children[1].text,'Google AI Pro')
  const group=card.children[1]
  assert.equal(group.children[0].text,'Gemini')
  const w1=group.children[1], w2=group.children[2]
  assert.equal(w1.children[0].children[1].text,'75 % verbraucht')
  assert.equal(w1.children[0].children[1].cls,'warn')
  assert.equal(w1.children[1].children[0].style.width,'75%')
  assert.equal(w2.children[0].children[1].text,'95 % verbraucht')
  assert.equal(w2.children[0].children[1].cls,'high')
  assert.equal(w2.children[1].children[0].style.width,'95%')
})

test('loadLimits caches for 60s, refreshes on demand and updates open dialog',async()=>{
  const calls=[]
  const {ctx,$}=loadHelpers({
    request:async path=>{
      calls.push(path)
      return {
        fetchedAt:1766400000,
        chatgpt:{state:'connected',groups:[{name:'Codex',windows:[{label:'5-Stunden-Fenster',usedPercent:20}]}]},
        antigravity:{state:'connected',groups:[{name:'Gemini',windows:[{label:'Wochenfenster',usedPercent:40}]}]},
        vibe:{state:'connected',plan:'Pro',groups:[{name:'Mistral Vibe',windows:[{label:'Wochenfenster',usedPercent:15}]}]}
      }
    }
  })
  $('limits').onclick()
  await new Promise(resolve=>setImmediate(resolve))
  assert.equal($('limitsDialog').open,true)
  assert.deepEqual(calls,['/limits'])
  assert.equal($('limitsContent').children.length,1)
  const cards=$('limitsContent').children[0].children.filter(c=>c.cls==='quota-card')
  assert.equal(cards.length,3)
  assert.equal(cards[2].children[0].children[0].text,'Mistral Vibe')
  await ctx.loadLimits(false)
  assert.deepEqual(calls,['/limits'])
  await ctx.loadLimits(true)
  assert.deepEqual(calls,['/limits','/limits?refresh=1'])
})

test('start screen shows the higher usage and shares all cached windows with details',async()=>{
  const calls=[]
  const {ctx,$}=loadHelpers({
    document:{hidden:false},composingNewChat:false,
    request:async path=>{
      calls.push(path)
      return {chatgpt:{state:'connected',groups:[{name:'Codex',windows:[
        {label:'5-Stunden-Fenster',usedPercent:99,disabled:true},
        {label:'5-Stunden-Fenster',usedPercent:0,resetsAt:Date.now()/1000+3600},
        {label:'Wochenfenster',usedPercent:92.1},
        {label:'Monatsfenster',usedPercent:98}
      ]}]}}
    }
  })
  ctx.current='p1'
  await ctx.loadOverviewLimits()
  ctx.current=null
  ctx.document.hidden=true
  await ctx.loadOverviewLimits()
  ctx.document.hidden=false
  ctx.composingNewChat=true
  await ctx.loadOverviewLimits()
  assert.deepEqual(calls,[])
  ctx.composingNewChat=false
  await ctx.loadOverviewLimits()
  await ctx.loadOverviewLimits()
  const windows=$('budgetWindows').children
  assert.equal(windows.length,1)
  const [name,period,shortPeriod,value]=windows[0].children[0].children
  assert.equal(shortPeriod.text,'7 T.')
  assert.equal(name.text,'Codex')
  assert.equal(period.text,'Woche')
  assert.equal(value.text,'92 %')
  assert.equal(windows[0].children[1].children[0].cls,'quota-fill high')
  $('limits').onclick()
  assert.equal($('limitsDialog').open,true)
  const group=$('limitsContent').children[0].children[0].children[1]
  assert.equal(group.children.length,4)
  assert.match(group.children[1].children[2].text,/^Reset /)
  assert.deepEqual(calls,['/limits'])
})

test('budget skips missing percentages and keeps values offline and clears on server change',async()=>{
  const {ctx,$}=loadHelpers({
    request:async()=>({
      chatgpt:{state:'disconnected'},
      antigravity:{state:'connected',groups:[{windows:[{remainingAmount:12}]}]},
      vibe:{state:'connected',groups:[{windows:[{label:'Wochenfenster',usedPercent:75}]}]}
    })
  })
  await ctx.loadLimits()
  assert.equal($('budgetWindows').children[0].children[0].children[0].text,'Mistral Vibe')
  assert.equal($('budgetWindows').children[0].children[1].children[0].style.width,'75%')
  ctx.request=async()=>{throw new Error('offline')}
  await ctx.loadLimits(true)
  assert.equal($('budgetWindows').children[0].children[1].children[0].style.width,'75%')
  ctx.config={url:'https://b'}
  ctx.request=async()=>({chatgpt:{state:'disconnected'}})
  await ctx.loadLimits()
  assert.match($('budgetWindows').children[0].text,/Keine 5-Stunden-/)
})

test('budget compares each quota independently and caps the overview at four groups',()=>{
  const {ctx}=loadHelpers()
  const data={
    chatgpt:{state:'connected',groups:[{name:'Codex',windows:[
      {windowMins:300,usedPercent:60,usedPercentExact:60.4},
      {windowMins:10080,usedPercent:60,usedPercentExact:60.1}
    ]}]},
    antigravity:{state:'connected',groups:[
      {name:'Gemini',windows:[{label:'Wochenfenster',usedPercent:19},{label:'5-Stunden-Fenster',usedPercent:73}]},
      {name:'Claude & GPT',windows:[{label:'Partner · Wochenfenster',usedPercent:0}]}
    ]},
    vibe:{state:'connected',groups:[{name:'Vibe',windows:[{label:'Wochenfenster',usedPercent:38},{label:'Monatsfenster',usedPercent:86}]}]}
  }
  assert.deepEqual(Array.from(ctx.budgetSummary(data),g=>[g.name,g.period,g.pct]),[
    ['Codex','5 h',60],['Gemini','5 h',73],['Claude & GPT','Woche',0],['Vibe','Woche',38]
  ])
  data.chatgpt.groups.push({name:'Spark',windows:[{label:'5-Stunden-Fenster',usedPercent:96}]})
  assert.deepEqual(Array.from(ctx.budgetSummary(data),g=>g.name),['Spark','Gemini','Codex','Vibe'])
  assert.equal(ctx.budgetPeriod({label:'15-Stunden-Fenster'}),null)
})

test('budget restores saved bars with age and reset while refreshing',async()=>{
  const store=new Map()
  const localStorage={getItem:k=>store.get(k),setItem:(k,v)=>store.set(k,v)}
  const now=Date.now()/1000
  const data={fetchedAt:now-720,chatgpt:{state:'connected',groups:[{windows:[
    {windowMins:300,usedPercent:50,resetsAt:now+3600}
  ]}]}}
  await loadHelpers({localStorage,request:async()=>data}).ctx.loadLimits()
  const {ctx,$}=loadHelpers({localStorage,request:async()=>({...data,fetchedAt:now})})
  const pending=ctx.loadLimits()
  assert.equal($('budgetAge').textContent,'12 Min. alt')
  assert.equal($('budgetWindows').children[0].children[2].text,'Reset in 1 Std.')
  await pending
  assert.equal($('budgetAge').textContent,'')
})

test('budget reset shows remaining time across unit boundaries',()=>{
  const {ctx}=loadHelpers()
  for(const [seconds,label] of [[0,'Reset fällig'],[1,'Reset in 1 Min.'],[3599,'Reset in 1 Std.'],[5400,'Reset in 1 Std. 30 Min.'],[86400,'Reset in 1 Tag'],[183600,'Reset in 2 Tagen 3 Std.']]){
    assert.equal(ctx.budgetReset(seconds,0),label)
  }
})
