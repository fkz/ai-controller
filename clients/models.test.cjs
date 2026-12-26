const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')
const source=fs.readFileSync(__dirname+'/ui/app.js','utf8')

function loadModelHelpers(extra={}){
  const nodes={}
  const makeSelect=()=>({
    dataset:{},options:[],value:'',disabled:false,
    replaceChildren(...items){
      this.options=items
      if(!items.some(o=>o.value===this.value))this.value=items[0]?.value??''
    }
  })
  const $=id=>nodes[id]??=makeSelect()
  const part=source.slice(source.indexOf('const choices='),source.indexOf('let account='))
  let renders=0
  const ctx=vm.createContext({
    $,
    Option:function(text,value){return {text,value}},
    setInterval(){},
    config:{url:'https://a',token:'t'},
    projects:[],
    actions:new Map(),
    draftKey:()=>'p1/c1',
    project:()=>({id:'p1',auth:'google',agent:'antigravity'}),
    selectedChat:()=>({id:'c1',auth:'google',agent:'antigravity',models:[],efforts:{}}),
    render(){renders++},
    request:async()=>({}),
    ...extra
  })
  vm.runInNewContext(part,ctx)
  return {ctx,$,getRenders:()=>renders}
}

test('new Antigravity chat loads Antigravity model catalog and unlocks model and thought level selectors',async()=>{
  let resolveAgy
  const calls=[]
  const {ctx,$}=loadModelHelpers({
    request:path=>{
      calls.push(path)
      if(path==='/model-options')return Promise.resolve({'gpt-5.4':['low','high']})
      return new Promise(resolve=>{resolveAgy=resolve})
    }
  })
  const newChat={id:'c1',auth:'google',agent:'antigravity',models:[],efforts:{}}

  // Load Codex catalog first and verify it does not leak into Antigravity chats.
  await ctx.loadModels()
  const pending=ctx.loadAntigravityModels('google')
  ctx.renderModels(newChat,false)
  assert.equal($('model').disabled,true)
  assert.equal($('model').options[0].text,'Modelle werden geladen …')
  assert.equal($('effort').disabled,true)
  assert.equal($('effort').options[0].text,'Denken: Standard')

  resolveAgy({
    'gemini-4-neon':['low','high','xhigh'],
    'gemini-4-hydrogen':['low','medium']
  })
  await pending
  assert.deepEqual(calls,['/model-options','/model-options?auth=google'])

  // Model dropdown is now enabled with Antigravity models; effort still waits for model choice.
  ctx.renderModels(newChat,false)
  assert.equal($('model').disabled,false)
  assert.deepEqual($('model').options.map(o=>o.value),['','gemini-4-neon','gemini-4-hydrogen'])
  assert.equal($('model').options[0].text,'Standard')
  assert.equal($('effort').disabled,true)
  assert.equal($('effort').options[0].text,'Denken: Standard')

  // Selecting a model unlocks the thought-level selector immediately.
  $('model').value='gemini-4-neon'
  $('model').onchange()
  assert.equal($('effort').disabled,false)
  assert.deepEqual($('effort').options.map(o=>o.value),['','low','high','xhigh'])
  assert.equal($('effort').options[1].text,'Denken: Niedrig')
  assert.equal($('effort').options[3].text,'Denken: Sehr hoch')

  // Subsequent sync does not re-fetch once catalog is populated.
  ctx.syncAntigravityModels([{id:'p1',auth:'google',chats:[newChat]}])
  assert.deepEqual(calls,['/model-options','/model-options?auth=google'])
})

test('existing Antigravity chat falls back to catalog efforts when switching to another model',async()=>{
  const chat={
    id:'c1',auth:'google',agent:'antigravity',
    models:['gemini-4-hydrogen','gemini-4-neon'],
    model:'gemini-4-hydrogen',
    efforts:{'gemini-4-hydrogen':['low','medium']}
  }
  const {ctx,$}=loadModelHelpers({
    selectedChat:()=>chat,
    request:async()=>({
      'gemini-4-hydrogen':['low','medium'],
      'gemini-4-neon':['low','high']
    })
  })
  await ctx.loadAntigravityModels('google')
  ctx.renderModels(chat,false)
  assert.equal($('model').value,'gemini-4-hydrogen')
  assert.deepEqual($('effort').options.map(o=>o.value),['','low','medium'])

  $('model').value='gemini-4-neon'
  $('model').onchange()
  assert.equal($('model').value,'gemini-4-neon')
  assert.equal($('effort').disabled,false)
  assert.deepEqual($('effort').options.map(o=>o.value),['','low','high'])
})

test('Codex chats keep using Codex catalog and ignore Antigravity catalog',async()=>{
  const {ctx,$}=loadModelHelpers({
    request:async path=>path==='/model-options'
      ? {'gpt-5.4':['medium','high']}
      : {'gemini-4-neon':['low','high']}
  })
  await ctx.loadModels()
  await ctx.loadAntigravityModels('google')
  const codexChat={id:'c2',auth:'chatgpt',agent:'codex',models:[],efforts:{}}
  ctx.renderModels(codexChat,false)
  assert.deepEqual($('model').options.map(o=>o.value),['','gpt-5.4'])
  assert.equal($('model').disabled,false)
})

test('Mistral Vibe chat loads Vibe model catalog and renders thinking levels including off',async()=>{
  const calls=[]
  const vibeChat={id:'c3',auth:'mistral',agent:'vibe',models:[],efforts:{}}
  const {ctx,$}=loadModelHelpers({
    project:()=>({id:'p1',auth:'mistral',agent:'vibe'}),
    selectedChat:()=>vibeChat,
    request:async path=>{
      calls.push(path)
      return {'devstral-2':['off','low','high'],'devstral-small':['off','low']}
    }
  })
  await ctx.loadAntigravityModels('mistral')
  assert.deepEqual(calls,['/model-options?auth=mistral'])
  ctx.renderModels(vibeChat,false)
  assert.deepEqual($('model').options.map(o=>o.value),['','devstral-2','devstral-small'])
  $('model').value='devstral-2'
  $('model').onchange()
  assert.deepEqual($('effort').options.map(o=>o.value),['','off','low','high'])
  assert.equal($('effort').options[1].text,'Denken: Aus')
})
