'use strict'
const MAX_CHAT_IMAGES=10
const draftImages=new Map()
const uploadedImages=new Map()
const remoteImageCache=new Map()
const remoteImageLoads=new Map()
let appImages=[]
let pickerSelected=new Set()
let incomingShared=[]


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
  if(typeof syncQuickNewChatDiscard==='function')syncQuickNewChatDiscard()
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
    const preview=el('button','','local-preview')
    preview.type='button'
    preview.setAttribute('aria-label',(item.name||'Bild')+' vergrößern und bearbeiten')
    preview.onclick=()=>editLocalImage(item,false)
    if(item.thumb){
      const img=el('img','','attachment-thumb')
      img.src=item.thumb
      img.alt=item.name||'Bild'
      preview.append(img)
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
    preview.append(name)
    chip.append(preview,remove)
    return chip
  }))
}

async function uploadDraftImages(pid,items){
  if(!items?.length)return []
  const ids=new Array(items.length)
  const concurrency=Math.min(4,items.length)
  let next=0
  async function worker(){
    while(next<items.length){
      const idx=next++
      const item=items[idx]
      const cacheKey=(config?.url||'')+'|'+pid+'|'+item.id
      let remoteId=uploadedImages.get(cacheKey)
      if(!remoteId){
        const res=await request('/'+pid+'/images',null,'',config,{uploadImage:item.id})
        remoteId=res.id
        uploadedImages.set(cacheKey,remoteId)
      }
      ids[idx]=remoteId
    }
  }
  await Promise.all(Array.from({length:concurrency},worker))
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
    grid.replaceChildren(el('p','Noch keine Bilder im App-Bereich. Teile Bilder aus anderen Apps mit Controller oder tippe auf „Bild hinzufügen“.','image-empty'))
  }else{
    grid.replaceChildren(...appImages.map(item=>{
      const selected=pickerSelected.has(item.id)
      const card=el('div','','image-card'+(selected?' selected':''))
      const selectBtn=el('button','','image-card-select')
      selectBtn.type='button'
      selectBtn.setAttribute('aria-pressed',String(selected))
      const preview=el('button','','grid-preview')
      preview.type='button'
      preview.setAttribute('aria-label',(item.name||'Bild')+' vergrößern und bearbeiten')
      preview.onclick=()=>editLocalImage(item,true)
      if(item.thumb){
        const img=document.createElement('img')
        img.src=item.thumb
        img.alt=item.name||'Bild'
        preview.append(img)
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
      card.append(selectBtn,del,preview)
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
    ?'1 Bild wurde im App-Bereich gespeichert.'
    :count+' Bilder wurden im App-Bereich gespeichert.'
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
  $('shareNew').disabled=!projects.length||quickNewChat.routing
  const suggestions=visibleProjects(projects,'',false)
    .flatMap(p=>p.chats.map(c=>chatRow(p,c)))
    .filter(row=>row.attention||row.c.savedForLater)
    .sort(compareChats).slice(0,5)
  $('shareList').replaceChildren(...suggestions.map(({p,c,label})=>{
    const btn=el('button','','share-chat')
    btn.type='button'
    btn.append(el('span',c.name),el('small',p.name+' · '+label))
    btn.onclick=()=>attachSharedToChat(p.id,c.id)
    return btn
  }))
}

function attachSharedToChat(pid,cid){
  const shared=[...incomingShared]
  incomingShared=[]
  $('shareTarget').close()
  if(pid)select(pid,cid)
  else openQuickNewChat()
  appendDraftImages(draftKey(),shared)
  renderAttachments()
  updateTurnActions()
  $('prompt').focus()
}

function showShareTargetIfReady(){
  if(!config||!incomingShared.length)return
  if(!$('shareTarget').open){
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

function applyImageSelection(key){
  const byId=new Map(appImages.map(i=>[i.id,i]))
  const chosen=[...pickerSelected].map(id=>byId.get(id)).filter(Boolean)
  setDraftImages(key,chosen)
  $('imagePicker').close()
  renderAttachments()
  updateTurnActions()
}

if(window.Android||window.desktop){
  $('attach').hidden=false
  $('attach').onclick=openImagePicker
  $('closeImagePicker').onclick=()=>$('imagePicker').close()
  $('applyImagePicker').onclick=()=>applyImageSelection(draftKey())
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
  $('shareNew').onclick=()=>attachSharedToChat()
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

async function editLocalImage(item,picker){
  const key=draftKey()
  const gallery=picker?appImages:currentDraftImages()
  let index=gallery.findIndex(i=>i.id===item.id)
  const dialog=$('localEditor'),canvas=$('editCanvas'),stage=$('editStage')
  const ctx=canvas.getContext('2d'),source=new Image()
  const save=$('editSave'),undo=$('editUndo'),hint=$('editHint')
  const prev=$('editPrev'),next=$('editNext')
  prev.hidden=next.hidden=gallery.length<2
  const palette=$('editPalette'),color=$('editColor'),custom=$('editCustom')
  const history=[]
  let mode='View',zoom=1,drag,frame,pan,gesture,busy=false,closed=false,loading=false
  function selectionFull(){
    return picker&&!pickerSelected.has(item.id)&&pickerSelected.size>=MAX_CHAT_IMAGES
  }
  function updateActions(){
    const disabled=busy||loading||!!drag
    prev.disabled=disabled||index<=0
    next.disabled=disabled||index>=gallery.length-1
    save.disabled=disabled||canvas.hidden
    undo.disabled=disabled||!history.length
    for(const name of ['View','Zoom','Crop','Pen'])$('edit'+name).disabled=busy||canvas.hidden
    const selected=picker&&pickerSelected.has(item.id)
    const count=pickerSelected.size+(selected?0:1)
    let label=picker?'Übernehmen':'Fertig'
    if(picker&&count>1)label+=' ('+count+')'
    if(history.length)label='Kopie übernehmen'
    $('editSaveText').textContent=selectionFull()?'Auswahl voll':label
    const position=gallery.length>1?(index+1)+' von '+gallery.length:''
    $('editPosition').textContent=[position,selected?'Ausgewählt':''].filter(Boolean).join(' · ')
  }
  function viewHint(){
    if(zoom>1)return 'Zum Verschieben ziehen · Mit der Lupe einpassen'
    if(gallery.length>1)return 'Wischen zum Blättern · Zwei Finger zum Zoomen'
    return 'Zum Zoomen zwei Finger oder die Lupe nutzen'
  }
  function updateZoom(){
    const button=$('editZoom')
    button.title=zoom===1?'Vergrößern':'Einpassen'
    button.setAttribute('aria-label',button.title)
    button.classList.toggle('zoomed',zoom>1)
    $('editScale').textContent=Number(zoom.toFixed(2)).toLocaleString('de-DE')+'×'
    canvas.style.cursor=mode==='View'?(zoom>1?'grab':'default'):'crosshair'
  }
  function fit(){
    const scale=zoom*Math.min(stage.clientWidth/canvas.width,stage.clientHeight/canvas.height)
    canvas.style.width=canvas.width*scale+'px'
    canvas.style.height=canvas.height*scale+'px'
  }
  const observer=new ResizeObserver(fit)
  dialog.onclose=()=>{
    closed=true
    observer.disconnect()
    stage.ontouchstart=stage.ontouchmove=stage.ontouchend=stage.ontouchcancel=null
    color.onchange=null
    palette.replaceChildren(custom)
    for(const name of ['View','Crop','Pen','Undo','Save','Zoom','Close','Prev','Next'])$('edit'+name).onclick=null
    dialog.onclose=dialog.oncancel=dialog.onkeydown=null
    canvas.width=canvas.height=1
    canvas.onpointerdown=canvas.onpointermove=canvas.onpointerup=canvas.onpointercancel=canvas.onlostpointercapture=null
    source.removeAttribute('src')
  }
  dialog.oncancel=e=>{if(busy)e.preventDefault()}
  $('editClose').onclick=()=>{if(!busy)dialog.close()}
  function showPalette(open){
    palette.hidden=!open
    hint.hidden=open
    $('editPen').setAttribute('aria-expanded',String(open))
  }
  const swatches=Object.entries({Rot:'#ef3030',Orange:'#ff941f',Gelb:'#ffdc36',Grün:'#15b675',Blau:'#257aff',Schwarz:'#121820',Weiß:'#ffffff'})
  const colors=swatches.map(([label,value])=>{
    const button=el('button','')
    button.setAttribute('aria-label',label)
    button.style.setProperty('--swatch',value)
    button.onclick=()=>selectColor(value)
    return button
  })
  palette.replaceChildren(...colors,custom)
  function selectColor(value){
    color.value=value
    $('editPen').style.setProperty('--ink',value)
    colors.forEach((button,i)=>button.setAttribute('aria-pressed',String(swatches[i][1]===value)))
    showPalette(false)
  }
  selectColor(color.value)
  color.onchange=()=>selectColor(color.value)

  function line(a,b,color,width){
    ctx.strokeStyle=color
    ctx.lineWidth=width
    ctx.lineCap='round'
    ctx.beginPath()
    ctx.moveTo(a.x,a.y)
    ctx.lineTo(b.x,b.y)
    ctx.stroke()
  }
  function redraw(){
    frame=history.filter(op=>op.crop).at(-1)?.crop||{x:0,y:0,w:source.naturalWidth,h:source.naturalHeight}
    canvas.width=frame.w
    canvas.height=frame.h
    ctx.translate(-frame.x,-frame.y)
    paint()
    fit()
    updateActions()
  }
  function paint(){
    ctx.clearRect(frame.x,frame.y,frame.w,frame.h)
    ctx.drawImage(source,0,0)
    for(const op of history){
      op.points?.forEach((p,i)=>line(op.points[i-1]||p,p,op.color,op.width))
    }
  }
  function tool(next){
    if(drag||busy||canvas.hidden)return
    mode=next
    for(const name of ['View','Crop','Pen'])$('edit'+name).setAttribute('aria-pressed',String(mode===name))
    showPalette(next==='Pen'&&palette.hidden)
    updateZoom()
    hint.textContent={View:viewHint(),Crop:'Ausschnitt aufziehen und loslassen',Pen:'Zeichnen · Für die Farbe auf den Stift tippen'}[mode]
  }
  async function loadImage(){
    loading=true
    gesture=null
    history.length=0
    mode='View'
    zoom=1
    canvas.hidden=true
    showPalette(false)
    $('editName').textContent=item.name||'Bild'
    hint.textContent='Bild wird geladen …'
    updateZoom()
    updateActions()
    try{
      const {src}=await transport({images:'preview',id:item.id})
      if(closed)return
      source.src=src
      await source.decode()
      if(closed)return
      canvas.hidden=false
      redraw()
      tool('View')
    }catch(err){
      if(closed)return
      canvas.hidden=true
      hint.textContent='Bild konnte nicht geladen werden. '+err.message
    }finally{
      loading=false
      if(!closed)updateActions()
    }
  }
  function navigate(step){
    if(loading||busy||drag||pan||!gallery[index+step])return
    if(history.length&&!confirm('Bild wechseln und ungespeicherte Änderungen verwerfen?'))return
    index+=step
    item=gallery[index]
    return loadImage()
  }
  prev.onclick=()=>navigate(-1)
  next.onclick=()=>navigate(1)
  dialog.onkeydown=e=>{
    if(e.altKey||e.ctrlKey||e.metaKey||e.shiftKey||e.target===color)return
    if(e.key!=='ArrowLeft'&&e.key!=='ArrowRight')return
    e.preventDefault()
    return navigate(e.key==='ArrowLeft'?-1:1)
  }
  for(const name of ['View','Crop','Pen'])$('edit'+name).onclick=()=>tool(name)
  // Keep the image point under the fingers fixed while scaling.
  function anchor(x,y){
    const r=canvas.getBoundingClientRect()
    return {u:(x-r.left)/r.width,v:(y-r.top)/r.height}
  }
  function transform(origin,x,y,scale){
    const wasZoomed=zoom>1
    zoom=Math.max(1,Math.min(8,scale))
    if(mode==='View'&&wasZoomed!==(zoom>1))hint.textContent=viewHint()
    fit()
    const r=canvas.getBoundingClientRect()
    stage.scrollLeft+=r.left+r.width*origin.u-x
    stage.scrollTop+=r.top+r.height*origin.v-y
    updateZoom()
  }
  function measure(touches){
    const [a,b=a]=touches
    return {x:(a.clientX+b.clientX)/2,y:(a.clientY+b.clientY)/2,
      distance:Math.max(1,Math.hypot(a.clientX-b.clientX,a.clientY-b.clientY))}
  }
  stage.ontouchstart=e=>{
    if(busy||canvas.hidden||e.touches.length>2)return
    if(e.touches.length===1&&mode!=='View')return
    if(drag){drag=null;redraw()}
    const {x,y,distance}=measure(e.touches)
    gesture={origin:anchor(x,y),x,y,distance,zoom,count:e.touches.length}
  }
  stage.ontouchmove=e=>{
    if(!gesture||gesture.count!==e.touches.length)return
    if(gesture.count===1&&gesture.zoom===1)return
    const {x,y,distance}=measure(e.touches)
    transform(gesture.origin,x,y,gesture.zoom*distance/gesture.distance)
  }
  stage.ontouchcancel=()=>{gesture=null}
  stage.ontouchend=e=>{
    const start=gesture
    gesture=null
    if(start?.count!==1||start.zoom!==1||mode!=='View'||e.touches.length)return
    const end=e.changedTouches[0]
    const dx=end.clientX-start.x,dy=end.clientY-start.y
    if(Math.abs(dx)>=48&&Math.abs(dx)>Math.abs(dy)*1.5)return navigate(dx<0?1:-1)
  }
  $('editZoom').onclick=()=>{
    if(drag||busy)return
    const r=stage.getBoundingClientRect()
    const x=r.left+r.width/2,y=r.top+r.height/2
    transform(anchor(x,y),x,y,zoom===1?2:1)
    tool('View')
  }
  undo.onclick=()=>{
    if(drag||busy)return
    history.pop()
    redraw()
  }
  function point(e){
    const r=canvas.getBoundingClientRect()
    return {x:frame.x+Math.round(frame.w*Math.max(0,Math.min(1,(e.clientX-r.left)/r.width))),
            y:frame.y+Math.round(frame.h*Math.max(0,Math.min(1,(e.clientY-r.top)/r.height)))}
  }
  canvas.onpointerdown=e=>{
    if(drag||busy||e.button!==0||e.isPrimary===false)return
    if(mode==='View'){
      if(e.pointerType==='mouse'&&zoom>1){
        canvas.setPointerCapture(e.pointerId)
        pan={id:e.pointerId,x:e.clientX+stage.scrollLeft,y:e.clientY+stage.scrollTop}
        canvas.style.cursor='grabbing'
      }
      return
    }
    showPalette(false)
    canvas.setPointerCapture(e.pointerId)
    drag={id:e.pointerId,points:[point(e)],color:$('editColor').value,width:Math.max(1,4*canvas.width/canvas.clientWidth)}
    updateActions()
  }
  canvas.onlostpointercapture=()=>{
    if(pan){pan=null;updateZoom()}
  }
  canvas.onpointermove=e=>{
    if(pan?.id===e.pointerId){
      stage.scrollLeft=pan.x-e.clientX
      stage.scrollTop=pan.y-e.clientY
      return
    }
    if(drag?.id!==e.pointerId)return
    const a=drag.points.at(-1),b=point(e)
    if(mode==='Pen'){
      line(a,b,drag.color,drag.width)
      drag.points.push(b)
    }else{
      const crop=drag.crop={x:Math.min(a.x,b.x),y:Math.min(a.y,b.y),w:Math.abs(a.x-b.x),h:Math.abs(a.y-b.y)}
      paint()
      ctx.fillStyle='#0008'
      ctx.beginPath()
      ctx.rect(frame.x,frame.y,frame.w,frame.h)
      ctx.rect(crop.x,crop.y,crop.w,crop.h)
      ctx.fill('evenodd')
      const {x,y,w,h}=crop
      const unit=canvas.width/canvas.clientWidth
      ctx.strokeStyle='#fff'
      ctx.lineWidth=1.5*unit
      ctx.strokeRect(x,y,w,h)
      if(Math.min(w,h)>50*unit){
        for(const t of [1/3,2/3]){
          line({x:x+w*t,y},{x:x+w*t,y:y+h},'#ffffff99',unit)
          line({x,y:y+h*t},{x:x+w,y:y+h*t},'#ffffff99',unit)
        }
      }
    }
  }
  canvas.onpointerup=e=>{
    if(drag?.id!==e.pointerId)return
    canvas.onpointermove(e)
    if(mode==='Pen')history.push(drag)
    else if(drag.crop.w&&drag.crop.h)history.push({crop:drag.crop})
    drag=null
    redraw()
    if(mode==='Crop')tool('View')
  }
  canvas.onpointercancel=e=>{
    if(drag?.id===e.pointerId){drag=null;redraw()}
  }
  save.onclick=async()=>{
    if(busy||drag||canvas.hidden)return
    showPalette(false)
    if(selectionFull()){
      hint.textContent='Auswahl voll. Bitte zuerst ein Bild abwählen.'
      return
    }
    if(!history.length){
      dialog.close()
      if(picker){
        pickerSelected.add(item.id)
        applyImageSelection(key)
      }
      return
    }
    busy=true
    updateActions()
    hint.textContent='Kopie wird gespeichert …'
    try{
      const data=canvas.toDataURL('image/png').split(',')[1]
      if(!data)throw Error('Bild zu groß')
      const name=(item.name||'Bild').replace(/\.[^.]*$/,'')+'-bearbeitet.png'
      const copy=await transport({images:'import',name,data})
      dialog.close()
      if(picker){
        appImages.unshift(copy)
        pickerSelected=new Set([...pickerSelected].map(id=>id===item.id?copy.id:id))
        pickerSelected.add(copy.id)
        applyImageSelection(key)
      }else{
        setDraftImages(key,(draftImages.get(key)||[]).map(i=>i.id===item.id?copy:i))
        renderAttachments()
        updateTurnActions()
      }
    }catch(err){
      hint.textContent=err.message
      busy=false
      updateActions()
    }
  }
  dialog.showModal()
  observer.observe(stage)
  await loadImage()
}
