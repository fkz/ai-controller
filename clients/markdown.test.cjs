const assert=require('node:assert/strict')
const fs=require('node:fs')
const vm=require('node:vm')
const context=vm.createContext({})
for(const file of ['markdown-it.min.js','markdown.js']){
  vm.runInContext(fs.readFileSync(__dirname+'/ui/'+file,'utf8'),context)
}
function render(textContent){
  const article={textContent}
  context.renderMessage(article)
  return article.innerHTML
}
assert.match(render('# Titel\n\n- **Text**'),/<h1>Titel<\/h1>.*<li><strong>Text<\/strong>/s)
assert.match(render('~~~js\n<x>\n~~~'),/<pre><code class="language-js">&lt;x&gt;/)
assert.match(render('a|b\n---|---\n1|2'),/<table>/)
assert.match(render('[Link](https://example.org)'),/href="https:\/\/example.org"/)
assert.doesNotMatch(render('<script>x</script> ![x](https://example.org/img) [x](javascript:alert(1)) [y](file:///tmp)'),/<script|<img|href="(?:javascript|file):/)

const fileLink='[app.js](file:///home/runner/worktrees/98a26386f089412ea64710ee9a67ddba/ai-controller/clients/ui/app.js)'
const mixed=render(fileLink+' und [Doku](https://example.org)')
assert.match(mixed,/<span class="worker-file" data-path="[^"]+" title="[^"]+">app\.js<\/span> und <a href="https:\/\/example.org"/)
assert.doesNotMatch(mixed,/href="file:|\[app\.js\]/)
assert.match(render('`'+fileLink+'`'),/<code>\[app\.js\]/)
assert.doesNotMatch(render('[**Test**](FILE:///tmp/a%22%20onclick=%22x)'),/href=| onclick="/)
for(const href of ['plot.png','./plot.png','/home/runner/worktrees/abc/plot.png','sandbox:/home/runner/worktrees/abc/plot.png','file:///home/runner/worktrees/abc/plot.png']){
  assert.equal(context.chatImagePath(href,'abc'),'worktrees/abc/plot.png')
  for(const prefix of ['','!']){
    const html=render(prefix+'[Plot]('+href+')')
    assert.match(html,/^<p><span class="worker-file".*>Plot<\/span>/)
  }
}
assert.equal(context.chatImagePath('/home/runner/workspace/a%20b.png','main'),'a b.png')
for(const href of ['../x.png','%2e%2e/x.png','/home/runner/worktrees/xyz/x.png','https://example.org/a.png','worktrees/xyz/x.png','file:///tmp/x.png']){
  assert.equal(context.chatImagePath(href,'abc'),null)
}
for(const href of ['demo.html','./demo.html','sandbox:/home/runner/worktrees/abc/demo.html']){
  assert.match(render('[Demo]('+href+')'),/class="worker-file"/)
  assert.equal(vm.runInContext('chatFilePath('+JSON.stringify(href)+',"abc",htmlPath)',context),'worktrees/abc/demo.html')
}
assert.match(render('[Demo](mein%20Test.HTM)'),/data-path="mein%20Test.HTM"/)
assert.doesNotMatch(render('[Demo](javascript:demo.html)'),/worker-file|href=/)
require('node:test')('HTML preview loads the complete document only on click',async()=>{
  let button,requested,opened
  const label={dataset:{path:'demo%201.html'},textContent:'Demo',replaceWith(el){button=el}}
  const data={kind:'text',content:'<button onclick="this.remove()">Test</button>'}
  context.document={createElement:()=>({})}
  context.request=async url=>{requested=url;return data}
  context.transport=async input=>{opened=input.htmlPreview}
  context.showChatImages({querySelectorAll:s=>s==='p'?[]:[label]},'pid','abc')
  assert.equal(requested,undefined)
  await button.onclick()
  assert.equal(requested,'/pid/file?path=worktrees%2Fabc%2Fdemo%201.html')
  assert.equal(opened,data.content)
  data.truncated=true
  opened=null
  await button.onclick()
  assert.equal(opened,null)
  assert.match(button.textContent,/zu groß/)
})

require('node:test')('worktree image previews are cached across re-renders and streaming skips markdownCache',async()=>{
  context.clearWorktreeImageCache()
  let fetches=0
  const observers=[]
  context.IntersectionObserver=class{
    constructor(cb){this.cb=cb;observers.push(this)}
    observe(){}
    disconnect(){}
  }
  context.document={createElement:tag=>({
    tag,children:[],
    replaceChildren(...items){this.children=items},
    decode:async()=>{}
  })}
  context.request=async()=>{fetches++;return {kind:'image',mime:'image/png',content:'AAAA'}}
  let btn1,btn2
  const mkLabel=cb=>({dataset:{path:'plot.png'},textContent:'Plot',replaceWith:cb})
  context.showChatImages({querySelectorAll:s=>s==='p'?[]:[mkLabel(el=>{btn1=el})]},'pid','abc')
  await observers[0].cb([{isIntersecting:true}])
  assert.equal(fetches,1)
  assert.equal(btn1.disabled,false)

  // Second render hits cache synchronously with zero HTTP requests
  context.showChatImages({querySelectorAll:s=>s==='p'?[]:[mkLabel(el=>{btn2=el})]},'pid','abc')
  assert.equal(fetches,1)
  assert.equal(btn2.disabled,false)
  assert.equal(btn2.children[0].src,'data:image/png;base64,AAAA')

  // Streaming renders with {cache:false} do not insert intermediate prefixes into markdownCache
  const sizeBefore=vm.runInContext('markdownCache.size',context)
  const art={textContent:'unique-streaming-prefix-xyz-123'}
  context.renderMessage(art,{cache:false})
  assert.match(art.innerHTML,/unique-streaming-prefix-xyz-123/)
  assert.equal(vm.runInContext('markdownCache.size',context),sizeBefore)
})
