'use strict'

// The overview sits above the active view. Keep the feed, scroll position and
// draft intact while switching between the overview and its detail pages.
let activeOverview=null

function syncChatOverview(p,chat){
  const state=activeOverview
  // A project can be opened from the list or alongside an unrelated chat.
  if(state?.cid===null){
    p=projects.find(item=>item.id===state.pid)
    chat=null
  }else if(state?.cid!==chatId())p=null
  if(!state||!p||state.pid!==p.id||state.origin!==config){
    $('sections').close()
    return
  }
  const isProject=state.cid===null
  const name=chat?.name||p.name
  const home=state.page==='home'
  const titles={home:name,usage:'Token & Kosten',history:'Skriptläufe',group:'Einzelläufe',run:'Skriptausführung',prompt:'Anfragedetails',
    files:'Dateien',secrets:'Secrets',scripts:'Skripte'}
  $('sectionHeading').textContent=titles[state.page]
  if(isProject&&home)renderProjectChats(state,p)
  const scopedChat=state.scope===state.cid?chat:p.chats?.find(c=>c.id===state.scope)
  const scopeName=state.scope===null?p.name:scopedChat?.name||state.scope
  const promptEntry=state.page==='prompt'?state.promptEntry:null
  const promptChatName=promptEntry?(promptEntry.chatName||p.chats?.find(c=>c.id===promptEntry.chatId)?.name||(promptEntry.chatId==='main'?'Hauptchat':promptEntry.chatId)):''
  let subtitle=isProject?p.name:p.name+' · '+name
  if(home){
    subtitle=isProject?['Projekt',p.agent&&agentDisplayName(p.agent),p.model].filter(Boolean).join(' · ')
      :p.name+' · '+(choices.get(draftKey())?.model||chat?.model||p.model||agentDisplayName(chat?.agent||p.agent))
  }else if(state.page==='usage')subtitle=scopeName
  else if(promptEntry)subtitle=[promptChatName,promptEntry.model||'Standardmodell'].filter(Boolean).join(' · ')
  $('sectionSubtitle').textContent=subtitle
  if(home||state.page==='usage')loadSectionUsage(state,p)
  $('sectionSubtitle').title=state.scope===null&&state.page==='usage'?'':authLabel((state.page==='prompt'?p.chats?.find(c=>c.id===promptEntry?.chatId):scopedChat)?.auth||p.auth)
  $('sectionRename').hidden=!home||!chat
  $('sectionVm').hidden=!home
  $('sectionVm').dataset.status=p.status
  $('sectionVm').textContent=vmLabel(p)
}

function showSectionPage(page,restore,scope=activeOverview.scope){
  const state=activeOverview
  const dialog=$('sections')
  if(state.page&&!restore){
    state.stack.push({page:state.page,scope:state.scope,scroll:dialog.scrollTop,focus:document.activeElement})
  }
  state.page=page
  state.report=null
  const usage=page==='usage'
  $('sectionHome').hidden=page!=='home'
  $('sectionCost').hidden=page!=='home'&&!usage
  $('sectionScope').hidden=!usage||state.cid===null
  state.scope=usage||page==='prompt'?scope:state.cid
  $('sectionWorkspace').hidden=!['files','secrets','scripts'].includes(page)
  $('sectionContext').hidden=true
  $('sectionUsage').hidden=!usage
  $('sectionBreakdown').hidden=!usage
  $('sectionMini').hidden=usage
  $('sectionMore').hidden=usage
  $('sectionPrice').disabled=usage
  $('sectionPrice').setAttribute('aria-expanded',String(usage))
  $('sectionHistory').hidden=page!=='history'
  $('sectionGroup').hidden=page!=='group'
  $('sectionRunDetail').hidden=page!=='run'
  $('sectionPromptDetail').hidden=page!=='prompt'
  const previous=state.stack.at(-1)?.page
  $('chatTab').querySelector('span').textContent=({history:'Skriptläufe',group:'Einzelläufe',home:'Übersicht',usage:'Token & Kosten'})[previous]||(state.cid===null?'Zurück':'Zum Chat')
  syncChatOverview(project(),selectedChat())
  const target=restore?.focus?.isConnected?restore.focus:$('chatTab')
  target.focus({preventScroll:true})
  dialog.scrollTop=restore?.scroll||0
}

function backInOverview(){
  const previous=activeOverview.stack.pop()
  if(previous)showSectionPage(previous.page,previous,previous.scope)
  else if(activeOverview.cid===null)$('sections').close()
  else selectTab('history')
}

function openChatOverview(page='home'){
  openOverview(current,chatId(),page)
}

function openProjectInfo(pid){
  openOverview(pid,null,'home')
}

function openOverview(pid,cid,page){
  const dialog=$('sections')
  const isProject=cid===null
  const state={pid,cid,origin:config,metric:'cost',stack:[],scope:cid,reports:new Map(),promptDetails:new Map(),promptEntry:null,promptReqId:0}
  activeOverview=state
  dialog.onclose=()=>{
    if(dialog.open)return
    activeOverview=null
    state.reports.clear()
    state.promptDetails.clear()
    state.promptEntry=null
    state.report=null
    for(const key of ['files','secrets','scripts'])$(key+'Tab').onclick=null
    $('sectionChatList').replaceChildren()
    $('sectionWorkspace').replaceChildren()
    $('sectionDetails').replaceChildren()
    $('sectionLimits').open=false
    $('sectionRuns').replaceChildren()
    $('sectionHistoryList').replaceChildren()
    $('sectionGroup').replaceChildren()
    $('sectionRunDetail').replaceChildren()
    $('sectionPromptDetail').replaceChildren()
  }
  dialog.oncancel=e=>{
    e.preventDefault()
    backInOverview()
  }
  $('sectionChats').hidden=!isProject
  $('sectionRunsTitle').textContent=isProject?'Skriptläufe im Projekt':'Skriptläufe im Chat'
  $('sectionHistoryNote').textContent='Die letzten Aufrufe aus diesem '+(isProject?'Projekt':'Chat')+', neueste zuerst'
  $('chatTab').onclick=backInOverview
  $('sectionPrice').onclick=$('sectionMini').onclick=()=>showSectionPage('usage')
  $('sectionRunHistory').disabled=true
  $('sectionHistoryList').replaceChildren()
  $('sectionRunHistory').onclick=()=>{
    if(!$('sectionHistoryList').childElementCount){
      $('sectionHistoryList').replaceChildren(...state.groups.map(sectionRunGroup))
    }
    showSectionPage('history')
  }
  $('shareCost').onclick=()=>renderSectionShares(state,'cost')
  $('shareTokens').onclick=()=>renderSectionShares(state,'tokens')
  $('scopeChat').onclick=()=>switchUsageScope(state.cid)
  $('scopeProject').onclick=()=>switchUsageScope(null)
  $('sectionLimits').ontoggle=()=>{
    if($('sectionLimits').open)loadLimits()
  }
  dialog.showModal()
  showSectionPage(page)
  if(page==='usage')return
  const loading='Wird geladen …'
  for(const key of ['files','secrets','scripts']){
    setSectionRow(key,'',loading)
    $(key+'Tab').disabled=isProject
    $(key+'Tab').onclick=()=>selectTab(key)
  }
  $('sectionRuns').textContent=loading

  async function load(key,renderData){
    const query=key==='files'?'?live=1&scope='+encodeURIComponent(cid??'all')
      :isProject?'':'?chatId='+encodeURIComponent(cid)+(key==='scripts'?'&runScope=chat':'')
    const path='/'+pid+'/'+key+query
    const data=await request(path).catch(()=>null)
    if(!dialog.open||activeOverview!==state||state.origin!==config)return
    if(data){
      renderData(data)
      if(isProject){
        $(key+'Tab').disabled=false
        $(key+'Tab').onclick=()=>{
          renderProjectWorkspace(key,data)
          showSectionPage(key)
        }
      }
    }else{
      setSectionRow(key,'–','Nicht verfügbar')
      if(key==='scripts')$('sectionRuns').textContent='Skriptläufe nicht verfügbar'
    }
  }
  load('files',data=>setSectionRow('files',...sectionFiles(data,cid??'all')))
  load('secrets',data=>setSectionRow('secrets',...sectionSecrets(data,isProject)))
  load('scripts',data=>{
    const jobs=(data.cronJobs||[]).filter(job=>job.enabled).length
    setSectionRow('scripts',data.enabled.length,jobs===1?'1 geplanter Job':jobs+' geplante Jobs')
    const runs=isProject?(data.runs||[]).filter(run=>run.project===pid):chatScriptRuns(data.runs||[],pid,cid)
    state.groups=groupScriptRuns(runs)
    $('sectionRuns').replaceChildren(...state.groups.slice(0,3).map(sectionRunGroup))
    $('sectionRunHistory').disabled=!runs.length
    if(!runs.length)$('sectionRuns').textContent=isProject?'Noch keine Skriptläufe in diesem Projekt.':'Keine Skriptläufe für diesen Chat gefunden.'
  })
}

function renderProjectChats(state,p){
  const rows=(p.chats||[]).filter(c=>!c.archived).map(c=>chatRow(p,c)).sort(compareChats)
  const add=$('sectionNewChat')
  add.disabled=!!(p.exclusive||actions.has(p.id)||p.status==='deleting')
  add.onclick=()=>{
    $('sections').close()
    newChat(p.id)
  }
  const limit=3
  const shown=state.allChats?rows:rows.slice(0,limit)
  const signature=JSON.stringify([state.allChats,rows.length,current,chatId(),
    shown.map(({c,label,rank})=>[c.id,c.name,c.agent,c.lastReplyAt,label,rank])])
  if(state.chatSignature===signature)return
  state.chatSignature=signature
  $('sectionChatCount').textContent=rows.length===1?'1 Chat':rows.length+' Chats'
  const list=$('sectionChatList')
  list.replaceChildren(...shown.map(row=>{
    const button=chatButton(row)
    button.onclick=()=>{
      $('sections').close()
      select(p.id,row.c.id)
    }
    return button
  }))
  if(!rows.length)list.append(el('p','Keine Chats außerhalb des Archivs.','quota-note'))
  const more=$('sectionAllChats')
  more.hidden=rows.length<=limit
  more.textContent=state.allChats?'Weniger anzeigen':'Alle '+rows.length+' Chats anzeigen'
  more.setAttribute('aria-expanded',String(!!state.allChats))
  more.onclick=()=>{
    state.allChats=!state.allChats
    syncChatOverview()
  }
}

function renderProjectWorkspace(key,data){
  const box=$('sectionWorkspace')
  box.replaceChildren()
  function row(parent,name,detail){
    const item=el('div','','workspace-item')
    item.append(el('b',name),el('span',detail))
    parent.append(item)
  }
  if(key==='files'){
    const [count,note]=sectionFiles(data,'all')
    row(box,count==='–'?'Dateien':count+(count==='1'?' Datei':' Dateien'),note)
    function folder(parent,node){
      for(const dir of node.sortedDirs){
        const group=el('details')
        group.append(el('summary',dir.name+' ('+dir.count+')'))
        group.ontoggle=()=>{
          if(group.open&&group.childElementCount===1)folder(group,dir)
        }
        parent.append(group)
      }
      for(const file of node.files)row(parent,file.name,formatBytes(file.size))
    }
    folder(box,buildFileTree(data.files))
  }else if(key==='secrets'){
    const shared=new Set(data.granted||[])
    const chats=new Map((data.chats||[]).map(c=>[c.id,c.name]))
    const scoped=new Map()
    for(const [cid,names] of Object.entries(data.chatGrants||{})){
      for(const name of names){
        if(shared.has(name))continue
        if(!scoped.has(name))scoped.set(name,[])
        scoped.get(name).push(chats.get(cid)||cid)
      }
    }
    for(const name of shared)row(box,name,'Projektweit')
    for(const [name,names] of scoped)row(box,name,'Nur in Chats · '+names.join(', '))
    if(!box.childElementCount)row(box,'Keine Secrets freigegeben','')
  }else{
    const scripts=new Map((data.available||[]).map(item=>[item.name,item]))
    for(const entry of data.enabled){
      const item=scripts.get(entry.name)
      row(box,entry.name,[item?.description,item?.target==='worker'?'Worker-VM':item?'Controller':''].filter(Boolean).join(' · '))
    }
    if(!data.enabled.length)row(box,'Keine Skripte aktiviert','')
    for(const job of data.cronJobs||[]){
      row(box,job.name,[job.enabled?'Geplant':'Pausiert',job.schedule,job.script].filter(Boolean).join(' · '))
    }
  }
}

function setSectionRow(key,count,note){
  $(key+'Count').textContent=count
  $(key+'Detail').textContent=note
}

function sectionFiles(data,cid){
  if(data.source==='snapshot'&&data.hasSnapshot===false)return ['–','Noch keine Sicherung']
  const {displayFiles}=scopeFilesForDisplay(data.files,cid)
  const folders=new Set()
  let bytes=0
  for(const [path,item] of Object.entries(displayFiles)){
    bytes+=item.size||0
    for(let i=path.indexOf('/');i>=0;i=path.indexOf('/',i+1))folders.add(path.slice(0,i))
  }
  const count=Object.keys(displayFiles).length
  const label=folders.size+' Ordner · '+formatBytes(bytes)
  return [fmtDeInt(count)+(data.truncated?'+':''),label+(data.truncated?' · Auszug':data.source==='snapshot'?' · Sicherung':'')]
}

function sectionSecrets(data,isProject=false){
  const shared=new Set(data.granted||[])
  const grants=isProject?Object.values(data.chatGrants||{}).flat():data.chatGranted||[]
  const all=new Set([...shared,...grants])
  if(isProject)return [all.size,shared.size+' projektweit · '+(all.size-shared.size)+' nur in Chats']
  return [all.size,shared.size+' im Projekt · '+(all.size-shared.size)+' nur im Chat']
}

// Older controllers ignore runScope. Never display their other chats' logs.
// "triggers" records downstream chats, not the caller of the script.
function chatScriptRuns(runs,pid,cid){
  return runs.filter(run=>run.project===pid&&run.chat===cid&&!run.job&&
    (run.source==='agent'||run.source==='manual'))
}

function groupScriptRuns(runs){
  const groups=[]
  let previous
  for(const run of runs){
    const key=JSON.stringify([run.script,run.target,run.source,run.chat,run.job,run.widget,run.args])
    if(key!==previous)groups.push([])
    groups.at(-1).push(run)
    previous=key
  }
  return groups
}

function sectionArgs(run){
  if(!run.args?.length)return 'Keine Parameter'
  return run.args.map(arg=>/^[\w./:@%+=,-]+$/.test(arg)?arg:JSON.stringify(arg)).join(' ')
}

function sectionRunSource(run){
  const source=formatRunSource(run.source,run.job,run.widget)
  if(activeOverview?.cid!==null||!run.chat)return source
  const p=projects.find(item=>item.id===activeOverview.pid)
  return source+' · '+(p?.chats?.find(c=>c.id===run.chat)?.name||run.chat)
}

function sectionRunStatus(run){
  const badge=formatRunStatusBadge(run)
  const meta=el('span','','run-meta')
  meta.append(el('strong',badge.cls==='ok'?'Erfolgreich':badge.text,'run-'+badge.cls),' · '+sectionRunSource(run))
  if(Number.isFinite(run.durationMs))meta.append(' · '+(run.durationMs/1000).toLocaleString('de-DE',{maximumFractionDigits:2})+' s')
  return meta
}

function sectionRunOutput(run,{expanded=false,latest=false}={}){
  const label=latest?'Neueste Ausgabe':'Ausgabe'
  const panel=el('div','','run-log')
  const parts=[['Fehler',run.error],['stdout',run.stdout],['stderr',run.stderr]].filter(([,value])=>value)
  if(!parts.length){
    panel.textContent=latest?'Letzter Lauf ohne Ausgabe':'Keine Ausgabe'
    if(run.status==='running')panel.textContent=label+' nach Abschluss verfügbar'
    return panel
  }
  const toggle=el('button',run.truncated?label+' (gekürzt)':label,'run-toggle')
  const wrapper=el('div','','run-reveal')
  const content=el('div','','run-content')
  wrapper.append(content)
  function change(open){
    if(open&&!content.childElementCount){
      for(const [label,value] of parts)content.append(el('b',label),el('pre',value,'script-output'))
    }
    toggle.setAttribute('aria-expanded',String(open))
    wrapper.inert=!open
    expanded=open
  }
  change(expanded)
  function revealStart(){
    if(!expanded||!wrapper.getClientRects().length)return
    const dialog=$('sections')
    const bounds=wrapper.getBoundingClientRect()
    const delta=bounds.top+Math.min(bounds.height,140)-dialog.getBoundingClientRect().bottom
    if(delta>0)dialog.scrollBy({top:delta+12,behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'})
  }
  wrapper.ontransitionend=event=>{
    if(event.propertyName==='grid-template-rows')revealStart()
  }
  toggle.onclick=()=>{
    change(!expanded)
    if(expanded)revealStart()
  }
  panel.append(toggle,wrapper)
  return panel
}

function sectionRunGroup(group){
  const [latest]=group
  if(group.length===1)return sectionRun(latest)
  const title=group.length+' × '+latest.script
  const text=el('span','')
  text.append(el('b',title),el('code',sectionArgs(latest)))
  const counts=new Map()
  for(const run of group){
    const {cls}=formatRunStatusBadge(run)
    counts.set(cls,(counts.get(cls)||0)+1)
  }
  const meta=el('span','','run-meta')
  const labels={ok:'erfolgreich',err:'fehlgeschlagen',running:'laufend',paused:'unterbrochen'}
  for(const [cls,count] of counts){
    meta.append(el('strong',count+' '+labels[cls],'run-'+cls),' · ')
  }
  meta.append(sectionRunSource(latest))
  text.append(meta)
  return sectionRunRow(text,sectionRunOutput(latest,{latest:true}),()=>{
    $('sectionGroup').replaceChildren(el('h2',title),el('code',sectionArgs(latest)),
      ...group.map(run=>sectionRun(run,true)))
    showSectionPage('group')
  },group.at(-1).startedAt,latest.startedAt)
}

function sectionRun(run,inGroup=false){
  const text=el('span','')
  if(inGroup)text.append(el('b',formatRunTimestamp(run.startedAt)))
  else text.append(el('b',run.script),el('code',sectionArgs(run)))
  text.append(sectionRunStatus(run))
  return sectionRunRow(text,sectionRunOutput(run),()=>{
    renderRunDetail(run)
    showSectionPage('run')
  },inGroup?null:run.startedAt)
}

function sectionRunRow(text,output,open,startedAt,lastStartedAt){
  const item=el('div','','section-run')
  const button=el('button','','run-link')
  button.append(text)
  stamp(button,startedAt,lastStartedAt)
  button.onclick=open
  item.append(button,output)
  return item
}

function renderRunDetail(run){
  const info=el('dl','')
  function field(label,value){
    info.append(el('dt',label),el('dd',value))
  }
  field('Ausgeführt auf',run.target==='worker'?'Worker-VM':'Controller')
  field('Start',formatRunTimestamp(run.startedAt))
  if(run.finishedAt)field('Ende',formatRunTimestamp(run.finishedAt))
  if(run.exitCode!=null)field('Exit-Code',run.exitCode)
  $('sectionRunDetail').replaceChildren(el('h2',run.script),sectionRunStatus(run),
    el('h3','Parameter'),el('code',sectionArgs(run)),info,sectionRunOutput(run,{expanded:true}))
}

function switchUsageScope(cid){
  const state=activeOverview
  if(state.cid===null)return showSectionPage('usage',null,cid)
  state.scope=cid
  $('sections').scrollTop=0
  syncChatOverview(project(),selectedChat())
  $('chatTab').focus({preventScroll:true})
}

function refreshSectionUsage(){
  const state=activeOverview
  if(!state||!$('sections').open)return
  for(const report of state.reports.values()){
    report.key=null
    report.time=0
  }
  syncChatOverview(project(),selectedChat())
}

async function loadSectionUsage(state,p){
  const cid=state.scope
  const chat=cid!==null&&cid===state.cid?selectedChat():p.chats?.find(c=>c.id===cid)
  const projectScope=cid===null
  const key=JSON.stringify(projectScope
    ?[p.status,p.chats?.map(c=>[c.id,c.lastSeq,c.name,!!c.progress])]
    :[chat?.lastSeq,chat?.contextUsage,!!chat?.progress])
  const cached=state.reports.get(cid)
  const now=Date.now()
  function display(report){
    if(state.report===report)return
    state.report=report
    $('scopeChat').setAttribute('aria-pressed',String(cid===state.cid))
    $('scopeProject').setAttribute('aria-pressed',String(projectScope))
    renderSectionContext(projectScope?null:report.data?.windowUsage||chat?.contextUsage)
    renderSectionUsage(state,report.data,report.message)
    const details=$('sectionDetails')
    details.replaceChildren()
    if(state.page!=='usage'||!report.data)return
    function renderRequests(){
      details.replaceChildren(...usageDetailNodes(report.data,p,switchUsageScope,report.limit,()=>{
        report.limit+=100
        renderRequests()
      },entry=>openPromptDetail(state,entry),state.cid))
    }
    renderRequests()
  }
  if(cached){
    display(cached)
    const age=now-cached.time
    const vmTick=projectScope&&p.status==='running'&&age>=30000
    if(cached.pending||age<5000||(cached.data&&!vmTick&&cached.key===key))return
  }
  const report={key,time:now,pending:true,limit:cached?.limit||USAGE_PROMPTS_PAGE,
    data:cached?.data,message:cached?.data?'':'Wird geladen …'}
  state.reports.set(cid,report)
  if(!report.data)display(report)
  const query=projectScope?'':'?chatId='+encodeURIComponent(cid)
  const data=await request('/'+state.pid+'/usage'+query).catch(()=>null)
  if(!$('sections').open||state!==activeOverview||state.origin!==config||state.reports.get(cid)!==report)return
  report.pending=false
  report.data=data
  report.message=data?'':'Nicht verfügbar'
  if(state.scope===cid&&(state.page==='usage'||state.page==='home')){
    state.report=null
    display(report)
  }
}

function renderSectionContext(ctx){
  const box=$('sectionContext')
  box.hidden=!Number.isFinite(ctx?.used)
  if(box.hidden)return
  const size=ctx.size>0?' / '+fmtDeInt(ctx.size):''
  const approx=ctx.estimated||ctx.sizeEstimated?'≈ ':''
  box.replaceChildren(el('b','Kontextfenster'),el('span',approx+fmtDeInt(ctx.used)+size+' Token'))
  const percent=ctx.percent??(ctx.size>0?100*ctx.used/ctx.size:null)
  if(Number.isFinite(percent)){
    const bar=el('div','','quota-bar')
    const fill=el('div','','quota-fill'+(percent>=90?' high':percent>=70?' warn':''))
    fill.style.width=Math.max(0,Math.min(100,percent))+'%'
    bar.append(fill)
    box.append(el('b',Math.round(percent)+' %'),bar)
  }
}

function sectionMetrics(data,totals=data?.totals||{}){
  const cost=data?.cost||{}
  const input=cost.uncachedInputTokens??(data?.totals?uncachedInputTokens(data):totals.inputTokens)
  return [
    ['Read','Eingabe ohne Cache','input',input],
    ['Cached Read','Cache gelesen','cachedRead',totals.cachedReadTokens],
    ['Cache Write','Cache geschrieben','cachedWrite',totals.cachedWriteTokens],
    ['Write','Ausgabe','output',cost.billableOutputTokens??totals.outputTokens]
  ].map(([label,note,key,tokens])=>({label,note,tokens,cost:cost[key+'Usd'],rate:data?.usdPerMillion?.[key]}))
}

function modelBreakdown(model){
  const box=el('div','','model-breakdown')
  const header=el('div','','model-total')
  header.append(el('b',model.model),el('strong',formatUsd(model.costUsd)))
  const info=[model.totalTokens==null?'Keine Messung':fmtDeInt(model.totalTokens)+' Token',
    model.measured+' von '+model.prompts+' Anfragen gemessen']
  if(model.weeklyBudgetPercent!=null)info.push(formatBudgetPercent(model.weeklyBudgetPercent)+' Woche')
  box.append(header,el('p',info.join(' · ')))
  if(model.fallback)box.append(el('p','Ersatztarif für die Schätzung · '+model.rateModel,'model-fallback'))
  if(model.priced<model.measured)box.append(el('p',(model.measured-model.priced)+' ohne Preisschätzung'))
  const table=el('table','')
  const head=el('tr','')
  for(const label of ['Verbrauch','Token','$/Mio. Token','Kosten'])head.append(el('th',label))
  table.append(head)
  for(const {note,tokens,rate,cost} of sectionMetrics(model,model)){
    const row=el('tr','')
    const unit=Number.isFinite(rate)?rate.toLocaleString('de-DE',{minimumFractionDigits:2,maximumFractionDigits:6}):'–'
    row.append(el('th',note),el('td',tokens==null?'–':fmtDeInt(tokens)),el('td',unit),el('td',formatUsd(cost)))
    table.append(row)
  }
  box.append(table)
  if(model.thoughtTokens!=null)box.append(el('p','Reasoning · '+fmtDeInt(model.thoughtTokens)+' Token'))
  return box
}

function renderSectionUsage(state,data,message){
  state.metrics=sectionMetrics(data)
  const cost=data?.cost
  const partial=Number.isFinite(cost?.totalUsd)&&(cost.unpricedPrompts>0||data.measured<data.prompts?.length)
  $('sectionEstimate').textContent=partial?'API-Schätzung (teilweise)':'Geschätzte API-Kosten'
  $('sectionUsd').textContent=formatUsd(cost?.totalUsd)
  const total=data?.totals?.totalTokens
  const count=data?.prompts?.length
  $('sectionTokens').replaceChildren(message||(total==null?'Keine Messwerte':fmtDeInt(total)+' Token'))
  if(count!=null)$('sectionTokens').append(el('span',fmtDeInt(count)+(count===1?' Anfrage':' Anfragen')))
  const mini=$('sectionMini')
  mini.replaceChildren()
  for(const {label,tokens} of state.metrics){
    const value=Number.isFinite(tokens)?fmtDeInt(tokens):'–'
    const metric=el('span',label)
    const short=el('b',tokens>=1000000?formatCompactTokens(tokens):value)
    short.title=value
    metric.append(short)
    mini.append(metric)
  }
  const models=data?.byModel||[]
  $('sectionBreakdown').replaceChildren(...(state.page==='usage'?models.map(modelBreakdown):[]))
  renderSectionShares(state,state.metric)
}

function renderSectionShares(state,metric){
  state.metric=metric
  $('shareTokens').setAttribute('aria-pressed',String(metric==='tokens'))
  $('shareCost').setAttribute('aria-pressed',String(metric==='cost'))
  const plot=$('sectionPlot')
  const sum=key=>state.metrics.reduce((n,row)=>n+(row[key]||0),0)
  const total=sum(metric)
  plot.replaceChildren()
  if(!total){
    plot.textContent='Keine Werte für die Verteilung'
    return
  }
  const percent=value=>value.toLocaleString('de-DE',{maximumFractionDigits:1})+' %'
  for(const row of state.metrics){
    const share=Number.isFinite(row[metric])?100*row[metric]/total:NaN
    const bar=el('div','','quota-bar'), fill=el('div','','quota-fill')
    fill.style.width=Number.isFinite(share)?share+'%':'0%'
    bar.append(fill)
    plot.append(el('span',row.label),bar,el('b',Number.isFinite(share)?percent(share):'–'))
  }
  const top=state.metrics.reduce((a,b)=>(b[metric]||0)>(a[metric]||0)?b:a)
  if(sum('tokens')&&sum('cost')&&Number.isFinite(top.tokens)&&Number.isFinite(top.cost)){
    const info=el('p',top.label+' macht ')
    info.append(el('b',percent(100*top.tokens/sum('tokens'))+' der erfassten Token'),' und ',
      el('b',percent(100*top.cost/sum('cost'))+' der geschätzten Kosten'),' aus.')
    plot.append(info)
  }
}

function formatToolDuration(ms){
  if(!Number.isFinite(ms)||ms<0)return ''
  if(ms<100)return '< 0,1 s'
  if(ms<1000)return (ms/1000).toLocaleString('de-DE',{minimumFractionDigits:2,maximumFractionDigits:2})+' s'
  if(ms<60000)return (ms/1000).toLocaleString('de-DE',{maximumFractionDigits:1})+' s'
  const totalSec=Math.round(ms/1000)
  return Math.floor(totalSec/60)+':'+String(totalSec%60).padStart(2,'0')+' min'
}

function promptToolStatusInfo(status){
  if(status==='failed')return {cls:'err',text:'Fehlgeschlagen'}
  if(status==='denied')return {cls:'err',text:'Abgelehnt'}
  if(status==='cancelled')return {cls:'paused',text:'Abgebrochen'}
  if(status==='in_progress'||status==='pending'||status==='running')return {cls:'running',text:'Läuft'}
  return {cls:'ok',text:'Erfolgreich'}
}

function promptToolCategoryLabel(category){
  if(category==='script')return 'Skript'
  if(category==='secret')return 'Secret'
  if(category==='review')return 'Prüfung'
  if(category==='steps')return 'Schritte'
  return ''
}

function renderPromptToolCall(call){
  const item=el('div','','prompt-tool-call')
  const head=el('div','','prompt-tool-head')
  const catLabel=promptToolCategoryLabel(call.category)
  if(catLabel)head.append(el('span',catLabel,'prompt-tool-cat cat-'+call.category))
  head.append(el('b',call.title||'Werkzeug'))
  item.append(head)
  if(call.detail)item.append(el('code',call.detail,'prompt-tool-detail'))
  const status=promptToolStatusInfo(call.status)
  const meta=el('span','','run-meta')
  meta.append(el('strong',status.text,'run-'+status.cls))
  const dur=formatToolDuration(call.durationMs)
  if(dur)meta.append(' · '+dur)
  item.append(meta)
  if(call.output&&typeof call.output==='object'){
    item.append(sectionRunOutput(call.output))
  }
  return item
}

function renderPromptDetail(state,entry,detail,{loading=false,error=''}={}){
  const box=$('sectionPromptDetail')
  const fmt=n=>n==null?'–':fmtDeInt(n)
  const data=detail||{}
  const usageCounts=data.usage??entry.usage
  const cost=data.cost??entry.cost
  const reasonText=data.reason||promptReasonText(entry)
  const purpose=data.purpose||entry.purpose
  const toolCount=Number.isFinite(data.toolCallsCount)?data.toolCallsCount:(entry.toolCalls||0)
  const reasonCls='usage-reason'+(isMetaPurpose(purpose)?' meta':toolCount>0?' tools':'')
  const targetCid=data.chatId||entry.chatId||state.cid
  const jumpSeq=Number.isFinite(data.jumpSeq)?data.jumpSeq:null

  const summaryCard=el('div','','prompt-detail-card')
  const topRow=el('div','','prompt-detail-top')
  topRow.append(el('span',reasonText,reasonCls))
  const metaParts=[fmtDeDateTime(data.time??entry.time)]
  const durText=formatToolDuration(data.durationMs)
  if(durText)metaParts.push(durText)
  topRow.append(el('span',metaParts.filter(Boolean).join(' · '),'metric-sub'))
  summaryCard.append(topRow)

  if(data.promptPreview){
    summaryCard.append(el('p',data.promptPreview,'prompt-detail-preview'))
  }

  if(jumpSeq!=null&&typeof jumpToChatMessage==='function'){
    const jumpBtn=el('button','Zu Nachricht springen','prompt-jump-btn')
    jumpBtn.type='button'
    if(targetCid!==state.cid){
      const targetName=data.chatName||entry.chatName||targetCid
      jumpBtn.title='Wechselt zu „'+targetName+'“ und springt zur Nachricht'
    }
    jumpBtn.onclick=()=>jumpToChatMessage(state.pid,targetCid,jumpSeq)
    summaryCard.append(jumpBtn)
  }

  const metrics=el('dl','','prompt-detail-metrics')
  function addMetric(label,value){
    metrics.append(el('dt',label),el('dd',value))
  }
  addMetric('Token',usageCounts?fmt(usageCounts.totalTokens)+' Token':'Keine Messung')
  if(cost?.usd!=null)addMetric('Geschätzte Kosten','≈ '+formatUsd(cost.usd))
  if(entry.weeklyBudgetPercent!=null)addMetric('Wochenbudget',formatBudgetPercent(entry.weeklyBudgetPercent))
  const modelName=data.model||entry.model||'Standardmodell'
  addMetric('Modell',cost?.fallback?modelName+' (Ersatztarif '+cost.rateModel+')':modelName)
  summaryCard.append(metrics)

  const breakdown=formatPromptTokenBreakdown(usageCounts,cost)
  if(breakdown.length){
    const bd=el('div','','usage-breakdown prompt-detail-breakdown')
    for(const part of breakdown)bd.append(el('span',part,'usage-token-part'))
    summaryCard.append(bd)
  }

  const toolsSection=el('div','','prompt-tools-section')
  const toolsHead=el('div','','prompt-tools-head')
  toolsHead.append(el('h2','Tool-Aufrufe'))
  if(!loading&&!error){
    const pGroups=data.parallelGroupsCount||0
    const countLabel=toolCount===0?'Keine':(toolCount===1?'1 Aufruf':fmt(toolCount)+' Aufrufe')
      +(pGroups>0?' · '+(pGroups===1?'1 parallele Gruppe':fmt(pGroups)+' parallele Gruppen'):'')
    toolsHead.append(el('span',countLabel,'metric-sub'))
  }
  toolsSection.append(toolsHead)

  if(loading){
    toolsSection.append(el('p','Tool-Aufrufe werden geladen …','quota-note'))
  }else if(error){
    toolsSection.append(el('p',error,'quota-note'))
  }else if(!Array.isArray(data.toolGroups)||!data.toolGroups.length){
    toolsSection.append(el('p','Keine Tool-Aufrufe bei dieser Anfrage.','quota-note'))
  }else{
    const list=el('div','','prompt-tool-groups')
    for(const group of data.toolGroups){
      const calls=Array.isArray(group.calls)?group.calls:[]
      if(!calls.length)continue
      if(group.parallel&&calls.length>1){
        const grpBox=el('div','','prompt-tool-group parallel')
        const grpHead=el('div','','prompt-parallel-head')
        grpHead.append(el('span','⇄ '+calls.length+'× parallel','prompt-parallel-badge'))
        grpBox.append(grpHead)
        const grpList=el('div','','prompt-parallel-items')
        for(const call of calls)grpList.append(renderPromptToolCall(call))
        grpBox.append(grpList)
        list.append(grpBox)
      }else{
        const grpBox=el('div','','prompt-tool-group single')
        for(const call of calls)grpBox.append(renderPromptToolCall(call))
        list.append(grpBox)
      }
    }
    toolsSection.append(list)
  }

  box.replaceChildren(summaryCard,toolsSection)
}

async function openPromptDetail(state,entry){
  if(!entry||!Number.isFinite(entry.seq))return
  const cid=entry.chatId||state.scope||state.cid
  const cacheKey=cid+':'+entry.seq
  const reqId=++state.promptReqId
  state.promptEntry=entry
  const cached=entry.stop!=null?state.promptDetails.get(cacheKey):null
  if(cached){
    renderPromptDetail(state,entry,cached)
    showSectionPage('prompt')
    return
  }
  renderPromptDetail(state,entry,null,{loading:true})
  showSectionPage('prompt')
  const query='?seq='+encodeURIComponent(entry.seq)+(cid?'&chatId='+encodeURIComponent(cid):'')
  const detail=await request('/'+state.pid+'/usage-prompt'+query).catch(()=>null)
  if(!$('sections').open||activeOverview!==state||state.origin!==config||state.promptReqId!==reqId||state.page!=='prompt')return
  if(detail){
    if(detail.stop!=null)state.promptDetails.set(cacheKey,detail)
    renderPromptDetail(state,entry,detail)
  }else{
    renderPromptDetail(state,entry,null,{error:'Anfragedetails nicht verfügbar'})
  }
}
