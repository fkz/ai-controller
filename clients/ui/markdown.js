'use strict'
// Local markdown-it 15.2.0 browser bundle. Never load images from chat content.
const markdown=markdownit({html:false,breaks:true,linkify:true}).disable('image')
// Worker paths are labels only. Never hand a file URL to the client device.
markdown.core.ruler.push('worker_files',state=>{
  for(const block of state.tokens){
    if(block.type!=='inline')continue
    let file=false
    for(const token of block.children){
      if(token.type==='link_open'){
        const href=token.attrGet('href')||''
        file=/^file:/i.test(href)
        if(file){
          token.type='worker_file_open'
          token.tag='span'
          token.attrs=[['class','worker-file'],['title',markdown.normalizeLinkText(href)]]
        }
      }else if(token.type==='link_close'&&file){
        token.type='worker_file_close'
        token.tag='span'
        file=false
      }
    }
  }
})
markdown.validateLink=url=>/^(?:file|https?):\/\//i.test(url)

const markdownCache=new Map()
function renderMessage(article){
  const text=article.textContent
  let html=markdownCache.get(text)
  if(html===undefined){
    html=markdown.render(text)
    if(markdownCache.size>=500)markdownCache.delete(markdownCache.keys().next().value)
    markdownCache.set(text,html)
  }
  article.innerHTML=html
}
