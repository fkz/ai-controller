'use strict'

;(()=>{
  const dialog=$('widgetDialog'), grid=$('widgetGrid'), shelf=$('widgetShelf')
  const edit=$('editWidgets'), refresh=$('refreshWidgets'), hint=$('widgetHint'), error=$('widgetError')
  const tags=new Set('p br strong b em i code pre mark h3 small span ul ol li table thead tbody tr th td details summary'.split(' '))
  let items=[], layout, editing=false, timer, generation=0, storageKey

  // Never parse script output as browser HTML, even with an older or modified server.
  function appendContent(parent,nodes,depth=0,actions=[]){
    if(depth>12||!Array.isArray(nodes))return
    for(const [index,node] of nodes.entries()){
      if(typeof node==='string')parent.append(node)
      else if(Array.isArray(node)&&Array.isArray(node[1])){
        const [tag,children]=node
        if(tag==='widget-android'||tag==='widget-desktop'){
          if((tag==='widget-android')===!!globalThis.Android)appendContent(parent,children,depth+1)
        }else if(tag==='client-version'){
          const {version,build}=$('appVersion').dataset||{}
          const code=build||children[0]
          const name=version&&version!=='@appVersion@'?version:'–'
          parent.append(/^[1-9][0-9]*$/.test(code)?name+' (Build '+code+')':name)
        }else if(tag==='widget-distance'){
          const n=children[0]
          const known=typeof n==='string'&&/^(0|[1-9][0-9]*)$/.test(n)
          const label=!known?'Unbekannt':n==='0'?'✓ Aktuell':n+(n==='1'?' Commit':' Commits')+' zurück'
          parent.append(el('strong',label,'widget-distance '+(!known?'unknown':n==='0'?'current':'behind')))
        }else if(tag==='widget-ref'||tag==='widget-pair'||tags.has(tag)){
          const child=tags.has(tag)?el(tag,''):el('div','',tag)
          appendContent(child,children,depth+1)
          const next=nodes[index+1]
          const disabled=next?.[0]==='widget-action-disabled'
          const action=tag==='h3'&&(disabled||next?.[0]==='widget-action')&&
            actions.find(a=>a.alias===next[1]?.[0])
          if(action)actionHeading(parent,child,action,disabled)
          else parent.append(child)
        }
      }
    }
  }

  function button(label,title,action){
    const btn=el('button',label)
    btn.type='button'
    btn.title=title
    btn.setAttribute('aria-label',title)
    btn.onclick=action
    return btn
  }

  const pending=new Set(), results=new Map()

  function actionHeading(parent,heading,action,disabled){
    const origin=config, key=JSON.stringify([origin.url,action.script])
    const running=pending.has(key)||action.running
    const row=el('div','','widget-action-heading')
    const controls=el('div','','widget-run')
    const eligible=action.projects||[]
    const allowed=action.projectless||eligible.length>0
    const start=button(running?'Läuft …':action.label,action.label+' · '+action.script,showConfirmation)
    start.disabled=disabled||running||editing||!allowed
    row.append(heading,start)
    parent.append(row,controls)
    const result=results.get(key)
    if(!allowed)controls.append(el('div',action.script+' ist in keinem sichtbaren Projekt aktiviert.','widget-pending'))
    else if(result&&!running){
      const note=el('div',result.text,result.ok?'widget-run-ok':'widget-stale')
      note.setAttribute('role','status')
      controls.append(note)
    }

    function showConfirmation(){
      if(start.disabled||pending.has(key)||config!==origin)return
      start.disabled=true
      const panel=el('div','','widget-confirm')
      panel.append(el('strong',action.script),el('p',action.confirmation))
      let select
      if(action.projectless)panel.append(el('span','Ohne Projekt'))
      else if(eligible.length>1){
        select=el('select','')
        select.setAttribute('aria-label','Projekt für '+action.script)
        for(const p of eligible)select.append(new Option(p.name,p.id))
        if(eligible.some(p=>p.id===current))select.value=current
        panel.append(select)
      }else panel.append(el('span','Projekt · '+eligible[0].name))
      const cancel=button('Abbrechen','Abbrechen',()=>{
        controls.replaceChildren()
        start.disabled=false
        start.focus()
      })
      const run=button('Ausführen',action.script+' ausführen',async()=>{
        if(run.disabled||pending.has(key)||config!==origin||!dialog.open||editing)return
        const project=select?eligible.find(p=>p.id===select.value):eligible[0]
        if(!project&&!action.projectless)return
        run.disabled=true
        pending.add(key)
        results.delete(key)
        render()
        try{
          const res=await request('/widgets/run',{
            widget:action.widget,action:action.alias,project:action.projectless?null:project.id
          })
          const ok=!res.timedOut&&res.exitCode===0
          const status=res.timedOut?'Zeitüberschreitung':ok?'Erfolgreich abgeschlossen':'Fehlgeschlagen (Exit '+res.exitCode+')'
          results.set(key,{ok,text:action.script+' · '+status})
        }catch(e){
          results.set(key,{ok:false,text:action.script+' · '+e.message})
        }finally{
          pending.delete(key)
          if(config===origin&&dialog.open){
            render()
            await load()
          }
        }
      })
      run.className='primary'
      const buttons=el('div','','widget-run-buttons')
      buttons.append(cancel,run)
      panel.append(buttons)
      controls.replaceChildren(panel)
      cancel.focus()
    }
  }

  function save(){
    try{localStorage.setItem(storageKey,JSON.stringify(layout))}
    catch{
      error.textContent='Die Anordnung konnte auf diesem Gerät nicht gespeichert werden.'
      error.hidden=false
    }
    render()
  }

  function move(from,to){
    if(from===to||to<0||to>=layout.order.length)return
    const [id]=layout.order.splice(from,1)
    layout.order.splice(to,0,id)
    save()
    grid.children[to].querySelector('.widget-grip').focus()
  }

  function controls(item,index){
    const bar=el('div','','widget-actions')
    const grip=button('⠿','Verschieben mit Ziehen oder Pfeiltasten')
    grip.className='widget-grip'
    grip.onkeydown=e=>{
      const delta={ArrowLeft:-1,ArrowUp:-1,ArrowRight:1,ArrowDown:1}[e.key]
      if(delta){e.preventDefault();move(index,index+delta)}
    }
    grip.onpointerdown=e=>{
      if(!e.isPrimary||e.button!==0)return
      grip.setPointerCapture(e.pointerId)
      const card=grid.children[index]
      let target
      card.classList.add('moving')
      grip.onpointermove=event=>{
        target?.classList.remove('destination')
        target=document.elementFromPoint(event.clientX,event.clientY)?.closest('.widget-card')
        if(target!==card)target?.classList.add('destination')
      }
      grip.onlostpointercapture=()=>{
        card.classList.remove('moving')
        target?.classList.remove('destination')
        grip.onpointermove=grip.onpointerup=null
      }
      grip.onpointerup=()=>move(index,Array.from(grid.children).indexOf(target))
    }
    const before=button('←','Eine Position nach vorn',()=>move(index,index-1))
    const after=button('→','Eine Position nach hinten',()=>move(index,index+1))
    before.disabled=index===0
    after.disabled=index===layout.order.length-1
    const wide=layout.wide.includes(item.id)
    bar.append(grip,before,after,button(wide?'Schmal':'Breit','Breite ändern',()=>{
      layout.wide=wide?layout.wide.filter(id=>id!==item.id):[...layout.wide,item.id]
      save()
    }),button('−','Ausblenden',()=>{
      layout.hidden.push(item.id)
      layout.order.splice(index,1)
      save()
    }))
    return bar
  }

  function sourceName(item){
    if(item.sources)return item.sources.length===1?item.sources[0]:item.sources.length+' Datenquellen'
    return [item.projectName,item.job?'Cron · '+item.job:item.script,item.chatName].filter(Boolean).join(' · ')
  }

  function renderOutput(card,item){
    if(!item.updatedAt&&!item.lastStatus){
      card.append(el('div','Noch kein Lauf erfasst','widget-pending'))
      return
    }
    if(item.stale){
      const completed=item.lastStatus==='completed'
      const info=item.lastStatus==='running'||(completed&&!item.updatedAt)
      const reason=item.lastStatus==='render_error'?'Darstellung fehlgeschlagen':
        completed?'Erfolgreich, ohne Widget-Ausgabe':formatRunStatusBadge({status:item.lastStatus}).text
      const when=item.lastRunAt?' · '+formatRunTimestamp(item.lastRunAt):''
      card.append(el('div',reason+when,info?'widget-pending':'widget-stale'))
      if(!item.updatedAt)return
    }
    const body=el('div','','widget-content')
    appendContent(body,item.content,0,item.actions?.map(a=>({...a,widget:item.id})))
    if(item.sources?.length>1&&item.inputTimes){
      const times=el('details','')
      times.append(el('summary','Datenstände'))
      for(const source of item.sources){
        const timestamp=item.inputTimes[source]
        times.append(el('p',source+' · '+(timestamp?formatRunTimestamp(timestamp):'Noch keine Daten')))
      }
      body.append(times)
    }
    card.append(body)
    for(const chat of item.chats||[]){
      const link=button('Chat öffnen →','Chat öffnen · '+chat.projectName+' · '+chat.chatName,()=>{
        dialog.close()
        openTriggeredChat(chat.projectId,chat.chatId)
      })
      link.className='widget-chat'
      link.append(el('span',chat.chatName))
      card.append(link)
    }
    const label=item.stale?'Letzter gültiger Stand':'Stand'
    if(item.updatedAt)card.append(el('time',label+' · '+formatRunTimestamp(item.updatedAt)))
    else if(!item.content?.length)card.append(el('div','Noch keine Daten erfasst','widget-pending'))
  }

  function render(){
    const available=new Map(items.map(item=>[item.id,item]))
    if(!items.length)editing=false
    edit.disabled=!items.length
    edit.textContent=editing?'Fertig':'Anpassen'
    edit.setAttribute('aria-pressed',String(editing))
    const histories=new Map([...grid.children].map(card=>[card.widgetId,card.historyPanel]))
    grid.replaceChildren()
    shelf.replaceChildren()
    shelf.hidden=!editing||!layout.hidden.length
    hint.hidden=false
    if(!items.length)hint.textContent='Noch keine Widgets. In Nix konfigurierte Widgets und direkte Skriptausgaben erscheinen hier.'
    else if(editing)hint.textContent='Am Griff ziehen oder mit den Pfeilen verschieben. Die Anordnung bleibt auf diesem Gerät gespeichert.'
    else if(!layout.order.length)hint.textContent='Alle Widgets sind ausgeblendet. Unter „Anpassen“ kannst du sie wieder einblenden.'
    else hint.hidden=true
    for(const id of layout.hidden){
      const item=available.get(id)
      const label=item.title+' · '+sourceName(item)
      shelf.append(button('+ '+label,'Einblenden: '+label,()=>{
        layout.hidden=layout.hidden.filter(key=>key!==id)
        layout.order.push(id)
        save()
      }))
    }
    layout.order.forEach((id,index)=>{
      const item=available.get(id)
      const card=el('section','','widget-card')
      if(layout.wide.includes(id))card.classList.add('wide')
      if(editing)card.append(controls(item,index))
      const status=item.content?.find(node=>Array.isArray(node)&&node[0]==='widget-status')
      if(typeof status?.[1]?.[0]==='string'){
        const heading=el('div','','widget-heading')
        heading.append(el('h2',item.title),el('span',status[1][0],'widget-status'))
        card.append(heading)
      }else card.append(el('div',sourceName(item),'widget-source'),el('h2',item.title))
      renderOutput(card,item)
      card.widgetId=id
      const scripts=item.sources||[item.script].filter(Boolean)
      if(scripts.length){
        const previous=histories.get(id)
        card.historyPanel=previous?.scope===JSON.stringify(scripts)?previous:scriptHistoryUI.widget(scripts,item.title)
        card.append(card.historyPanel)
      }
      grid.append(card)
    })
  }

  async function load(){
    const origin=config, current=++generation
    refresh.disabled=true
    error.hidden=true
    try{
      const rev=$('appVersion').dataset?.revision
      const data=await request('/widgets'+(/^[0-9a-f]{40}$/.test(rev)?'?clientRevision='+rev:''))
      if(current!==generation||config!==origin||!dialog.open)return
      if(!Array.isArray(data))throw new Error('Dieser Controller unterstützt noch keine Widgets.')
      if(!edit.disabled&&JSON.stringify(data)===JSON.stringify(items))return
      items=data
      const ids=new Set(items.map(item=>item.id))
      for(const key of ['hidden','order','wide']){
        layout[key]=[...new Set(layout[key])].filter(id=>ids.has(id))
      }
      layout.order=layout.order.filter(id=>!layout.hidden.includes(id))
      const known=new Set([...layout.hidden,...layout.order])
      layout.order.push(...[...ids].filter(id=>!known.has(id)))
      render()
    }catch(e){
      if(current!==generation||config!==origin)return
      error.textContent='Widgets konnten nicht geladen werden. '+e.message
      error.hidden=false
      if(!items.length)hint.hidden=true
    }finally{
      if(current===generation){
        refresh.disabled=false
        for(const card of grid.children)if(card.historyPanel?.open)card.historyPanel.refresh()
      }
    }
  }

  $('widgets').onclick=()=>{
    if(!config)return
    items=[]
    results.clear()
    editing=false
    edit.disabled=true
    edit.textContent='Anpassen'
    edit.setAttribute('aria-pressed','false')
    grid.replaceChildren()
    shelf.hidden=true
    hint.hidden=false
    hint.textContent='Widgets werden geladen …'
    dialog.scrollTop=0
    storageKey='widgets:'+config.url
    layout={order:[],hidden:[],wide:[]}
    try{
      const stored=JSON.parse(localStorage.getItem(storageKey))
      for(const key of Object.keys(layout))if(Array.isArray(stored?.[key]))layout[key]=stored[key]
    }catch{}
    dialog.showModal()
    load()
    let lastCheck=Date.now()
    timer=setInterval(()=>{
      if(document.hidden||editing||refresh.disabled||dialog.querySelector('.widget-confirm'))return
      if(Date.now()-lastCheck<60000&&!items.some(item=>item.actions?.some(a=>a.running)))return
      lastCheck=Date.now()
      load()
    },5000)
  }
  edit.onclick=()=>{editing=!editing;render()}
  refresh.onclick=load
  $('closeWidgets').onclick=()=>dialog.close()
  dialog.addEventListener('close',()=>{clearInterval(timer);generation++})
})()
