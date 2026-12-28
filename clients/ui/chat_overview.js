'use strict'

// The overview sits above the active view. Keep the feed, scroll position and
// draft intact while switching between the overview and its detail pages.
let activeOverview=null

function syncChatOverview(p,chat){
  const state=activeOverview
  if(!state||!p||state.pid!==p.id||state.cid!==chatId()||state.origin!==config){
    $('sections').close()
    return
  }
  const name=chat?.name||p.name
  const model=choices.get(draftKey())?.model||chat?.model||p.model||agentDisplayName(chat?.agent||p.agent)
  const home=state.page==='home'
  const titles={home:name,usage:'Token & Kosten',history:'Skriptläufe',group:'Einzelläufe',run:'Skriptausführung'}
  $('sectionHeading').textContent=titles[state.page]
  const scopedChat=state.scope===state.cid?chat:p.chats?.find(c=>c.id===state.scope)
  const scopeName=state.scope===null?p.name:scopedChat?.name||state.scope
  $('sectionSubtitle').textContent=home?p.name+' · '+model:state.page==='usage'?scopeName:p.name+' · '+name
  if(home||state.page==='usage')loadSectionUsage(state,p)
  $('sectionSubtitle').title=state.scope===null?'':authLabel(scopedChat?.auth||p.auth)
  $('sectionRename').hidden=!home||!chat
  $('sectionVm').hidden=!home
  $('sectionVm').dataset.status=p.status
  $('sectionVm').textContent=({running:'VM aktiv',starting:'VM startet',stopping:'VM stoppt',off:'VM aus',deleting:'Wird gelöscht'})[p.status]||p.status
}

function showSectionPage(page,restore){
  const state=activeOverview
  const dialog=$('sections')
  if(state.page&&!restore){
    state.stack.push({page:state.page,scroll:dialog.scrollTop,focus:document.activeElement})
  }
  state.page=page
  state.report=null
  const usage=page==='usage'
  $('sectionHome').hidden=page!=='home'
  $('sectionCost').hidden=page!=='home'&&!usage
  $('sectionScope').hidden=!usage
  if(!usage)state.scope=state.cid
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
  const previous=state.stack.at(-1)?.page
  $('chatTab').querySelector('span').textContent=({history:'Skriptläufe',group:'Einzelläufe',home:'Übersicht'})[previous]||'Zum Chat'
  syncChatOverview(project(),selectedChat())
  const target=restore?.focus?.isConnected?restore.focus:$('chatTab')
  target.focus({preventScroll:true})
  dialog.scrollTop=restore?.scroll||0
}

function backInOverview(){
  const previous=activeOverview.stack.pop()
  if(previous)showSectionPage(previous.page,previous)
  else selectTab('history')
}

function openChatOverview(page='home'){
  const dialog=$('sections')
  const state={pid:current,cid:chatId(),origin:config,metric:'cost',stack:[],scope:chatId(),reports:new Map()}
  activeOverview=state
  dialog.onclose=()=>{
    if(dialog.open)return
    activeOverview=null
    state.reports.clear()
    state.report=null
    $('sectionDetails').replaceChildren()
    $('sectionLimits').open=false
    $('sectionRuns').replaceChildren()
    $('sectionHistoryList').replaceChildren()
    $('sectionGroup').replaceChildren()
    $('sectionRunDetail').replaceChildren()
  }
  dialog.oncancel=e=>{
    e.preventDefault()
    backInOverview()
  }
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
  for(const key of ['files','secrets','scripts'])setSectionRow(key,'',loading)
  $('sectionRuns').textContent=loading

  async function load(key,renderData){
    const query=key==='files'?'live=1&scope=':'chatId='
    const path='/'+state.pid+'/'+key+'?'+query+encodeURIComponent(state.cid)+(key==='scripts'?'&runScope=chat':'')
    const data=await request(path).catch(()=>null)
    if(!dialog.open||activeOverview!==state||state.origin!==config)return
    if(data)renderData(data)
    else{
      setSectionRow(key,'–','Nicht verfügbar')
      if(key==='scripts')$('sectionRuns').textContent='Skriptläufe nicht verfügbar'
    }
  }
  load('files',data=>setSectionRow('files',...sectionFiles(data,state.cid)))
  load('secrets',data=>setSectionRow('secrets',...sectionSecrets(data)))
  load('scripts',data=>{
    const jobs=(data.cronJobs||[]).filter(job=>job.enabled).length
    setSectionRow('scripts',data.enabled.length,jobs===1?'1 geplanter Job':jobs+' geplante Jobs')
    const runs=chatScriptRuns(data.runs||[],state.pid,state.cid)
    state.groups=groupScriptRuns(runs)
    $('sectionRuns').replaceChildren(...state.groups.slice(0,3).map(sectionRunGroup))
    $('sectionRunHistory').disabled=!runs.length
    if(!runs.length)$('sectionRuns').textContent='Keine Skriptläufe für diesen Chat gefunden.'
  })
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

function sectionSecrets(data){
  const shared=new Set(data.granted||[])
  const all=new Set([...shared,...(data.chatGranted||[])])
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
    const key=JSON.stringify([run.script,run.target,run.source,run.args])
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

function sectionRunStatus(run){
  const badge=formatRunStatusBadge(run)
  const meta=el('span','','run-meta')
  meta.append(el('strong',badge.cls==='ok'?'Erfolgreich':badge.text,'run-'+badge.cls),' · '+formatRunSource(run.source))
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
  const start=group.at(-1).startedAt,end=latest.startedAt
  if(Number.isFinite(start)&&Number.isFinite(end)){
    const dates=new Intl.DateTimeFormat('de-DE',{dateStyle:'short',timeStyle:'medium'})
    text.append(el('span',dates.formatRange(start*1000,end*1000),'run-meta'))
  }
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
  meta.append(formatRunSource(latest.source))
  text.append(meta)
  return sectionRunRow(text,sectionRunOutput(latest,{latest:true}),()=>{
    $('sectionGroup').replaceChildren(el('h2',title),el('code',sectionArgs(latest)),
      ...group.map(run=>sectionRun(run,true)))
    showSectionPage('group')
  })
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

function sectionRunRow(text,output,open,startedAt){
  const item=el('div','','section-run')
  const button=el('button','','run-link')
  button.append(text)
  stamp(button,startedAt)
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
  const chat=cid===state.cid?selectedChat():p.chats?.find(c=>c.id===cid)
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
      }))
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
