const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')
const source=fs.readFileSync(__dirname+'/ui/script_history.js','utf8')
const app=fs.readFileSync(__dirname+'/ui/app.js','utf8')
const formatting=app.slice(app.indexOf('function formatRunTimestamp'),app.indexOf('function openTriggeredChat'))

function history(){
  const nodes={},calls=[]
  const runs=[
    {id:5,source:'widget',widget:'Deployment',script:'publish',project:'app',status:'completed'},
    {id:4,source:'agent',script:'publish',project:'other',chat:'abc',chatName:'Release',status:'failed'},
    {id:3,source:'cron',job:'daily',script:'status',project:null,status:'completed'},
    {id:2,source:'manual',script:'other',project:'app',status:'completed'}
  ]
  function el(tag,textContent,className=''){
    return {tag,textContent,className,children:[],value:'',isConnected:true,
      setAttribute(k,v){this[k]=v},append(...nodes){this.children.push(...nodes)},
      replaceChildren(...nodes){this.children=nodes},close(){this.open=false}}
  }
  const $=id=>nodes[id]??=el('div','')
  const ctx=vm.createContext({el,$,config:{},URLSearchParams,openSettings(){},renderTriggerChips(){},
    Option:function(label,value){return {label,value}},
    request:async path=>{
      calls.push(path)
      if(path.includes('id='))return [{id:5,stdout:'<script>test</script>',stderr:'warning',truncated:true}]
      return runs
    }})
  vm.runInContext(formatting+source+';globalThis.ui=scriptHistoryUI',ctx)
  return {$,ctx,calls}
}

test('widget history includes all origins for its own inputs and loads only the expanded output',async()=>{
  const {ctx,calls}=history()
  const panel=ctx.ui.widget(['publish','status'],'Deployment')
  assert.deepEqual(calls,[])
  panel.open=true
  await panel.ontoggle()
  assert.equal(calls.length,1)
  assert.match(calls[0],/summary=1.*script=publish&script=status/)
  const [filters,,rows]=panel.children[1].children
  assert.equal(rows.children.length,3)
  const [first,second]=rows.children
  assert.match(first.children[0].children[1].textContent,/Widget · Deployment · app/)
  assert.match(second.children[0].children[1].textContent,/Agent · other · Release/)
  first.open=true
  await first.ontoggle()
  assert.equal(calls[1],'/script-runs?id=5')
  const [meta,log]=first.children[1].children
  assert.match(meta.textContent,/gekürzt/)
  assert.equal(log.tag,'pre')
  assert.equal(log.textContent,'<script>test</script>\n[stderr]\nwarning')
  second.open=true
  await second.ontoggle()
  assert.match(second.children[1].textContent,/nicht mehr im Verlauf/)
  const select=filters.children[0].children[0]
  select.value='status'
  select.onchange()
  assert.equal(rows.children.length,1)
  assert.match(rows.children[0].children[0].children[1].textContent,/Cron · daily · Ohne Projekt/)
})

test('global history combines project, source and script filters, resets and keeps scope on reload',async()=>{
  const {$,ctx}=history()
  await ctx.ui.open({scripts:['publish','status'],title:'Deployment'})
  const [filters,,rows]=$('scriptHistoryList').children
  const [script,project,source]=filters.children.map(c=>c.children[0])
  assert.equal(rows.children.length,3)
  project.value='@none'
  project.onchange()
  assert.equal(rows.children.length,1)
  source.value='agent'
  source.onchange()
  assert.equal(rows.children.length,0)
  project.value='other'
  project.onchange()
  assert.equal(rows.children.length,1)
  await $('refreshHistory').onclick()
  assert.equal(rows.children.length,1)
  script.value='status'
  script.onchange()
  assert.equal(rows.children.length,0)
  filters.children.at(-1).onclick()
  assert.equal(rows.children.length,4)
  await ctx.ui.open({project:'app'})
  assert.equal($('scriptHistoryList').children[2].children.length,2)
})
