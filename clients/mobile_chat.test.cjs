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
