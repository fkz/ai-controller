const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const source=require('fs').readFileSync(__dirname+'/ui/app.js','utf8')

test('a tap on the prompt keeps its target until focus, including repeat taps',()=>{
  const nodes={}, $=id=>nodes[id]??=new EventTarget()
  const classes=new Set()
  const document=Object.assign(new EventTarget(),{body:{classList:{
    add:name=>classes.add(name),remove:name=>classes.delete(name)
  }}})
  const feed=Object.assign($('feed'),{dataset:{readingView:'chat'},clientHeight:400,scrollHeight:900})
  const prompt=$('prompt')
  $('moreChat').setAttribute=()=>{}
  vm.runInNewContext(source.slice(source.indexOf('function setupMobileChat'),source.lastIndexOf('if(window.Android || window.desktop){')),{
    $,document,matchMedia:()=>Object.assign(new EventTarget(),{matches:true}),
    MutationObserver:class{observe(){}}
  })
  for(const focused of [false,true]){
    for(const [type,clientY] of [['touchstart',200],['touchmove',120]]){
      feed.dispatchEvent(Object.assign(new Event(type),{touches:[{clientY}]}))
    }
    assert(classes.has('reading-chat'))
    prompt.dispatchEvent(new Event('pointerdown'))
    assert(classes.has('reading-chat'),'controls must not move the prompt under the finger')
    prompt.dispatchEvent(new Event('pointerup'))
    if(!focused)prompt.dispatchEvent(new Event('focus'))
    prompt.dispatchEvent(new Event('click'))
    assert(!classes.has('reading-chat'))
  }
})

test('Android back and desktop shortcuts return to the list one level at a time',()=>{
  const window={}, nodes={}, actions=[]
  const $=id=>nodes[id]??={click(){this.onclick()},getAttribute(k){return this[k]},
    setAttribute(k,v){this[k]=v},focus(){document.activeElement=this}}
  const document=Object.assign(new EventTarget(),{querySelector:()=>null})
  const ctx=vm.createContext({window,document,$,current:'project',composingNewChat:false,
    project:()=>ctx.current,tabName:()=>ctx.tab,
    select(id){actions.push(id??'list');ctx.current=id;ctx.composingNewChat=false},
    openChatOverview(){actions.push('sections');$('sections').open=true},
    backInOverview(){actions.push('chat');$('sections').open=false;ctx.tab='history'}
  })
  vm.runInContext(source.slice(source.indexOf("$('backToList').onclick"),source.indexOf('const selectedChats=')),ctx)
  vm.runInContext(source.slice(source.indexOf('window.chatOverviewBack='),source.indexOf("$('title').onclick")),ctx)
  ctx.tab='files'
  assert.equal(window.chatOverviewBack(),true)
  assert.equal(window.chatOverviewBack(),true)
  assert.equal(window.chatOverviewBack(),true)
  assert.equal(window.chatOverviewBack(),false)
  assert.deepEqual(actions,['sections','chat','list'])

  function key(key,altKey=false){
    const event=Object.assign(new Event('keydown',{cancelable:true}),{key,altKey})
    document.dispatchEvent(event)
    return event.defaultPrevented
  }
  ctx.current='project'
  $('moreChat').setAttribute('aria-expanded','true')
  assert.equal(key('Escape'),true)
  assert.equal(document.activeElement,$('moreChat'))
  assert.equal(ctx.current,'project')
  assert.equal(key('ArrowLeft',true),true)
  assert.equal(ctx.current,undefined)
  ctx.composingNewChat=true
  assert.equal(key('Escape'),true)
  assert.equal(ctx.composingNewChat,false)
  assert.equal(key('Escape'),false)
})
