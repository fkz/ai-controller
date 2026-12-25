'use strict'
const MAX_CHAT_IMAGES=10
const draftImages=new Map()
const uploadedImages=new Map()
const remoteImageCache=new Map()
const remoteImageLoads=new Map()
let appImages=[]
let pickerSelected=new Set()
let incomingShared=[]
let shareBusy=false

function currentDraftImages(){
  return (current||(typeof composingNewChat!=='undefined'&&composingNewChat))?(draftImages.get(draftKey())||[]):[]
}

function setDraftImages(key,items){
  const list=(items||[]).slice(0,MAX_CHAT_IMAGES)
  if(list.length){
    draftImages.set(key,list)
    if(typeof draftUpdatedAt!=='undefined')draftUpdatedAt.set(key,Date.now()/1000)
  }else{
    draftImages.delete(key)
    if(typeof draftUpdatedAt!=='undefined'&&(typeof drafts==='undefined'||!(drafts.get(key)||'').trim())){
      draftUpdatedAt.delete(key)
    }
  }
  if(typeof renderTree==='function')renderTree()
}

function appendDraftImages(key,items){
  const existing=draftImages.get(key)||[]
  const seen=new Set(existing.map(i=>i.id))
  const merged=[...existing]
  for(const item of items){
    if(item?.id&&!seen.has(item.id)&&merged.length<MAX_CHAT_IMAGES){
      seen.add(item.id)
      merged.push(item)
    }
  }
  setDraftImages(key,merged)
}

function formatImageSize(bytes){
  if(!Number.isFinite(bytes))return ''
  if(bytes<1024)return bytes+' B'
  if(bytes<1048576)return Math.round(bytes/1024)+' KB'
  return (bytes/1048576).toFixed(1).replace('.',',')+' MB'
}

function renderAttachments(){
  const bar=$('attachments')
  if(!bar)return
  const items=currentDraftImages()
  bar.hidden=!items.length
  bar.replaceChildren(...items.map(item=>{
    const chip=el('div','','attachment-chip')
    if(item.thumb){
      const img=el('img','','attachment-thumb')
      img.src=item.thumb
      img.alt=item.name||'Bild'
      chip.append(img)
    }
    const name=el('span',item.name||'Bild','attachment-name')
    const remove=el('button','×','attachment-remove')
    remove.type='button'
    remove.setAttribute('aria-label',(item.name||'Bild')+' entfernen')
    remove.onclick=()=>{
      setDraftImages(draftKey(),currentDraftImages().filter(i=>i.id!==item.id))
      renderAttachments()
      updateTurnActions()
    }
    chip.append(name,remove)
    return chip
  }))
}

async function uploadDraftImages(pid,items){
  if(!items?.length)return []
  const ids=[]
  for(const item of items){
    const cacheKey=(config?.url||'')+'|'+pid+'|'+item.id
    let remoteId=uploadedImages.get(cacheKey)
    if(!remoteId){
      const res=await request('/'+pid+'/images',null,'',config,{uploadImage:item.id})
      remoteId=res.id
      uploadedImages.set(cacheKey,remoteId)
    }
    ids.push(remoteId)
  }
  return ids
}

function openImageLightbox(src,name){
  if(!src)return
  $('imagePreviewImg').src=src
  $('imagePreviewImg').alt=name||'Bild'
  $('imagePreviewName').textContent=name||'Bild'
  $('imagePreview').showModal()
}

function attachChatImage(button,meta){
  const pid=current
  const img=document.createElement('img')
  img.alt=meta.name||'Bild'
  img.loading='lazy'
  if(meta.thumb&&!meta.remote){
    img.src=meta.thumb
    button.replaceChildren(img)
    button.onclick=()=>openImageLightbox(meta.thumb,meta.name)
    return
  }
  if(!pid||!meta.id||!config)return
  const key=(config.url||'')+'|'+pid+'|'+meta.id
  const cached=remoteImageCache.get(key)
  if(cached){
    img.src=cached
    button.replaceChildren(img)
    button.onclick=()=>openImageLightbox(cached,meta.name)
    return
  }
  let loader=remoteImageLoads.get(key)
  if(!loader){
    const origin=config
    loader=request('/'+pid+'/images/'+encodeURIComponent(meta.id),null,'',origin,{binaryDataUrl:true})
      .then(res=>{
        if(res?.dataUrl)remoteImageCache.set(key,res.dataUrl)
        return res?.dataUrl||null
      })
      .catch(()=>null)
      .finally(()=>remoteImageLoads.delete(key))
    remoteImageLoads.set(key,loader)
  }
  loader.then(url=>{
    if(!url)return
    img.src=url
    button.replaceChildren(img)
    button.onclick=()=>openImageLightbox(url,meta.name)
  })
}

function renderImageGrid(){
  const grid=$('imageGrid')
  const apply=$('applyImagePicker')
  if(!appImages.length){
    grid.replaceChildren(el('p','Noch keine Bilder im App-Bereich. Teile Bilder aus anderen Apps mit AI Controller oder tippe auf „Bild hinzufügen“.','image-empty'))
  }else{
    grid.replaceChildren(...appImages.map(item=>{
      const selected=pickerSelected.has(item.id)
      const card=el('div','','image-card'+(selected?' selected':''))
      const selectBtn=el('button','','image-card-select')
      selectBtn.type='button'
      selectBtn.setAttribute('aria-pressed',String(selected))
      if(item.thumb){
        const img=document.createElement('img')
        img.src=item.thumb
        img.alt=item.name||'Bild'
        selectBtn.append(img)
      }
      const badge=el('span',selected?'✓':'','image-check')
      const info=el('span',item.name||'Bild','image-meta')
      const size=formatImageSize(item.size)
      if(size)info.append(el('small',size))
      selectBtn.append(badge,info)
      selectBtn.onclick=()=>{
        $('imagePickerError').textContent=''
        if(pickerSelected.has(item.id))pickerSelected.delete(item.id)
        else if(pickerSelected.size>=MAX_CHAT_IMAGES){
          $('imagePickerError').textContent='Maximal '+MAX_CHAT_IMAGES+' Bilder pro Nachricht möglich.'
          return
        }else pickerSelected.add(item.id)
        renderImageGrid()
      }
      const del=el('button','×','image-delete')
      del.type='button'
      del.title='Aus App-Bereich löschen'
      del.setAttribute('aria-label',(item.name||'Bild')+' aus App-Bereich löschen')
      del.onclick=async e=>{
        e.stopPropagation()
        del.disabled=true
        try{
          await transport({images:'delete',id:item.id})
          appImages=appImages.filter(i=>i.id!==item.id)
          pickerSelected.delete(item.id)
          for(const [k,list] of [...draftImages.entries()]){
            setDraftImages(k,list.filter(i=>i.id!==item.id))
          }
          renderAttachments()
          updateTurnActions()
          renderImageGrid()
        }catch(err){
          $('imagePickerError').textContent=err.message
          del.disabled=false
        }
      }
      card.append(selectBtn,del)
      return card
    }))
  }
  apply.textContent=pickerSelected.size?'Übernehmen ('+pickerSelected.size+')':'Übernehmen'
}

async function openImagePicker(){
  if(!(window.Android||window.desktop))return
  $('imagePickerError').textContent=''
  pickerSelected=new Set(currentDraftImages().map(i=>i.id))
  $('imageGrid').replaceChildren(el('p','Bilder werden geladen …','image-empty'))
  $('imagePicker').showModal()
  try{
    appImages=await transport({images:'list'})||[]
    const valid=new Set(appImages.map(i=>i.id))
    for(const id of [...pickerSelected])if(!valid.has(id))pickerSelected.delete(id)
    renderImageGrid()
  }catch(err){
    $('imagePickerError').textContent=err.message
    appImages=[]
    renderImageGrid()
  }
}

function renderShareTarget(){
  if(!$('shareTarget').open)return
  const count=incomingShared.length
  $('shareTargetHint').textContent=count===1
    ?'1 Bild wurde im App-Bereich gespeichert. Wähle einen Chat zum Anhängen aus.'
    :count+' Bilder wurden im App-Bereich gespeichert. Wähle einen Chat zum Anhängen aus.'
  $('sharePreview').replaceChildren(...incomingShared.map(item=>{
    const wrap=el('div','','share-thumb')
    if(item.thumb){
      const img=document.createElement('img')
      img.src=item.thumb
      img.alt=item.name||'Bild'
      wrap.append(img)
    }else wrap.append(el('span',item.name||'Bild'))
    return wrap
  }))
  const query=$('shareSearch').value.trim().toLowerCase()
  const ordered=visibleProjects(projects,query,false)
    .sort((a,b)=>latestReply(b)-latestReply(a))
  const list=$('shareList')
  if(!projects.length){
    list.replaceChildren(el('p','Noch kein Projekt vorhanden. Die Bilder bleiben im App-Bereich gespeichert und können später über ＋ im Chat ausgewählt werden.','image-empty'))
    return
  }
  if(query&&!ordered.length){
    list.replaceChildren(el('p','Keine Chats gefunden.','image-empty'))
    return
  }
  list.replaceChildren(...ordered.map(p=>{
    const group=el('div','','share-group')
    const head=el('div','','share-group-head')
    head.append(el('strong',p.name))
    const add=el('button','＋ Neuer Chat','share-new')
    add.type='button'
    add.disabled=shareBusy||!!(p.exclusive||actions.has(p.id))
    add.onclick=async()=>{
      if(shareBusy)return
      shareBusy=true
      $('shareError').textContent=''
      renderShareTarget()
      try{
        const auth=typeof defaultAuthFor==='function'?defaultAuthFor(p):p.auth
        const chat=await request('/'+p.id+'/chats',{auth})
        const target=projects.find(item=>item.id===p.id)
        if(target&&!target.chats.some(c=>c.id===chat.id))target.chats.push(chat)
        attachSharedToChat(p.id,chat.id)
      }catch(err){
        $('shareError').textContent=err.message
      }finally{
        shareBusy=false
        renderShareTarget()
      }
    }
    head.append(add)
    group.append(head)
    const chats=(p.chats||[]).map(c=>chatRow(p,c)).sort(compareChats)
    for(const {c,label} of chats){
      const btn=el('button','','share-chat')
      btn.type='button'
      btn.disabled=shareBusy
      btn.append(el('span',c.name))
      const meta=el('small',(c.agent==='antigravity'?'Antigravity':'Codex')+(label?' · '+label:''))
      btn.append(meta)
      btn.onclick=()=>attachSharedToChat(p.id,c.id)
      group.append(btn)
    }
    return group
  }))
}

function attachSharedToChat(pid,cid){
  const shared=[...incomingShared]
  incomingShared=[]
  $('shareTarget').close()
  select(pid,cid)
  appendDraftImages(pid+'/'+cid,shared)
  renderAttachments()
  updateTurnActions()
  $('prompt').focus()
}

function showShareTargetIfReady(){
  if(!config||!incomingShared.length)return
  $('shareError').textContent=''
  if(!$('shareTarget').open){
    $('shareSearch').value=''
    $('shareTarget').showModal()
  }
  renderShareTarget()
}

async function checkSharedImages(){
  if(!(window.Android||window.desktop))return
  try{
    const items=await transport({images:'pendingShared'})
    if(Array.isArray(items)&&items.length){
      const seen=new Set(incomingShared.map(i=>i.id))
      for(const item of items){
        if(item?.id&&!seen.has(item.id)){
          seen.add(item.id)
          incomingShared.push(item)
        }
      }
    }
    showShareTargetIfReady()
  }catch{}
}

window.onSharedImages=()=>{checkSharedImages()}
window.checkSharedImages=checkSharedImages
window.renderShareTarget=renderShareTarget

async function importBrowserFiles(fileList){
  if(!(window.Android||window.desktop)||!current)return
  const files=Array.from(fileList||[]).filter(f=>f.type?.startsWith('image/'))
  if(!files.length)return
  const added=[]
  for(const file of files){
    try{
      if(file.size>25*1024*1024)throw Error('Bild ist zu groß (max. 10 MB)')
      const buf=new Uint8Array(await file.arrayBuffer())
      let binary=''
      for(let i=0;i<buf.length;i+=8192)binary+=String.fromCharCode(...buf.subarray(i,i+8192))
      const item=await transport({images:'import',name:file.name||'bild.png',data:btoa(binary)})
      if(item?.id)added.push(item)
    }catch(err){
      if(typeof recordError==='function')recordError({operation:'Bild importieren',error:err,detail:file.name?'Datei: '+file.name:''})
    }
  }
  if(added.length){
    appendDraftImages(draftKey(),added)
    renderAttachments()
    updateTurnActions()
  }
}

if(window.Android||window.desktop){
  $('attach').hidden=false
  $('attach').onclick=openImagePicker
  $('closeImagePicker').onclick=()=>$('imagePicker').close()
  $('applyImagePicker').onclick=()=>{
    const byId=new Map(appImages.map(i=>[i.id,i]))
    const chosen=[...pickerSelected].map(id=>byId.get(id)).filter(Boolean)
    setDraftImages(draftKey(),chosen)
    $('imagePicker').close()
    renderAttachments()
    updateTurnActions()
  }
  $('pickDeviceImages').onclick=async()=>{
    const btn=$('pickDeviceImages')
    btn.disabled=true
    $('imagePickerError').textContent=''
    try{
      const added=await transport({images:'pick'})||[]
      if(added.length){
        appImages=await transport({images:'list'})||[]
        for(const item of added){
          if(pickerSelected.size<MAX_CHAT_IMAGES)pickerSelected.add(item.id)
        }
        renderImageGrid()
      }
    }catch(err){
      $('imagePickerError').textContent=err.message
    }finally{
      btn.disabled=false
    }
  }
  $('shareSearch').oninput=renderShareTarget
  $('keepSharedInApp').onclick=()=>{
    incomingShared=[]
    $('shareTarget').close()
  }
  $('shareTarget').oncancel=()=>{incomingShared=[]}
  $('closeImagePreview').onclick=()=>$('imagePreview').close()
  $('imagePreview').onclick=e=>{if(e.target===$('imagePreview'))$('imagePreview').close()}
  $('prompt').addEventListener('paste',e=>{
    const items=Array.from(e.clipboardData?.items||[])
      .filter(i=>i.kind==='file'&&i.type.startsWith('image/'))
      .map(i=>i.getAsFile())
      .filter(Boolean)
    if(items.length){
      e.preventDefault()
      importBrowserFiles(items)
    }
  })
  $('composer').addEventListener('dragover',e=>{
    if(e.dataTransfer?.types?.includes('Files'))e.preventDefault()
  })
  $('composer').addEventListener('drop',e=>{
    const files=Array.from(e.dataTransfer?.files||[]).filter(f=>f.type.startsWith('image/'))
    if(files.length){
      e.preventDefault()
      importBrowserFiles(files)
    }
  })
  checkSharedImages()
}
