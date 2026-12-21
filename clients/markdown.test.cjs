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
