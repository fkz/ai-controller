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
  const titles={home:name,usage:'Token & Kosten',history:'Skriptläufe',run:'Skriptausführung'}
  $('sectionHeading').textContent=titles[state.page]
  $('sectionSubtitle').textContent=home?p.name+' · '+model:state.page==='usage'?name+' · '+model:p.name+' · '+name
  $('sectionSubtitle').title=authLabel(chat?.auth||p.auth)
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
  const usage=page==='usage'
  $('sectionHome').hidden=page!=='home'
  $('sectionCost').hidden=page!=='home'&&!usage
  $('sectionUsage').hidden=!usage
  $('sectionBreakdown').hidden=!usage
  $('sectionMini').hidden=usage
  $('sectionMore').hidden=usage
  $('sectionPrice').disabled=usage
  $('sectionPrice').setAttribute('aria-expanded',String(usage))
  $('sectionHistory').hidden=page!=='history'
  $('sectionRunDetail').hidden=page!=='run'
  const previous=state.stack.at(-1)?.page
  $('chatTab').querySelector('span').textContent=previous==='history'?'Skriptläufe':previous?'Übersicht':'Zum Chat'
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

function openChatOverview(){
  const dialog=$('sections')
  const state={pid:current,cid:chatId(),origin:config,metric:'cost',stack:[]}
  activeOverview=state
  dialog.onclose=()=>{
    if(dialog.open)return
    activeOverview=null
    $('sectionRuns').replaceChildren()
    $('sectionHistoryList').replaceChildren()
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
      $('sectionHistoryList').replaceChildren(...state.runs.map(sectionRun))
    }
    showSectionPage('history')
  }
  $('shareCost').onclick=()=>renderSectionShares(state,'cost')
  $('shareTokens').onclick=()=>renderSectionShares(state,'tokens')
  dialog.showModal()
  showSectionPage('home')
  const loading='Wird geladen …'
  for(const key of ['files','secrets','scripts'])setSectionRow(key,'',loading)
  $('sectionRuns').textContent=loading
  renderSectionContext(selectedChat()?.contextUsage)
  renderSectionUsage(state,null,loading)

  async function load(key,renderData){
    const query=key==='files'?'live=1&scope=':'chatId='
    const path='/'+state.pid+'/'+key+'?'+query+encodeURIComponent(state.cid)+(key==='scripts'?'&runScope=chat':'')
    const data=await request(path).catch(()=>null)
    if(!dialog.open||activeOverview!==state||state.origin!==config)return
    if(data)renderData(data)
    else if(key==='usage')renderSectionUsage(state,null,'Nicht verfügbar')
    else{
      setSectionRow(key,'–','Nicht verfügbar')
      if(key==='scripts')$('sectionRuns').textContent='Skriptläufe nicht verfügbar'
    }
  }
  load('usage',data=>{
    renderSectionUsage(state,data)
    renderSectionContext(data.windowUsage||selectedChat()?.contextUsage)
  })
  load('files',data=>setSectionRow('files',...sectionFiles(data,state.cid)))
  load('secrets',data=>setSectionRow('secrets',...sectionSecrets(data)))
  load('scripts',data=>{
    const jobs=(data.cronJobs||[]).filter(job=>job.enabled).length
    setSectionRow('scripts',data.enabled.length,jobs===1?'1 geplanter Job':jobs+' geplante Jobs')
    const runs=chatScriptRuns(data.runs||[],state.pid,state.cid)
    $('sectionRuns').replaceChildren(...runs.slice(0,3).map(sectionRun))
    $('sectionRunHistory').disabled=!runs.length
    if(!runs.length)$('sectionRuns').textContent='Keine Skriptläufe für diesen Chat gefunden.'
    state.runs=runs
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

function sectionRunOutput(run,expanded=false){
  const panel=el('div','','run-log')
  const parts=[['Fehler',run.error],['stdout',run.stdout],['stderr',run.stderr]].filter(([,value])=>value)
  if(!parts.length){
    panel.textContent=run.status==='running'?'Ausgabe nach Abschluss verfügbar':'Keine Ausgabe'
    return panel
  }
  const toggle=el('button',run.truncated?'Ausgabe (gekürzt)':'Ausgabe','run-toggle')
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

function sectionRun(run){
  const item=el('div','','section-run')
  const button=el('button','','run-link')
  const text=el('span','')
  text.append(el('b',run.script),el('code',sectionArgs(run)),sectionRunStatus(run))
  button.append(text)
  stamp(button,run.startedAt)
  button.onclick=()=>{
    renderRunDetail(run)
    showSectionPage('run')
  }
  item.append(button,sectionRunOutput(run))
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
    el('h3','Parameter'),el('code',sectionArgs(run)),info,sectionRunOutput(run,true))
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

function sectionMetrics(data){
  const totals=data?.totals||{}, cost=data?.cost||{}
  return [
    ['Read','Eingabe ohne Cache',uncachedInputTokens(data),cost.inputUsd],
    ['Cached Read','Aus Cache gelesen',totals.cachedReadTokens,cost.cachedReadUsd],
    ['Cache Write','Im Cache gespeichert',totals.cachedWriteTokens,cost.cachedWriteUsd],
    ['Write','Modellausgabe',totals.outputTokens,cost.outputUsd]
  ].map(([label,note,tokens,usd])=>({label,note,tokens,cost:usd}))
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
  const mini=$('sectionMini'), table=$('sectionBreakdown')
  mini.replaceChildren()
  table.replaceChildren(el('span','Verbrauch'),el('span','Token'),el('span','Kosten'))
  for(const {label,note,tokens,cost} of state.metrics){
    const value=Number.isFinite(tokens)?fmtDeInt(tokens):'–'
    const metric=el('span',label), title=el('b',label)
    const short=el('b',tokens>=1000000?formatCompactTokens(tokens):value)
    short.title=value
    metric.append(short)
    mini.append(metric)
    title.append(el('span',note))
    table.append(title,el('span',value),el('strong',formatUsd(cost)))
  }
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
