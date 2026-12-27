const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')
const source=fs.readFileSync(__dirname+'/ui/app.js','utf8')

test('save, restart, retry offline, change server and forget',async()=>{
  const modeChoices=new Map([['old-chat','default']])
  let stored=null,offline=false,calls=[],reloaded=false
  async function start(){
    const fields={}
    const $=id=>fields[id]??={value:'',removeAttribute(){},close(){},showModal(){this.open=true}}
    const context=vm.createContext({$,window:{desktop:true},document:{addEventListener(){}},
      innerWidth:900,setTimeout(){},location:{reload(){reloaded=true}},
      transport:async input=>{
        if(input.vault==='save')stored=structuredClone(input.data)
        if(input.vault==='forget')stored=null
        return structuredClone(stored)
      },
      request:async(path,body,download,data)=>{
        calls.push(data.url)
        if(offline)throw Error('offline')
        return path?{}:[]
      },
      sessionFailures:new Map(),drafts:new Map(),restored:new Map(),selectedChats:new Map(),expanded:new Set(),projectFilter:'old',readOpen:true,collapsedReadQuery:'old',choices:new Map(),modeChoices,loadModels(){},select(){},config:null})
    const part=(from,to)=>source.slice(source.indexOf(from),source.indexOf(to,source.indexOf(from)))
    await vm.runInContext(part('let saved',"$('newProject').onclick")+
      part('async function restore()', 'function poll()'),context)
    $.context=context
    return $
  }
  let $=await start()
  $('address').value='https://one'
  $('token').value='secret'
  await $('connect').onsubmit({preventDefault(){}})
  assert.equal(stored.token,'secret')
  assert.equal(modeChoices.size,0)
  assert.equal($.context.projectFilter,null)
  assert.equal($.context.readOpen,false)
  calls=[]
  $=await start()
  assert.deepEqual(calls,['https://one'])
  assert.equal($('problem').textContent,'')
  assert.ok(!$('connection').open)
  offline=true
  $=await start()
  assert.equal($('problem').textContent,'offline')
  assert.equal($('token').required,false)
  $('address').value='https://two'
  $('address').oninput()
  assert.equal($('token').required,true)
  await $('connect').onsubmit({preventDefault(){}})
  assert.ok(!calls.includes('https://two'))
  await $('forget').onclick()
  assert.equal(stored,null)
  assert.ok(reloaded)
})
