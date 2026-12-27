'use strict'
// Local markdown-it 15.2.0 browser bundle. Keep browser image loading disabled.
const markdown=markdownit({html:false,breaks:true,linkify:true}).disable('image')
// Resolve worker paths inside the active chat. Never hand a file URL to the client device.
markdown.core.ruler.push('worker_files',state=>{
  for(const block of state.tokens){
    if(block.type!=='inline')continue
    let file=false
    for(const token of block.children){
      if(token.type==='link_open'){
        const href=token.attrGet('href')||''
        file=!/^https?:/i.test(href)
        if(file){
          const prev=block.children[block.children.indexOf(token)-1]
          if(prev?.type==='text'&&prev.content.endsWith('!'))prev.content=prev.content.slice(0,-1)
          token.type='worker_file_open'
          token.tag='span'
          token.attrs=[['class','worker-file'],['data-path',href],['title',markdown.normalizeLinkText(href)]]
        }
      }else if(token.type==='link_close'&&file){
        token.type='worker_file_close'
        token.tag='span'
        file=false
      }
    }
  }
})
const imagePath=/\.(?:png|jpe?g|gif|webp|bmp|ico)$/i
const htmlPath=/\.html?$/i
markdown.validateLink=url=>/^(?:file|https?):\/\//i.test(url)||
  ((imagePath.test(url)||htmlPath.test(url))&&(!/^[^/]*:/.test(url)||url.startsWith('sandbox:/')))

function chatImagePath(href,cid){return chatFilePath(href,cid,imagePath)}
function chatFilePath(href,cid,extension){
  let path
  try{path=decodeURIComponent(href)}catch{return null}
  path=path.replace(/^file:\/\/(?=\/)|^sandbox:(?=\/)/i,'')
  const root=cid==='main'?'/home/runner/workspace/':'/home/runner/worktrees/'+cid+'/'
  if(path.startsWith(root))path=path.slice(root.length)
  else if(path.startsWith('/'))return null
  path=path.replace(/^\.\//,'')
  if(!extension.test(path)||/[\\:\x00-\x1f?#]/.test(path)||path.startsWith('worktrees/')||
    path.split('/').some(part=>!part||part==='.'||part==='..'))return null
  return cid==='main'?path:'worktrees/'+cid+'/'+path
}

function showChatImages(article,pid,cid){
  for(const label of article.querySelectorAll('.worker-file[data-path]')){
    const html=chatFilePath(label.dataset.path,cid,htmlPath)
    if(html){
      const link=document.createElement('button')
      link.type='button'
      link.className='html-link'
      link.textContent=label.textContent||html.split('/').pop()
      link.title='HTML öffnen'
      link.onclick=async()=>{
        link.disabled=true
        try{
          const data=await request('/'+pid+'/file?path='+encodeURIComponent(html))
          if(data.truncated||data.kind==='too_large')throw Error('HTML-Datei zu groß')
          if(data.kind!=='text'||typeof data.content!=='string')throw Error('Keine UTF-8-Textdatei')
          await transport({htmlPreview:data.content})
        }catch(e){link.textContent=(label.textContent||html)+' ('+e.message+')'}
        finally{link.disabled=false}
      }
      label.replaceWith(link)
      continue
    }
    const path=chatImagePath(label.dataset.path,cid)
    if(!path)continue
    const name=label.textContent||path.split('/').pop()
    const button=document.createElement('button')
    button.type='button'
    button.className='worktree-image'
    button.title=name
    button.textContent=name
    button.disabled=true
    label.replaceWith(button)
    const observer=new IntersectionObserver(async entries=>{
      if(!entries.some(entry=>entry.isIntersecting))return
      observer.disconnect()
      try{
        const data=await request('/'+pid+'/file?path='+encodeURIComponent(path))
        if(data.kind!=='image'||!/^image\/(png|jpeg|gif|webp|bmp|x-icon)$/.test(data.mime))throw Error()
        const img=document.createElement('img')
        img.alt=name
        img.src='data:'+data.mime+';base64,'+data.content
        await img.decode()
        button.replaceChildren(img)
        button.disabled=false
        button.onclick=()=>openImageLightbox(img.src,name)
      }catch{button.textContent=name+' (Vorschau nicht verfügbar)'}
    })
    observer.observe(button)
  }
  // Combine consecutive image-only paragraphs without moving captions or prose.
  for(const p of article.querySelectorAll('p')){
    if(!p.querySelector('.worktree-image'))continue
    if([...p.childNodes].some(n=>n.nodeType===3?n.textContent.trim():!n.matches('br,.worktree-image')))continue
    const previous=p.previousElementSibling
    const group=previous?.classList.contains('message-images')?previous:p
    group.classList.add('message-images')
    group.append(...p.querySelectorAll('.worktree-image'))
    if(group!==p)p.remove()
    else for(const br of p.querySelectorAll('br'))br.remove()
  }
}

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
