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
