'use strict'
const $ = id => document.getElementById(id)
const pending = new Map(), actions = new Map(), drafts = new Map(), draftUpdatedAt = new Map(), localCreatedAt = new Map(), restored = new Map()
const choices=new Map(),modeChoices=new Map()
$('permissionMode').onchange=()=>{
  modeChoices.set(draftKey(),$('permissionMode').value)
  if(typeof composingNewChat!=='undefined'&&composingNewChat)quickNewChat.permissionMode=$('permissionMode').value
  render()
}
let models=[], catalog={}, agyCatalogs={}
const agyModelRequests=new Map(), agyModelFetchedAt=new Map()
const AGY_MODEL_RETRY_MS=30000
function resetAntigravityModels(){
  agyCatalogs={}
  agyModelRequests.clear()
  agyModelFetchedAt.clear()
}
const steps={
  shutdown:'Nachricht angenommen – VM startet nach dem Herunterfahren neu',sending:'Nachricht wird gesendet',auth:'Anmeldung wird geprüft',restore:'Sicherung wird geladen',
  start:'VM startet',setup:'Arbeitsumgebung wird eingerichtet',
  bootstrap:'Bootstrap-VM startet',installer:'NixOS-Installer startet',
  image:'Systemimage wird geschrieben',boot:'NixOS startet',
  system:'Projektsystem wird geladen',snapshot:'Basis-Snapshot wird erstellt',
  unpack:'Sicherung wird entpackt',secrets:'Secrets werden synchronisiert',connect:'Agent verbindet sich',
  session:'Sitzung wird geöffnet',working:'Agent arbeitet',thinking:'Agent denkt nach',
  review:'Freigabe wird geprüft',tool:'Agent führt ein Werkzeug aus',answer:'Agent antwortet'
}
function tick(){
  if(typeof document!=='undefined'&&document.hidden)return
  for(const node of document.querySelectorAll("time[data-stop-start]"))shutdownClock(node)
  const p=project()
  const start=selectedChat()?.progress?.started||((p?.exclusive||p?.status==='starting'&&!p.chats?.some(c=>c.progress))?p.progress?.started:null)||actions.get(draftKey())?.started
  if(!start)return
  const seconds=Math.max(0,Math.floor(Date.now()/1000-start))
  $('elapsed').textContent=Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0')
}
setInterval(tick,1000)
setInterval(()=>{
  if(!document.hidden&&(secretsTab||scriptsTab||$('connection').open)){
    for(const node of document.querySelectorAll('.grant-expiry'))updateGrantTime(node)
  }
},15000)
setInterval(()=>{if(!document.hidden&&document.body.classList.contains("overview"))renderBudget()},30000)
function progressLabel(progress){
  if(progress?.question)return progress.question.permission?'Freigabe offen':'Rückfrage offen'
  return steps[progress?.step]||steps.sending
}
function renderProgressStep(node,progress){
  const label=progressLabel(progress)
  const detail=!progress?.question&&typeof progress?.detail==='string'?progress.detail.trim():''
  const full=detail?label+' · '+detail:label
  node.title=full
  if(detail&&typeof node.replaceChildren==='function'&&typeof el==='function'){
    node.replaceChildren(label,el('span',' · '+detail,'step-detail'))
  }else{
    node.textContent=full
  }
}
const progressStepsOpen=new Map()
function normalizeProgressSteps(items){
  if(!Array.isArray(items))return []
  const out=[]
  for(const item of items){
    if(!item||typeof item!=='object')continue
    const title=typeof item.title==='string'?item.title.trim():''
    if(!title)continue
    const raw=String(item.status||'pending').trim().toLowerCase()
    const status=raw==='done'||raw==='completed'||raw==='complete'?'done'
      :raw==='in_progress'||raw==='inprogress'||raw==='in-progress'||raw==='running'||raw==='active'?'in_progress'
      :raw==='skipped'||raw==='cancelled'||raw==='canceled'?'skipped'
      :raw==='failed'||raw==='error'?'failed'
      :'pending'
    out.push({title,status})
  }
  return out
}
function progressStepMeta(status){
  if(status==='done')return {icon:'✓',cls:'is-done',label:'Erledigt'}
  if(status==='in_progress')return {icon:'●',cls:'is-active',label:'Aktiv'}
  if(status==='skipped')return {icon:'–',cls:'is-skipped',label:'Übersprungen'}
  if(status==='failed')return {icon:'✕',cls:'is-failed',label:'Fehlgeschlagen'}
  return {icon:'○',cls:'is-pending',label:'Ausstehend'}
}
function renderProgressSteps(node,progress,chatKey=''){
  if(!node)return
  const list=!progress?.question?normalizeProgressSteps(progress?.steps):[]
  if(!list.length){
    node.hidden=true
    if(node.dataset)delete node.dataset.sig
    node.replaceChildren?.()
    if(chatKey&&!progress?.question)progressStepsOpen.delete(chatKey)
    return
  }
  node.hidden=false
  const isOpen=chatKey&&progressStepsOpen.has(chatKey)?progressStepsOpen.get(chatKey):true
  const sig=chatKey+'\n'+JSON.stringify(list)
  if(node.dataset?.sig===sig){
    const existing=node.children?.[0]
    if(existing&&typeof existing.open==='boolean'&&existing.open!==isOpen)existing.open=isOpen
    return
  }
  if(node.dataset)node.dataset.sig=sig
  const doneCount=list.filter(s=>s.status==='done').length
  const finishedCount=list.filter(s=>s.status==='done'||s.status==='skipped').length
  const pct=Math.round(finishedCount/list.length*100)
  const activeTitles=list.filter(s=>s.status==='in_progress').map(s=>s.title)
  const currentText=activeTitles.length
    ?activeTitles.slice(0,2).join(' · ')+(activeTitles.length>2?' (+'+(activeTitles.length-2)+')':'')
    :finishedCount===list.length?'Alle erledigt':''
  const details=el('details','','progress-steps')
  details.open=isOpen
  if(chatKey){
    details.ontoggle=()=>progressStepsOpen.set(chatKey,Boolean(details.open))
  }
  const summary=el('summary','','progress-steps-summary')
  summary.append(
    el('span','Schritte','progress-steps-label'),
    el('span',doneCount+'/'+list.length,'progress-steps-count')
  )
  const bar=el('span','','progress-steps-bar')
  bar.setAttribute?.('aria-hidden','true')
  const fill=el('span','','progress-steps-fill'+(finishedCount===list.length?' is-complete':''))
  if(fill.style)fill.style.width=pct+'%'
  bar.append(fill)
  summary.append(bar)
  if(currentText){
    const cur=el('span',' · '+currentText,'progress-steps-current')
    cur.title=currentText
    summary.append(cur)
  }
  const ol=el('ol','','progress-steps-list')
  for(const item of list){
    const meta=progressStepMeta(item.status)
    const li=el('li','','progress-step '+meta.cls)
    const icon=el('span',meta.icon,'progress-step-icon')
    icon.setAttribute?.('aria-hidden','true')
    li.title=meta.label+': '+item.title
    li.append(icon,el('span',item.title,'progress-step-title'))
    ol.append(li)
  }
  details.append(summary,ol)
  node.replaceChildren?.(details)
}
async function loadModels(){
  const origin=config
  try{
    const options=await request('/model-options').catch(async()=>
      Object.fromEntries((await request('/models')).map(id=>[id,[]])))
    const list=Object.keys(options)
    if(config===origin){catalog=options;models=list;render();if(typeof renderNewChatSettings==='function'&&$('connection')?.open&&!$('defaultsSettings')?.hidden)renderNewChatSettings()}
  }catch{ /* The next session also returns the worker's model list. */ }
}
function agentDisplayName(agent){
  if(agent==='antigravity')return 'Antigravity'
  if(agent==='vibe')return 'Mistral Vibe'
  return 'Codex'
}
function isDynamicCatalogAuth(auth){
  return auth==='google'||auth==='gemini-api-key'||auth==='mistral'||auth==='mistral-api-key'
}
function usesPermissionModes(auth){
  return isDynamicCatalogAuth(auth)
}
async function loadAntigravityModels(auth,force=false){
  if(!config||!isDynamicCatalogAuth(auth))return
  if(!force){
    if(agyModelRequests.has(auth))return
    const existing=agyCatalogs[auth]
    if(existing&&Object.keys(existing).length)return
    const last=agyModelFetchedAt.get(auth)
    if(last&&Date.now()-last<AGY_MODEL_RETRY_MS)return
  }
  const origin=config, task={}
  agyModelRequests.set(auth,task)
  try{
    const path='/model-options?auth='+encodeURIComponent(auth)+(force?'&refresh=1':'')
    const options=await request(path)
    if(config===origin&&options&&typeof options==='object'&&!Array.isArray(options)){
      agyCatalogs[auth]=options
      agyModelFetchedAt.set(auth,Date.now())
    }
  }catch{
    if(config===origin)agyModelFetchedAt.set(auth,Date.now())
  }finally{
    if(agyModelRequests.get(auth)===task)agyModelRequests.delete(auth)
    if(config===origin){render();if(typeof renderNewChatSettings==='function'&&$('connection')?.open&&!$('defaultsSettings')?.hidden)renderNewChatSettings()}
  }
}
function syncAntigravityModels(list=projects){
  const seen=new Set()
  for(const p of list||[]){
    if(isDynamicCatalogAuth(p?.auth))seen.add(p.auth)
    for(const c of p?.chats||[]){
      if(isDynamicCatalogAuth(c?.auth))seen.add(c.auth)
    }
  }
  for(const auth of seen)loadAntigravityModels(auth)
}
$('model').onchange=()=>{
  choices.set(draftKey(),{model:$('model').value,effort:''})
  if(typeof composingNewChat!=='undefined'&&composingNewChat){
    quickNewChat.model=$('model').value
    quickNewChat.effort=''
    const a=quickNewChat.auth
    renderModels({auth:a,agent:AUTH_BY_VALUE[a]?.agent||'codex',model:quickNewChat.model||null,effort:null,models:[],efforts:{}},quickNewChat.routing)
    if(typeof syncQuickNewChatDiscard==='function')syncQuickNewChatDiscard()
    if(typeof renderTree==='function')renderTree()
    return
  }
  renderModels({...project(),...selectedChat()},false)
}
$('effort').onchange=()=>{
  choices.set(draftKey(),{model:$('model').value,effort:$('effort').value})
  if(typeof composingNewChat!=='undefined'&&composingNewChat){
    quickNewChat.effort=$('effort').value
    if(typeof syncQuickNewChatDiscard==='function')syncQuickNewChatDiscard()
    if(typeof renderTree==='function')renderTree()
  }
}
const effortNames={off:'Aus',none:'Keine',minimal:'Minimal',low:'Niedrig',medium:'Mittel',high:'Hoch',xhigh:'Sehr hoch',extra:'Extra',max:'Maximal'}
function renderModels(p,busy){
  const isDyn=p.agent==='antigravity'||p.agent==='vibe'
  const dynCatalog=isDyn?(agyCatalogs[p.auth]||{}):null
  const available=p.models?.length?p.models:isDyn?Object.keys(dynCatalog):models
  const loading=isDyn&&!available.length&&agyModelRequests.has(p.auth)
  const menu=$('model')
  const signature=JSON.stringify([loading,available])
  if(menu.dataset.list!==signature){
    menu.dataset.list=signature
    menu.replaceChildren(new Option(loading?'Modelle werden geladen …':'Standard',''),...available.map(m=>new Option(m,m)))
  }
  const value=choices.get(draftKey())?.model??p.model
  menu.value=available.includes(value)?value:''
  menu.disabled=busy||!available.length
  const level=$('effort')
  const fallbackLevels=isDyn?(dynCatalog[menu.value]??[]):(catalog[menu.value]??[])
  const levels=p.efforts?.[menu.value]?.length?p.efforts[menu.value]:fallbackLevels
  const active=menu.value===p.model?p.sessionEffort:null
  const label=active?'Denken: Sitzung ('+(effortNames[active]||active)+')':'Denken: Sitzung'
  const key=JSON.stringify([menu.value,levels,label])
  if(level.dataset.list!==key){
    level.dataset.list=key
    level.replaceChildren(new Option(menu.value?label:'Denken: Standard',''),
      ...levels.map(v=>new Option('Denken: '+(effortNames[v]||v),v)))
  }
  const effort=choices.get(draftKey())?.effort??p.effort
  level.value=levels.includes(effort)?effort:''
  level.disabled=busy||!levels.length
}
let account={state:'disconnected'}
const AUTH_OPTIONS=[
  {value:'chatgpt',agent:'codex',label:'Codex · ChatGPT-Abo',title:'Codex',subtitle:'ChatGPT-Abo'},
  {value:'api-key',agent:'codex',label:'Codex · OpenAI-API-Key',title:'Codex',subtitle:'OpenAI-API-Key'},
  {value:'google',agent:'antigravity',label:'Antigravity · Google-Abo',title:'Antigravity',subtitle:'Google-Abo'},
  {value:'gemini-api-key',agent:'antigravity',label:'Antigravity · Gemini-API-Key',title:'Antigravity',subtitle:'Gemini-API-Key'},
  {value:'mistral',agent:'vibe',label:'Mistral Vibe · Mistral-Abo',title:'Mistral Vibe',subtitle:'Mistral-Abo'},
  {value:'mistral-api-key',agent:'vibe',label:'Mistral Vibe · Mistral-API-Key',title:'Mistral Vibe',subtitle:'Mistral-API-Key'},
]
const AUTH_BY_VALUE=Object.fromEntries(AUTH_OPTIONS.map(o=>[o.value,o]))
let availableAuths=['chatgpt','google','mistral']
const pendingAuthSwitches=new Map()
let authSwitchSeq=0
function authLabel(auth){
  return AUTH_BY_VALUE[auth]?.label||auth||''
}
function authOptionsFor(currentAuth){
  const list=[...availableAuths]
  if(currentAuth&&!list.includes(currentAuth)&&AUTH_BY_VALUE[currentAuth])list.push(currentAuth)
  return list.map(v=>AUTH_BY_VALUE[v]).filter(Boolean)
}
function defaultAuthFor(p){
  if(p?.auth&&availableAuths.includes(p.auth))return p.auth
  return availableAuths[0]||'chatgpt'
}
function syncProjectAuthOptions(){
  const menu=$('method')
  if(!menu?.replaceChildren)return
  const prev=menu.value
  const options=authOptionsFor()
  menu.replaceChildren(...options.map(o=>new Option(o.label,o.value)))
  menu.value=options.some(o=>o.value===prev)?prev:(options[0]?.value||'chatgpt')
}
function setAvailableAuths(methods){
  const valid=(Array.isArray(methods)?methods:[]).filter(v=>Boolean(AUTH_BY_VALUE[v]))
  availableAuths=valid.length?valid:['chatgpt','google','mistral']
  syncProjectAuthOptions()
}
function resetAvailableAuths(){
  availableAuths=['chatgpt','google','mistral']
  pendingAuthSwitches.clear()
  syncProjectAuthOptions()
}
function shortAuthLabel(opt,options){
  const sameAgent=options.filter(o=>o.agent===opt.agent).length
  return sameAgent>1?opt.label:opt.title
}
function canEditChatAuth(p,chat){
  if(!p||!chat)return false
  if(chat.canChangeAuth!==undefined)return Boolean(chat.canChangeAuth)
  return !chat.progress
}
function renderChatAuth(p,chat,busy){
  const menu=$('chatAuth')
  if(!menu?.replaceChildren)return
  if(!p||!chat){menu.hidden=true;return}
  const currentAuth=chat.auth||p.auth
  const options=authOptionsFor(currentAuth)
  menu.hidden=!options.length
  const sig=JSON.stringify(options.map(o=>[o.value,shortAuthLabel(o,options)]))
  if(menu.dataset.list!==sig){
    menu.dataset.list=sig
    menu.replaceChildren(...options.map(o=>new Option(shortAuthLabel(o,options),o.value)))
  }
  menu.value=currentAuth
  menu.disabled=Boolean(busy)||!canEditChatAuth(p,chat)
}
let seq = 0, config, projects = [], current, files = false, secretsTab=false, scriptsTab=false, lastView = '', notifier = null, historyCache = null
let managedProjects=false, newChatSettings={defaultAuth:null,defaultModel:null,defaultEffort:null,routerAuth:null,routerModel:null,shareChatContext:false}, resolvedRouter=null
let composingNewChat=false, quickNewChat={projectId:'auto',auth:null,model:'',effort:'',permissionMode:'auto',routing:false,problem:''}
let quickNewChats=[], quickNewChatSeq=0
const recentRouteNotices=new Map()
let listRequest, accountRequest, viewRequests=new Map(), loadedView='', viewFailed=false
const slowLimit=500, runningRequests=new Set()
const errorLimit=100, errorGroupWindow=60000, loggedErrors=new WeakSet()
const routeNames={
  history:'Chatverlauf',usage:'Verbrauch','usage-prompt':'Anfragedetails',limits:'Kontingente','limits-history':'Kontingentverlauf',files:'Dateien',file:'Dateivorschau',
  images:'Bilder',secrets:'Secrets',scripts:'Skripte',cron:'Cron-Jobs','script-runs':'Skript-Läufe',account:'Kontostatus',google:'Google-Konto',mistral:'Mistral-Konto',
  models:'Modelle','model-options':'Modelloptionen',chats:'Chats',fork:'Chat forken',move:'Chat verschieben',route:'Projektauswahl',settings:'Einstellungen',answer:'Rückfrage beantworten',
  chat:'Chat-Auftrag',start:'VM starten',stop:'VM stoppen',download:'Download',push:'Benachrichtigungen',
  archive:'Archivieren',read:'Als gelesen markieren',later:'Für später vormerken','quota-resume':'Kontingent-Fortsetzung',permissions:'Freigaben',
  steer:'Steer',queue:'Queue',interrupt:'Auftrag stoppen',transcribe:'Transkribieren',
  title:'Titel generieren',search:'Suche'
}
let timings=[], timingsVersion=0, lastRenderedTimingsVersion=-1, errorLogs=[]
try{timings=JSON.parse(localStorage.getItem('slowRequests')||'[]').slice(0,100)}catch{}
try{errorLogs=JSON.parse(localStorage.getItem('errorLog')||'[]').slice(0,errorLimit)}catch{}
const duration=ms=>ms<1000?Math.round(ms)+' ms':(ms/1000).toFixed(1)+' s'
function cleanError(e){
  const text=String(e?.message??e??'').trim()
  return text
    .replace(/^Error invoking remote method [^:]+:\s*(?:[A-Za-z0-9_$.]*Error:\s*)?/,'')
    .replace(/^java\.io\.IOException:\s*/,'')
    ||'Unbekannter Fehler'
}
function extractStatus(message){
  const match=/\bHTTP (\d{3})\b/.exec(message)
  if(match)return Number(match[1])
  if(message.includes('Controller-Token ungültig'))return 401
  return null
}
function updateErrorTab(){
  const tab=$('errorsTabLabel')
  if(tab)tab.textContent=errorLogs.length?'Fehler ('+errorLogs.length+')':'Fehler'
}
function recordError({operation='Fehler',error:err,message,method='',url='',ms=null,context='',detail='',time=Date.now()}={}){
  if(err&&typeof err==='object'){
    if(loggedErrors.has(err))return
    loggedErrors.add(err)
  }
  const text=message||cleanError(err)
  const status=extractStatus(text)
  const item={
    operation,message:text,time,count:1,
    ...(status?{status}:{}),
    ...(method?{method}:{}),
    ...(url?{url}:{}),
    ...(Number.isFinite(ms)?{ms:Math.round(ms)}:{}),
    ...(context?{context}:{}),
    ...(detail?{detail}:{})
  }
  const sameIndex=errorLogs.findIndex((existing,i)=>
    i<5&&time-existing.time<=errorGroupWindow&&
    existing.operation===item.operation&&
    (existing.method||'')===(item.method||'')&&
    (existing.url||'')===(item.url||'')&&
    (existing.status||null)===(item.status||null)&&
    existing.message===item.message&&
    (existing.context||'')===(item.context||'')&&
    (existing.detail||'')===(item.detail||'')
  )
  if(sameIndex>=0){
    const [existing]=errorLogs.splice(sameIndex,1)
    existing.firstTime=existing.firstTime||existing.time
    existing.time=time
    existing.count=(existing.count||1)+1
    if(item.ms!=null)existing.ms=item.ms
    errorLogs.unshift(existing)
  }else{
    errorLogs.unshift(item)
    errorLogs=errorLogs.slice(0,errorLimit)
  }
  try{localStorage.setItem('errorLog',JSON.stringify(errorLogs))}catch{}
  console.error('Fehler',item.operation,item.message,item.url||'')
  updateErrorTab()
  showErrors()
}
function showErrors(){
  if(!$('connection')?.open||$('errors')?.hidden)return
  $('errorList').replaceChildren(...errorLogs.map(r=>{
    const row=el('div','','error-entry')
    row.append(el('strong',r.operation||'Fehler'),el('b',r.status?'HTTP '+r.status:'Fehler'),el('p',r.message||''))
    const meta=el('div','','error-meta')
    if(r.url)meta.append(el('code',(r.method?r.method+' ':'')+r.url))
    const parts=[]
    if(r.context)parts.push(r.context)
    if(Number.isFinite(r.ms))parts.push('Dauer: '+duration(r.ms))
    if(r.detail)parts.push(r.detail)
    if(parts.length)meta.append(el('span',parts.join(' · ')))
    if(r.url||parts.length)row.append(meta)
    const at=new Date(r.time)
    let when=at.toLocaleString('de-DE')
    if(r.count>1){
      const first=new Date(r.firstTime||r.time)
      const since=first.toDateString()===at.toDateString()?first.toLocaleTimeString('de-DE'):first.toLocaleString('de-DE')
      when+=' · '+r.count+'× (seit '+since+')'
    }
    const stampNode=el('time',when)
    stampNode.dateTime=at.toISOString()
    row.append(stampNode)
    return row
  }))
  $('noErrors').hidden=errorLogs.length>0
}
function recordTiming(entry){
  if(entry.ms<slowLimit)return
  timings.unshift(entry)
  timings=timings.slice(0,100)
  timingsVersion++
  try{localStorage.setItem('slowRequests',JSON.stringify(timings))}catch{}
  console.info('Langsame Anfrage',entry.operation,duration(entry.ms),entry.result)
  showDiagnostics(true)
}
function showDiagnostics(force=false){
  if(!$('connection').open||$('diagnostics').hidden)return
  if(!force&&!runningRequests.size&&lastRenderedTimingsVersion===timingsVersion)return
  lastRenderedTimingsVersion=timingsVersion
  const rows=[...Array.from(runningRequests,r=>({...r,ms:performance.now()-r.started,result:'Läuft'})),...timings]
  $('timings').replaceChildren(...rows.map(r=>{
    const row=el('div','','timing')
    row.append(el('strong',r.operation),el('b',duration(r.ms)),el('time',new Date(r.time).toLocaleString('de-DE')+' · '+r.result))
    return row
  }))
  $('noTimings').hidden=rows.length>0
}
$('clearTimings').onclick=()=>{timings=[];timingsVersion++;try{localStorage.removeItem('slowRequests')}catch{};showDiagnostics(true)}
$('clearErrors').onclick=()=>{errorLogs=[];try{localStorage.removeItem('errorLog')}catch{};updateErrorTab();showErrors()}
updateErrorTab()
window.addEventListener?.('error',e=>recordError({operation:'App-Fehler',error:e.error||e.message,detail:e.filename?e.filename+':'+e.lineno+':'+e.colno:''}))
window.addEventListener?.('unhandledrejection',e=>recordError({operation:'Unbehandelter Fehler',error:e.reason}))
setInterval(()=>{if(typeof document!=='undefined'&&document.hidden)return;updateLoading();showDiagnostics()},250)
window.receive = (id, result, failure) => {
  const callback = pending.get(id)
  pending.delete(id)
  if (callback) failure ? callback.reject(new Error(cleanError(failure))) : callback.resolve(result)
}
function transport(input) {
  if (window.desktop) return window.desktop.request(input).catch(e=>{throw new Error(cleanError(e))})
  return new Promise((resolve,reject) => {
    pending.set(++seq,{resolve,reject})
    window.Android.request(seq,JSON.stringify(input))
  })
}
function requestContext(route,queryString,body){
  if(route.length<2)return ''
  const proj=projects.find(p=>p.id===route[0])
  if(!proj)return ''
  const params=new URLSearchParams(queryString)
  const scopeParam=params.get('scope')
  const cid=body?.chatId||params.get('chatId')||(scopeParam&&scopeParam!=='all'?scopeParam:null)
  const endpoint=route.at(-1)
  const chat=cid?proj.chats?.find(c=>c.id===cid):
    ['history','chat','fork','steer','queue','interrupt','answer','archive','read','later','title'].includes(endpoint)?proj.chats?.find(c=>c.id==='main'):null
  return chat?'Projekt: '+proj.name+' · Chat: '+chat.name:'Projekt: '+proj.name
}
async function request(path='',body=null,download='',credentials=config,extra=null) {
  const [cleanPath,queryString='']=path.split('?')
  const route=cleanPath.split('/').filter(Boolean)
  const labelKey=(route[0]==='limits'&&route[1]==='history')?'limits-history':(route[1]==='images'?'images':route.at(-1))
  const method=(body||extra?.uploadImage)?'POST':'GET'
  const operation=method+' '+(routeNames[labelKey]||(body&&!route.length?'Projekt anlegen':'Projekte'))
  const fullPath='/projects'+path
  const url=(credentials?.url||'')+fullPath
  const entry={operation,time:Date.now(),started:performance.now()}
  const isTurnRequest=method==='POST'&&labelKey==='chat'
  if(!download&&!extra?.binaryDataUrl)runningRequests.add(entry)
  let result='OK'
  try{return await transport({...credentials,path:fullPath,body,download,...(extra||{})})}
  catch(e){
    result='Fehler'
    recordError({
      operation,error:e,method,url,
      ms:(download||extra?.binaryDataUrl)?null:performance.now()-entry.started,
      context:requestContext(route,queryString,body),
      detail:download?'Datei: '+download:''
    })
    throw e
  }
  finally{
    runningRequests.delete(entry)
    if(!download&&!extra?.binaryDataUrl&&(!isTurnRequest||result!=='OK'))recordTiming({operation,time:entry.time,ms:performance.now()-entry.started,result})
    showDiagnostics(true)
  }
}
if(window.Android){
  $('updates').hidden=false
  $('versionsTabLabel').textContent='Versionen & Updates'
  let available
  async function checkUpdate(){
    $('checkUpdate').disabled=true
    $('installUpdate').hidden=$('updateNotice').hidden=true
    $('updateStatus').textContent='Suche nach Updates …'
    try{
      const current=await transport({version:true})
      $('appVersion').textContent=current.name+' (Build '+current.code+')'
      const latest=await transport({checkUpdate:true})
      if(latest.code>current.code){
        available=latest.code
        const title='Update auf '+latest.name+' (Build '+available+')'
        $('updateNotice').textContent=title+' installieren'
        $('updateStatus').textContent=title+' verfügbar. Android fragt beim ersten Mal nach der Installation aus dieser Quelle.'
        $('installUpdate').hidden=$('updateNotice').hidden=false
      }else $('updateStatus').textContent='Die App ist aktuell.'
    }catch(e){$('updateStatus').textContent=e.message;if(typeof recordError==='function')recordError({operation:'Update-Prüfung',error:e})}
    finally{$('checkUpdate').disabled=false}
  }
  $('installUpdate').onclick=async()=>{
    if($('installUpdate').disabled)return
    $('checkUpdate').disabled=$('installUpdate').disabled=$('updateNotice').disabled=true
    $('updateStatus').textContent='Update wird geprüft und installiert …'
    try{
      await transport({installUpdate:available})
      $('installUpdate').hidden=$('updateNotice').hidden=true
      $('updateStatus').textContent='Update installiert. Bitte öffne die App erneut.'
    }catch(e){$('updateStatus').textContent=e.message;if(typeof recordError==='function')recordError({operation:'Update installieren',error:e})}
    finally{$('checkUpdate').disabled=$('installUpdate').disabled=$('updateNotice').disabled=false}
  }
  $('checkUpdate').onclick=checkUpdate
  $('updateNotice').onclick=()=>{
    if(!config)return
    openSettings('versions')
    $('installUpdate').click()
  }
  checkUpdate()
}else{
  $('appVersion').textContent=$('appVersion').dataset.version
}
function el(tag,text,cls='') {
  const n=document.createElement(tag)
  n.textContent=text
  n.className=cls
  return n
}
const project=()=>projects.find(p=>p.id===current)
$('backToList').onclick=()=>select()
const selectedChats=new Map()
const chatId=()=>selectedChats.get(current)||'main'
const draftKey=()=>composingNewChat?(quickNewChat?.key||'__new__'):current+'/'+chatId()
const expanded=new Set()
const selectedChat=()=>project()?.chats?.find(c=>c.id===chatId())
let chatProject, editingChat
const regeneratingTitles=new Set()
let creatingChat=false, forkingKey=''
async function forkChat(afterSeq,button){
  const p=project(), cid=chatId(), origin=typeof config==='undefined'?null:config
  if(!p||!cid||forkingKey||p.exclusive||actions.has(p.id))return
  const key=p.id+'/'+cid+'/'+afterSeq
  forkingKey=key
  if(button){
    button.disabled=true
    const label=button.querySelector?.('span')
    if(label)label.textContent='Forkt …'
  }
  try{
    const forked=await request('/'+p.id+'/fork',{chatId:cid,afterSeq})
    if(typeof config!=='undefined'&&config!==origin)return
    const target=projects.find(item=>item.id===p.id)
    if(target&&!target.chats.some(c=>c.id===forked.id))target.chats.push(forked)
    select(p.id,forked.id)
    $('prompt').focus?.()
  }catch(e){
    if(typeof config==='undefined'||config===origin)alert(e.message)
  }finally{
    if(forkingKey===key)forkingKey=''
    if(button&&button.isConnected!==false){
      button.disabled=false
      const label=button.querySelector?.('span')
      if(label)label.textContent='Fork'
    }
  }
}
async function newChat(id){
  const target=projects.find(p=>p.id===id)
  if(!target||creatingChat)return
  const origin=typeof config==='undefined'?null:config
  creatingChat=true
  try{
    const pref=typeof newChatSettings!=='undefined'?newChatSettings:null
    const configuredAuth=pref?.defaultAuth&&pref.defaultAuth!=='auto'&&(typeof availableAuths==='undefined'||availableAuths.includes(pref.defaultAuth))?pref.defaultAuth:null
    const auth=configuredAuth||(typeof defaultAuthFor==='function'?defaultAuthFor(target):(target.auth||'chatgpt'))
    const payload={auth}
    if(configuredAuth&&pref?.defaultModel){
      payload.model=pref.defaultModel
      if(pref.defaultEffort)payload.effort=pref.defaultEffort
    }
    const chat=await request('/'+id+'/chats',payload)
    if(typeof config!=='undefined'&&config!==origin)return
    if(!Number.isFinite(chat.createdAt))chat.createdAt=Date.now()/1000
    if(typeof localCreatedAt!=='undefined')localCreatedAt.set(id+'/'+chat.id,chat.createdAt)
    const latest=projects.find(item=>item.id===id)||target
    if(!latest.chats.some(c=>c.id===chat.id))latest.chats.push(chat)
    select(id,chat.id)
    if(typeof innerWidth==='undefined'||innerWidth>740)$('prompt').focus?.()
  }catch(e){
    if(typeof config==='undefined'||config===origin)alert(e.message)
  }finally{
    creatingChat=false
  }
}
async function setChatAuth(nextAuth){
  const p=project(), chat=selectedChat(), origin=typeof config==='undefined'?null:config
  const opt=typeof AUTH_BY_VALUE!=='undefined'?AUTH_BY_VALUE[nextAuth]:null
  if(!p||!chat||!opt||chat.auth===nextAuth)return
  if(typeof canEditChatAuth==='function'&&!canEditChatAuth(p,chat))return
  const pid=p.id, cid=chat.id, key=pid+'/'+cid
  const task=actions.get(key)||actions.get(pid)
  if(chat.progress||task||(p.exclusive??p.busy))return
  const prev={
    auth:chat.auth,agent:chat.agent,models:chat.models,efforts:chat.efforts,
    model:chat.model,effort:chat.effort,sessionEffort:chat.sessionEffort,
    projAuth:p.auth,projAgent:p.agent
  }
  const seqId=++authSwitchSeq
  pendingAuthSwitches.set(key,{auth:nextAuth,seq:seqId})
  chat.auth=nextAuth
  chat.agent=opt.agent
  chat.models=[]
  chat.efforts={}
  chat.model=null
  chat.effort=null
  chat.sessionEffort=null
  if(cid==='main'){p.auth=nextAuth;p.agent=opt.agent}
  choices.delete(key)
  modeChoices.delete(key)
  if((nextAuth==='google'||nextAuth==='gemini-api-key'||nextAuth==='mistral'||nextAuth==='mistral-api-key')&&typeof loadAntigravityModels==='function'){
    loadAntigravityModels(nextAuth)
  }
  render()
  try{
    const updated=await request('/'+pid+'/chats',{chatId:cid,auth:nextAuth})
    if(typeof config!=='undefined'&&config!==origin)return
    if(pendingAuthSwitches.get(key)?.seq!==seqId)return
    pendingAuthSwitches.delete(key)
    const latestProj=projects.find(item=>item.id===pid)
    const latestChat=latestProj?.chats?.find(c=>c.id===cid)
    if(latestChat){
      latestChat.auth=updated.auth||nextAuth
      latestChat.agent=updated.agent||opt.agent
      if(Array.isArray(updated.models))latestChat.models=updated.models
      if(updated.efforts&&typeof updated.efforts==='object')latestChat.efforts=updated.efforts
      if(updated.canChangeAuth!==undefined)latestChat.canChangeAuth=updated.canChangeAuth
      if(cid==='main'&&latestProj){latestProj.auth=latestChat.auth;latestProj.agent=latestChat.agent}
    }
    render()
  }catch(e){
    if(typeof config!=='undefined'&&config!==origin)return
    if(pendingAuthSwitches.get(key)?.seq!==seqId)return
    pendingAuthSwitches.delete(key)
    const latestProj=projects.find(item=>item.id===pid)
    const latestChat=latestProj?.chats?.find(c=>c.id===cid)
    if(latestChat){
      latestChat.auth=prev.auth
      latestChat.agent=prev.agent
      latestChat.models=prev.models
      latestChat.efforts=prev.efforts
      latestChat.model=prev.model
      latestChat.effort=prev.effort
      latestChat.sessionEffort=prev.sessionEffort
      if(cid==='main'&&latestProj){latestProj.auth=prev.projAuth;latestProj.agent=prev.projAgent}
    }
    alert(e.message)
    render()
    if(typeof refreshList==='function')refreshList()
  }
}
$('chatAuth').onchange=()=>{
  if(typeof composingNewChat!=='undefined'&&composingNewChat){
    const val=$('chatAuth').value
    quickNewChat.auth=val
    quickNewChat.model=''
    quickNewChat.effort=''
    choices.delete(draftKey())
    if((val==='google'||val==='gemini-api-key'||val==='mistral'||val==='mistral-api-key')&&typeof loadAntigravityModels==='function')loadAntigravityModels(val)
    render()
    return
  }
  setChatAuth($('chatAuth').value)
}
$('editChat').onclick=()=>{
  chatProject=current
  editingChat=chatId()
  $('chatName').value=selectedChat().name
  $('chatError').textContent=''
  $('chatDialog').showModal()
  $('chatName').select()
}
$('cancelChat').onclick=()=>$('chatDialog').close()
$('chatForm').onsubmit=async e=>{
  e.preventDefault()
  const id=chatProject, name=$('chatName').value.trim()
  if(!name||$('addChat').disabled)return
  $('addChat').disabled=true
  try{
    const chat=await request('/'+id+'/chats',{name,chatId:editingChat})
    const target=projects.find(item=>item.id===id)
    target.chats.find(c=>c.id===chat.id).name=chat.name
    $('chatDialog').close()
    render()
  }catch(e){$('chatError').textContent=e.message}
  finally{$('addChat').disabled=false}
}
$('regenTitle').onclick=async()=>{
  const id=current, cid=chatId(), chat=selectedChat(), origin=typeof config==='undefined'?null:config
  if(!id||!chat)return
  const key=id+'/'+cid
  if(regeneratingTitles.has(key))return
  regeneratingTitles.add(key)
  render()
  try{
    const updated=await request('/'+id+'/title',{chatId:cid})
    if(typeof config!=='undefined'&&config!==origin)return
    const target=projects.find(item=>item.id===id)?.chats?.find(c=>c.id===(updated?.id||cid))
    if(target&&updated?.name)target.name=updated.name
  }catch(e){
    if(typeof config==='undefined'||config===origin)alert(e.message)
  }finally{
    regeneratingTitles.delete(key)
    if(typeof config==='undefined'||config===origin)render()
  }
}
function select(id,cid) {
  window.cancelDictation?.()
  if(current||composingNewChat) setDraft(draftKey(),$('prompt').value)
  if(composingNewChat&&typeof pruneEmptyQuickNewChats==='function')pruneEmptyQuickNewChats(null)
  composingNewChat=false
  current=id
  if(id)expanded.add(id)
  if(cid)selectedChats.set(id,cid)
  $('prompt').value=drafts.get(draftKey())||''
  files=false
  secretsTab=false
  scriptsTab=false
  resetFileBrowser()
  resetView()
  const chat=id&&selectedChat()
  show._unread=!!chat&&!chat.progress&&!chat.quotaResume&&!chat.savedForLater&&isUnread(chat)
  $('login').hidden=true
  if(typeof notifier!=='undefined'&&notifier)notifier.activeChanged(id,id?chatId():null,Boolean(id))
  render()
  if(id&&historyCache){
    const mem=historyCache.getMemory(id,chatId())
    if(mem&&mem.events.length){
      show(mem.events,project(),mem.lastSeq<chat?.lastSeq)
      updateLoading()
    }
  }
  refresh()
  if(!id)loadOverviewLimits()
}
function renderQuestion(p){
  const form=$('questionForm'), q=selectedChat()?.progress?.question
  form.hidden=!q||q.chatId!==chatId()||files||secretsTab||scriptsTab
  if(!q){
    form.replaceChildren()
    delete form.dataset.id
    return
  }
  if(form.hidden||form.dataset.id===q.id)return
  form.dataset.id=q.id
  const agent=selectedChat()?.agent==='antigravity'?'Antigravity':selectedChat()?.agent==='vibe'?'Mistral Vibe':'Codex'
  if(q.secretRequest){
    renderSecretQuestion(form,p,q,agent)
    return
  }
  if(q.scriptRequest){
    renderScriptQuestion(form,p,q,agent)
    return
  }
  if(q.permission){
    renderPermissionQuestion(form,p,q,agent)
    return
  }
  form.replaceChildren(el('strong','Rückfrage von '+agent))
  const entries=Object.entries(q.fields)
  const controls=new Map()
  for(const [key,field] of entries){
    if(field._meta?.codex?.role==='user_note')continue
    const group=el('fieldset','')
    group.append(el('legend',field.title||key))
    const note=entries.find(([,f])=>f._meta?.codex?.questionId===key)
    const input=el('textarea','')
    input.rows=2
    input.maxLength=4096
    input.placeholder='Eigene Antwort'
    input.required=true
    if(field.oneOf?.length){
      input.hidden=input.disabled=true
      for(const option of field.oneOf){
        const own=note&&option.const==='None of the above'
        const label=el('label','')
        const radio=el('input','')
        radio.type='radio'
        radio.required=true
        radio.name='choice-'+controls.size
        radio.value=option.const
        const caption=el('span',own?'Eigene Antwort':option.title||option.const)
        if(!own&&option.description)caption.append(el('small',option.description))
        label.append(radio,caption)
        group.append(label)
        radio.onchange=()=>{
          input.hidden=input.disabled=!own
          if(own)input.focus()
        }
      }
    }
    if(note||!field.oneOf?.length)group.append(input)
    controls.set(key,{group,input,note})
    form.append(group)
  }
  const cancel=el('button',q.permission?'Ablehnen':'Überspringen'), submit=el('button',q.permission?'Freigabe bestätigen':'Antwort senden','primary')
  const warning=el('div','','questionError')
  warning.setAttribute('role','alert')
  cancel.type='button'
  form.append(warning,cancel,submit)
  async function respond(action){
    if(submit.disabled)return
    const content=Object.create(null)
    for(const [key,{group,input,note}] of controls){
      const choice=group.querySelector('input:checked')
      if(choice)content[key]=choice.value
      if(!input.disabled)content[note?.[0]??key]=input.value.trim()
    }
    cancel.disabled=submit.disabled=true
    try{
      await request('/'+p.id+'/answer',{id:q.id,chatId:q.chatId,action,content})
      refresh()
    }catch(e){
      warning.textContent=e.message
      cancel.disabled=submit.disabled=false
    }
  }
  cancel.onclick=()=>respond('cancel')
  form.onsubmit=e=>{e.preventDefault();respond('accept')}
}

let projectFilter=null
let groupMore=false
let readOpen=false
let collapsedReadQuery=''
function syncSearchButton(){
  const btn=$('toggleSearch')
  const filtered=!!$('chatSearch').value.trim()||$('showArchived').checked||Boolean($('showOlder')?.checked)
  btn.classList?.toggle('filtered',filtered)
}
function setSearchOpen(open){
  $('searchPanel').hidden=!open
  $('toggleSearch').setAttribute?.('aria-expanded',String(open))
  syncSearchButton()
  if(open)$('chatSearch').focus?.()
}
$('toggleSearch').onclick=()=>setSearchOpen($('searchPanel').hidden)
$('chatSearch').oninput=()=>{
  syncSearchButton()
  if(typeof scheduleMessageSearch==='function')scheduleMessageSearch()
  else renderTree()
}
$('chatSearch').onkeydown=e=>{
  if(e.key==='Enter'){
    if(typeof scheduleMessageSearch==='function')scheduleMessageSearch(true)
    return
  }
  if(e.key!=='Escape')return
  if($('chatSearch').value){
    $('chatSearch').value=''
    syncSearchButton()
    if(typeof scheduleMessageSearch==='function')scheduleMessageSearch()
    else renderTree()
  }else{
    setSearchOpen(false)
    $('toggleSearch').focus?.()
  }
}
if($('showOlder'))$('showOlder').onchange=()=>{syncSearchButton();renderTree()}
$('showArchived').onchange=()=>{syncSearchButton();renderTree()}
$('archiveChat').onclick=()=>toggleArchive(current,selectedChat(),$('archiveChat'))
async function toggleArchive(id,chat,control){
  if(!chat)return
  const origin=config
  const archived=!chat.archived
  control.disabled=true
  try{
    await request('/'+id+'/archive',{chatId:chat.id,archived})
    if(config!==origin)return
    const target=projects.find(p=>p.id===id)?.chats?.find(c=>c.id===chat.id)
    if(target)target.archived=archived
    if(archived&&current===id&&chatId()===chat.id)select()
    else render()
  }catch{render()}
  finally{control.disabled=false;refreshList()}
}
$('markRead').onclick=()=>setReplyStatus('read')
$('quotaResume').onclick=async()=>{
  const chat=selectedChat(), button=$('quotaResume')
  button.disabled=true
  try{
    await request('/'+current+'/quota-resume',{chatId:chat.id,lastSeq:chat.lastSeq,enabled:!chat.quotaResume})
  }catch(error){alert(error.message)}
  finally{button.disabled=false;refreshList()}
}
$('saveLater').onclick=()=>setReplyStatus('later')
async function setReplyStatus(action){
  const chat=selectedChat()
  if(!chat?.completedAt)return
  const body={chatId:chat.id,completedAt:chat.completedAt}
  if(action==='later')body.savedForLater=!chat.savedForLater
  $('markRead').disabled=$('saveLater').disabled=true
  try{
    await request('/'+current+'/'+action,body)
  }catch{render()}
  finally{
    await refreshList()
    $('markRead').disabled=$('saveLater').disabled=false
  }
}
function isUnread(c){
  return !!c?.completedAt&&c.readThrough!==c.completedAt
}
function isNewChat(c){
  return !c?.archived&&!c?.lastReplyAt&&!c?.completedAt&&!(c?.lastSeq>0)
}
function draftTextFor(key){
  const activeKey=(typeof composingNewChat!=='undefined'&&composingNewChat)
    ?(typeof draftKey==='function'?draftKey():(typeof quickNewChat!=='undefined'&&quickNewChat?.key||'__new__'))
    :(typeof current!=='undefined'&&current&&typeof chatId==='function'?current+'/'+chatId():null)
  if(activeKey&&key===activeKey){
    const input=typeof $==='function'?$('prompt'):null
    if(input&&typeof input.value==='string')return input.value
  }
  return typeof drafts!=='undefined'?(drafts.get(key)||''):''
}
function hasDraftImagesFor(key){
  return typeof draftImages!=='undefined'&&Boolean(draftImages.get(key)?.length)
}
function setDraft(key,text){
  if(!key||typeof drafts==='undefined')return
  if(text)drafts.set(key,text)
  else drafts.delete(key)
  if(typeof draftUpdatedAt==='undefined')return
  if(typeof text==='string'&&text.trim())draftUpdatedAt.set(key,Date.now()/1000)
  else if(!hasDraftImagesFor(key))draftUpdatedAt.delete(key)
}
function hasDraft(p,c){
  if(!p||!c)return false
  const key=p.id+'/'+c.id
  return Boolean(draftTextFor(key).trim())||hasDraftImagesFor(key)
}
function quotaTime(seconds,now=new Date()){
  if(!Number.isFinite(seconds)||seconds*1000<=now.getTime())return ''
  const date=new Date(seconds*1000)
  const day=date.toDateString()===now.toDateString()?'':date.toLocaleDateString('de-DE',{day:'2-digit',month:'2-digit'})+' '
  return day+date.toLocaleTimeString('de-DE',{hour:'2-digit',minute:'2-digit'})+' Uhr'
}
function chatRow(p,c){
  if(c.archived)return {p,c,rank:6,label:'Archiviert',draft:false,attention:false,active:false,draftAt:0}
  const key=p.id+'/'+c.id
  const progress=c.progress, active=Boolean(progress||actions.has(key))
  const waiting=!active&&c.quotaResume
  const unread=!active&&!waiting&&!c.savedForLater&&isUnread(c)
  const attention=Boolean(progress?.question||unread)
  const draft=hasDraft(p,c)
  const fresh=!active&&!waiting&&!attention&&!c.savedForLater&&isNewChat(c)
  const estimate=waiting&&quotaTime(c.quotaResetAt)
  const statusLabel=waiting?'Wartet auf Kontingent'+(estimate?' · ca. '+estimate:''):progress?.question?'Rückfrage offen':unread?(c.quotaFailure?'Nutzungslimit erreicht':'Ungelesen'):active?steps[progress?.step]||steps.sending:c.savedForLater?'Für später':''
  const rank=draft?0:fresh?1:attention?2:active?3:waiting?3.5:c.savedForLater?4:5
  const label=draft?(statusLabel?'Entwurf · '+statusLabel:'Entwurf'):fresh?'Neu':statusLabel
  const draftAt=draft&&typeof draftUpdatedAt!=='undefined'?(draftUpdatedAt.get(key)||0):0
  return {p,c,rank,label,draft,attention,active:active&&!progress?.question,draftAt}
}
function compareChats(a,b){
  return a.rank-b.rank
    || (b.draftAt??0)-(a.draftAt??0)
    || chatActivityAt(b.c,b.p?.id)-chatActivityAt(a.c,a.p?.id)
}
function chatActivityAt(c,pid){
  const local=pid&&c?.id&&typeof localCreatedAt!=='undefined'?(localCreatedAt.get(pid+'/'+c.id)||0):0
  return Math.max(c?.lastReplyAt||0,c?.completedAt||0,c?.createdAt||0,local)
}
function latestReply(project){
  const visible=(project.chats||[]).reduce((latest,c)=>Math.max(latest,chatActivityAt(c,project?.id)),0)
  return Math.max(visible,project?._latestActivity||0,project?.createdAt||0)
}
function projectDraftAt(project){
  let best=0
  for(const c of project?.chats||[]){
    if(c.archived||!hasDraft(project,c))continue
    const key=project.id+'/'+c.id
    best=Math.max(best,(typeof draftUpdatedAt!=='undefined'?draftUpdatedAt.get(key):0)||1)
  }
  return best
}
const OLD_CHAT_AGE=86400
function isOldReadChat(p,c,now=Date.now()/1000){
  if(!c||c.archived)return false
  if(chatRow(p,c).rank!==5)return false
  const activity=chatActivityAt(c,p?.id)
  return activity>0&&now-activity>OLD_CHAT_AGE
}
function chatButton({p,c,rank,label,attention,draft,quickDraft},match,query,showProject=false){
  const selected=quickDraft
    ?(typeof composingNewChat!=='undefined'&&composingNewChat&&typeof quickNewChat!=='undefined'&&quickNewChat?.id===quickDraft.id)
    :(p.id===current&&c.id===chatId())
  const button=el('button','',selected?'active':'')
  if(selected)button.setAttribute('aria-current','true')
  button.dataset.rank=rank
  button.append(el('span',c.name,'chat-name'))
  const metaText=quickDraft&&typeof quickNewChatMeta==='function'
    ?quickNewChatMeta(quickDraft,p,showProject)
    :(showProject?p.name+' · ':'')+agentDisplayName(c.agent)
  const meta=el('span',metaText,'meta')
  if(!quickDraft&&Number.isFinite(c.lastReplyAt)){
    meta.append(' · ')
    stamp(meta,c.lastReplyAt)
  }
  button.append(meta)
  if(match?.snippet){
    const snippet=el('span','','search-snippet')
    if(match.count>1)snippet.append(el('b',match.count+'×','search-count'),' ')
    const text=match.snippet
    const needle=(query||'').toLowerCase()
    const idx=needle?text.toLowerCase().indexOf(needle):-1
    if(idx>=0){
      if(idx>0)snippet.append(text.slice(0,idx))
      snippet.append(el('mark',text.slice(idx,idx+needle.length)))
      if(idx+needle.length<text.length)snippet.append(text.slice(idx+needle.length))
    }else{
      snippet.append(text)
    }
    button.append(snippet)
  }
  const badgeClass=attention?'waiting':draft?'draft':''
  if(label)button.append(el('time',label,badgeClass))
  button.onclick=quickDraft
    ?()=>openQuickNewChat({draftId:quickDraft.id})
    :()=>select(p.id,c.id)
  return button
}
function visibleProjects(projects,query,showArchived,messageMatches,showOlder=false,now=Date.now()/1000){
  const checkOld=typeof isOldReadChat==='function'
  const activityOf=typeof chatActivityAt==='function'?chatActivityAt:()=>0
  return projects.map(p=>{
    const allChats=p.chats||[{id:'main',name:'Hauptchat'}]
    let hiddenOlder=0, olderCount=0, latestActivity=0
    const chats=allChats.filter(c=>{
      if(!c.archived)latestActivity=Math.max(latestActivity,activityOf(c,p?.id))
      if(!showArchived&&c.archived)return false
      const matchesQuery=(p.name+' '+c.name).toLowerCase().includes(query)
        ||Boolean(query&&messageMatches?.has(p.id+'/'+c.id))
      if(!matchesQuery)return false
      if(!query&&checkOld&&isOldReadChat(p,c,now)){
        olderCount++
        if(!showOlder){hiddenOlder++;return false}
      }
      return true
    })
    return {...p,chats,hiddenOlder,olderCount,_latestActivity:latestActivity}
  }).filter(p=>!query||p.chats.length)
}
let searchState={query:'',matches:new Map(),loading:false,timer:null,seq:0}
function resetMessageSearch(){
  if(searchState.timer){clearTimeout(searchState.timer);searchState.timer=null}
  searchState.seq++
  searchState.query=''
  searchState.matches=new Map()
  searchState.loading=false
}
function scheduleMessageSearch(immediate=false){
  const raw=$('chatSearch').value.trim()
  const normalized=raw.toLowerCase()
  if(searchState.timer){clearTimeout(searchState.timer);searchState.timer=null}
  if(!normalized){
    resetMessageSearch()
    renderTree()
    return
  }
  if(!immediate&&searchState.query===normalized&&!searchState.loading)return
  const seq=++searchState.seq
  const origin=config
  const sameQuery=searchState.query===normalized
  searchState.query=normalized
  if(!sameQuery)searchState.matches=new Map()
  if(!origin){
    searchState.loading=false
    renderTree()
    return
  }
  searchState.loading=true
  renderTree()
  const run=async()=>{
    searchState.timer=null
    try{
      const res=await request('/search?q='+encodeURIComponent(raw))
      if(config!==origin||searchState.seq!==seq)return
      const map=new Map()
      for(const m of res?.matches||[]){
        if(m?.projectId&&m?.chatId)map.set(m.projectId+'/'+m.chatId,m)
      }
      searchState.matches=map
      searchState.loading=false
      renderTree()
    }catch{
      if(config!==origin||searchState.seq!==seq)return
      searchState.loading=false
      renderTree()
    }
  }
  if(immediate)run()
  else searchState.timer=setTimeout(run,200)
}
function setShowOlder(show){
  const box=$('showOlder')
  if(box)box.checked=show
  syncSearchButton()
  renderTree()
}
function olderToggleButton(hiddenOlder,olderCount,showOlder){
  if(!showOlder&&hiddenOlder>0){
    const label=hiddenOlder===1?'1 älteren Chat anzeigen':hiddenOlder+' ältere Chats anzeigen'
    const btn=el('button',label,'older-toggle')
    btn.type='button'
    btn.onclick=()=>setShowOlder(true)
    return btn
  }
  if(showOlder&&olderCount>0){
    const btn=el('button','Ältere Chats ausblenden','older-toggle')
    btn.type='button'
    btn.onclick=()=>setShowOlder(false)
    return btn
  }
  return null
}
function idleStart(){
  const panel=el('section','','idle-start')
  const check=el('div','','idle-check')
  check.setAttribute('aria-hidden','true')
  const actions=el('div','','idle-actions')
  for(const [id,label,cls] of [['newVoiceChat','Aufnehmen','primary'],['newProject','Neuer Chat','idle-text']]){
    const source=$(id)
    if(source.hidden)continue
    const button=el('button','',cls)
    button.type='button'
    button.append(source.querySelector('svg').cloneNode(true),el('span',label))
    button.onclick=()=>source.click()
    actions.append(button)
  }
  panel.append(check,el('h3','Alles erledigt'),el('p','Keine offenen Chats.'),actions)
  return panel
}
function shutdownClock(node){
  const elapsed=Math.max(0,Math.floor((performance.now()-Number(node.dataset.stopStart))/1000))
  node.textContent=Math.floor(elapsed/60)+':'+String(elapsed%60).padStart(2,'0')
}

function renderShutdown(container,items){
  if(!container)return
  container.hidden=!items.length
  const labels={
    check:'VM wird geprüft',prepare:'Sicherung wird vorbereitet',
    upload:'Archiv und Dateien werden übertragen',manifest:'Manifest wird gesichert',
    verify:'Sicherung wird geprüft',commit:'Sicherung wird registriert',remove:'VM wird gelöscht'
  }
  container.replaceChildren(...items.map(p=>{
    const {step,elapsed,percent}=p.shutdown
    const box=el('div','','shutdown-card')
    const clock=el('time')
    p.shutdown.localStart??=performance.now()-elapsed*1000
    clock.dataset.stopStart=String(p.shutdown.localStart)
    shutdownClock(clock)
    const title=el('strong',p.name+' · VM stoppt')
    const label=labels[step]||'Herunterfahren läuft'
    const detail=el('span',label+(Number.isFinite(percent)?' · '+percent+' %':''))
    const bar=el('progress')
    bar.max=100
    bar.setAttribute('aria-label',label)
    if(Number.isFinite(percent))bar.value=percent
    box.append(clock,title,detail,bar)
    return box
  }))
}

function setProjectFilter(id){
  if(id===projectFilter)return
  projectFilter=id
  readOpen=false
  collapsedReadQuery=''
  $('list').scrollTop=0
  renderTree()
  const selected=$('activeProjects').querySelector('[aria-pressed=true]')||$('allProjects')
  selected.focus({preventScroll:true})
  selected.scrollIntoView({block:'nearest',inline:'nearest'})
}
function renderProjectFilters(selected){
  $('projectFilters').hidden=!projects.length
  const active=projects.filter(p=>p.status==='running'||p.id===selected?.id)
  const extra=projects.length-active.length
  const strip=$('activeProjects')
  const count=selected?.chats?.filter(c=>!c.archived).length||0
  const signature=JSON.stringify([projectFilter,projects.map(p=>[p.id,p.name,p.status]),
    count,selected?.agent,selected?.exclusive,selected&&actions.has(selected.id)])
  if(strip.dataset.signature===signature)return
  strip.dataset.signature=signature
  $('allProjects').setAttribute('aria-pressed',String(!selected))
  $('allProjects').onclick=()=>setProjectFilter(null)
  const option=(p,inDialog)=>{
    const button=el('button','')
    button.append(el('i','',p.status),el('span',p.name))
    if(inDialog)button.append(el('span',vmLabel(p),'option-status'))
    button.title=p.name+' · '+vmLabel(p)
    button.setAttribute('aria-pressed',String(p.id===projectFilter))
    button.onclick=()=>{
      if(inDialog)$('projectPicker').close()
      setProjectFilter(p.id)
    }
    return button
  }
  strip.replaceChildren(...active.map(p=>option(p,false)))
  const more=$('moreProjects')
  more.hidden=!extra
  $('runningLegend').hidden=!active.some(p=>p.status==='running')
  more.textContent=active.length?'+'+extra:'Projekt wählen'
  more.setAttribute('aria-label',extra===1?'Ein weiteres Projekt anzeigen':extra+' weitere Projekte anzeigen')
  more.onclick=()=>$('projectPicker').showModal()
  $('projectOptions').replaceChildren(...projects.slice().sort((a,b)=>a.name.localeCompare(b.name,'de',{numeric:true})).map(p=>option(p,true)))
  $('filterCard').hidden=!selected
  if(!selected)return
  $('filterName').textContent=selected.name
  $('filterStatus').replaceChildren(el('i','',selected.status),vmLabel(selected))
  $('filterMeta').textContent=[count===1?'1 Chat':count+' Chats',selected.agent&&agentDisplayName(selected.agent)].filter(Boolean).join(' · ')
  $('projectNewChat').disabled=!!(selected.exclusive||actions.has(selected.id))
  $('projectNewChat').onclick=()=>newChat(selected.id)
  $('projectDetails').onclick=()=>openProjectInfo(selected.id)
}
function appendReadProjects(content,matches,renderChatButton){
  const byProject=new Map()
  for(const row of matches){
    if(!byProject.has(row.p))byProject.set(row.p,[])
    byProject.get(row.p).push(row)
  }
  const groups=[...byProject].sort(([a],[b])=>a.name.localeCompare(b.name,'de',{numeric:true}))
  for(const [p,chats] of groups){
    const header=el('div','','project-row')
    const open=expanded.has(p.id)
    const button=el('button','','project')
    button.setAttribute('aria-expanded',String(open))
    button.append(el('b','❯'),el('i','',p.status),el('span',p.name+' ('+chats.length+')'),el('small',vmLabel(p)))
    button.onclick=()=>{
      if(open)expanded.delete(p.id)
      else expanded.add(p.id)
      renderTree()
    }
    const info=el('button','Details','info')
    info.setAttribute('aria-label','Projektdetails für '+p.name)
    info.onclick=()=>openProjectInfo(p.id)
    header.append(button,info)
    content.append(header)
    if(open){
      const add=el('button','＋ Neuer Chat','add')
      add.disabled=!!(p.exclusive||actions.has(p.id))
      add.onclick=()=>newChat(p.id)
      content.append(...chats.map(renderChatButton),add)
    }
  }
}
const AUTO_PROJECT={id:'__new__',name:'Automatisch'}
function hasQuickDraftContent(draft){
  if(!draft?.key)return false
  return Boolean(draftTextFor(draft.key).trim())||hasDraftImagesFor(draft.key)
}
function isQuickDraftCustomized(draft){
  if(!draft?.defaults)return false
  const d=draft.defaults
  return draft.projectId!==d.projectId
    ||draft.auth!==d.auth
    ||(draft.model||'')!==(d.model||'')
    ||(draft.effort||'')!==(d.effort||'')
    ||(draft.permissionMode||'auto')!==(d.permissionMode||'auto')
}
function isQuickDraftMeaningful(draft){
  if(!draft)return false
  return Boolean(draft.routing||hasQuickDraftContent(draft)||isQuickDraftCustomized(draft))
}
function quickNewChatTitle(draft){
  const text=draftTextFor(draft.key).replace(/\s+/g,' ').trim()
  if(!text)return 'Neuer Chat'
  return text.length>56?text.slice(0,55)+'…':text
}
function quickNewChatMeta(draft,p,showProject=true){
  const proj=draft.projectId&&draft.projectId!=='auto'
    ?(projects.find(pr=>pr.id===draft.projectId)||(p&&p.id!=='__new__'?p:null))
    :null
  const imgCount=typeof draftImages!=='undefined'?(draftImages.get(draft.key)?.length||0):0
  const imgPart=imgCount?(imgCount===1?'1 Bild':imgCount+' Bilder'):''
  if(draft.auth==='auto'){
    if(showProject&&!proj)return ['Projekt & Modell automatisch',imgPart].filter(Boolean).join(' · ')
    return [showProject?proj.name:'','Modell automatisch',imgPart].filter(Boolean).join(' · ')
  }
  const agent=(typeof AUTH_BY_VALUE!=='undefined'&&AUTH_BY_VALUE[draft.auth]?.agent)||'codex'
  const projectPart=showProject?(proj?proj.name:'Projekt automatisch'):''
  return [projectPart,agentDisplayName(agent),draft.model||'',imgPart].filter(Boolean).join(' · ')
}
function quickNewChatRow(draft){
  const proj=draft.projectId&&draft.projectId!=='auto'
    ?projects.find(pr=>pr.id===draft.projectId)||null
    :null
  const p=proj||AUTO_PROJECT
  const hasContent=hasQuickDraftContent(draft)
  const active=Boolean(draft.routing)
  const rank=active?3:hasContent?0:1
  const label=active?(draft.projectId==='auto'||draft.auth==='auto'?'Passendes Projekt wird gewählt':'Chat wird erstellt'):hasContent?'Entwurf':'Neu'
  const draftAt=rank===0&&typeof draftUpdatedAt!=='undefined'?(draftUpdatedAt.get(draft.key)||draft.createdAt||0):0
  const agent=draft.auth==='auto'?'codex':((typeof AUTH_BY_VALUE!=='undefined'&&AUTH_BY_VALUE[draft.auth]?.agent)||'codex')
  const c={
    id:draft.id,
    name:quickNewChatTitle(draft),
    agent,
    createdAt:draft.createdAt||0,
    lastReplyAt:null,
    lastSeq:0
  }
  return {p,c,rank,label,draft:rank===0,attention:false,active,draftAt,quickDraft:draft}
}
function renderTree(){
  const stoppingProjects=projects.filter(p=>p.shutdown)
  renderShutdown($('shutdownList'),stoppingProjects.filter(p=>p.id!==current))
  renderShutdown($('shutdownChat'),stoppingProjects.filter(p=>p.id===current))
  refreshProjectInfo()
  const list=$('list'), summary=$('summary')
  const query=$('chatSearch').value.trim().toLowerCase(), showArchived=$('showArchived').checked, showOlder=Boolean($('showOlder')?.checked)
  const activeMatches=query&&searchState.query===query?searchState.matches:null
  const searching=Boolean(query&&searchState.query===query&&searchState.loading)
  const selected=projects.find(p=>p.id===projectFilter)
  if(!selected&&projectFilter!==null){
    projectFilter=null
    readOpen=false
  }
  renderProjectFilters(selected)
  if(query!==collapsedReadQuery)collapsedReadQuery=''
  const ordered=visibleProjects(selected?[selected]:projects,query,showArchived,activeMatches,showOlder)
  const groups=ordered.map(p=>p.chats
    .map(c=>chatRow(p,c)).sort(compareChats))
  const quickList=typeof quickNewChats!=='undefined'?quickNewChats:[]
  const activeQuickId=(typeof composingNewChat!=='undefined'&&composingNewChat&&typeof quickNewChat!=='undefined')?(quickNewChat?.id||null):null
  const quickRows=quickList
    .filter(draft=>{
      const isActive=activeQuickId!==null&&draft.id===activeQuickId
      if(!isActive&&!isQuickDraftMeaningful(draft))return false
      const proj=draft.projectId&&draft.projectId!=='auto'?projects.find(pr=>pr.id===draft.projectId)||null:null
      if(selected&&(!proj||proj.id!==selected.id))return false
      if(query){
        const title=quickNewChatTitle(draft)
        const text=draftTextFor(draft.key)
        const meta=quickNewChatMeta(draft,proj||AUTO_PROJECT,true)
        const hay=(title+' '+meta+' '+text+' '+(proj?.name||'Automatisch')).toLowerCase()
        if(!hay.includes(query))return false
      }
      return true
    })
    .map(quickNewChatRow)
  const matchFor=(p,c)=>activeMatches?.get(p.id+'/'+c.id)||null
  const signature=JSON.stringify([projectFilter,groupMore,$('newVoiceChat')?.hidden,query,showArchived,showOlder,searching,current,chatId(),activeQuickId,[...expanded],[...actions.keys()],
    quickRows.map(({p,c,rank,label,draft,active,quickDraft})=>[
      c.id,p.id,p.name,c.name,quickNewChatMeta(quickDraft,p,!selected),rank,label,draft,active,Boolean(quickDraft.routing)
    ]),
    ordered.map((p,i)=>[p.id,p.name,p.status,p.exclusive,p.hiddenOlder||0,p.olderCount||0,groups[i].map(({c,rank,label,draft,attention,active})=>{
      const m=matchFor(p,c)
      return [c.id,c.name,c.agent,c.lastReplyAt,rank,label,draft,attention,active,m?.count||0,m?.snippet||'']
    })])])
  if(list.dataset.signature===signature)return
  list.dataset.signature=signature
  summary.hidden=true
  summary.replaceChildren()
  if(query&&!ordered.length&&!quickRows.length){
    list.replaceChildren(el('p',searching?'Suche in Nachrichten …':'Keine Chats gefunden.'))
    return
  }
  const groupReadByProject=groupMore&&!selected&&!query
  const renderChatButton=row=>{
    const {p,c,quickDraft}=row
    const button=chatButton(row,quickDraft?null:matchFor(p,c),query,!selected&&!(row.rank===5&&groupReadByProject))
    if(quickDraft){
      if(quickDraft.routing)return button
      const wrapper=el('div','','fresh-chat')
      const remove=el('button','Entfernen')
      remove.type='button'
      remove.title='Entwurf verwerfen'
      remove.setAttribute('aria-label',c.name+' verwerfen')
      remove.onclick=()=>discardQuickNewChat(quickDraft.id)
      wrapper.append(button,remove)
      return wrapper
    }
    if(row.rank!==1)return button
    const wrapper=el('div','','fresh-chat')
    const remove=el('button','Entfernen')
    remove.title='Ins Archiv verschieben'
    remove.setAttribute('aria-label',p.name+' · '+c.name+' entfernen und archivieren')
    remove.onclick=()=>toggleArchive(p.id,c,remove)
    wrapper.append(button,remove)
    return wrapper
  }
  const rows=[...quickRows,...groups.flat()].sort(compareChats)
  const totalHiddenOlder=ordered.reduce((sum,p)=>sum+(p.hiddenOlder||0),0)
  const totalOlder=ordered.reduce((sum,p)=>sum+(p.olderCount||0),0)
  const specs=[
    {rank:0,title:'Entwürfe',cls:'draft'},
    {rank:1,title:'Neu'},
    {rank:2,title:'Aufmerksamkeit',cls:'waiting'},
    {rank:3,title:'Aktiv'},
    {rank:3.5,title:'Wartet auf Kontingent'},
    {rank:4,title:'Für später'},
    {rank:5,title:'Gelesene Chats'}
  ]
  if(showArchived)specs.push({rank:6,title:'Archiviert'})
  const idle=!query&&!showArchived&&rows.every(row=>row.rank===5)
  const sections=[]
  const openCount=rows.filter(row=>row.rank<5).length
  const openChats=el('div','','children open-chats')
  if(openCount){
    openChats.append(el('h3','Offene Chats'),el('span',String(openCount),'chat-count'))
    sections.push(openChats)
    // Keep status shortcuts for long lists without duplicating short ones.
    summary.hidden=openCount<=5
  }else if(idle){
    sections.push(selected?el('p','Keine offenen Chats in diesem Projekt.','project-empty'):idleStart())
  }
  for(const {rank,title,cls} of specs){
    if(idle&&rank!==5)continue
    const matches=rows.filter(row=>row.rank===rank)
    if(rank!==5&&!matches.length)continue
    const heading=matches.length+' · '+title
    if(rank===5){
      const section=el('div','','children')
      const older=query?null:olderToggleButton(totalHiddenOlder,totalOlder,showOlder)
      if(!matches.length&&!older)continue
      const toggle=el('button',title,'more-chats')
      toggle.append(el('span',String(matches.length||totalHiddenOlder)+(matches.length?'':' ältere'),'chat-count'))
      const content=el('div','')
      const update=()=>{
        const open=query?query!==collapsedReadQuery:readOpen
        toggle.setAttribute('aria-expanded',String(open))
        content.hidden=!open
        if(open&&!content.children.length){
          if(!selected&&!query&&matches.length){
            const views=el('div','','views')
            for(const [label,byProject] of [['Zuletzt aktiv',false],['Nach Projekt',true]]){
              const choice=el('button',label)
              choice.setAttribute('aria-pressed',String(byProject===groupMore))
              choice.onclick=()=>{groupMore=byProject;renderTree()}
              views.append(choice)
            }
            content.append(views)
          }
          if(groupReadByProject){
            appendReadProjects(content,matches,renderChatButton)
          }else content.append(...matches.map(renderChatButton))
          if(older)content.append(older)
        }
      }
      toggle.onclick=()=>{
        if(query)collapsedReadQuery=content.hidden?'':query
        else readOpen=!readOpen
        update()
      }
      update()
      section.append(toggle,content)
      sections.push(section)
      continue
    }
    if(rank===6){
      const section=el('div','','children')
      section.append(el('h3',heading),...matches.map(renderChatButton))
      sections.push(section)
      continue
    }
    const buttons=matches.map(renderChatButton)
    openChats.append(...buttons)
    const counts=new Map()
    for(const {p} of matches)counts.set(p,(counts.get(p)||0)+1)
    const jump=el('button',heading,cls||'')
    const parts=Array.from(counts,([p,n])=>n+' × '+p.name)
    const detail=parts.join(' · ')
    if(detail)jump.append(el('span',detail))
    jump.title=detail
    jump.onclick=()=>buttons[0].scrollIntoView({block:'start'})
    summary.append(jump)
  }
  list.replaceChildren(...sections)
}

function vmLabel(p){
  return ({running:'VM aktiv',starting:'VM startet',stopping:'VM stoppt',off:'VM aus',deleting:'Wird gelöscht'})[p.status]||p.status||'VM unbekannt'
}
function openProjectInfo(id){
  const dialog=$('projectInfo')
  dialog.dataset.pid=id
  dialog.showModal()
  refreshProjectInfo()
}
function refreshProjectInfo(){
  const dialog=$('projectInfo')
  if(!dialog.open)return
  const p=projects.find(item=>item.id===dialog.dataset.pid)
  if(!p)return dialog.close()
  $('infoName').textContent=p.name
  $('infoVm').textContent=vmLabel(p)
  $('infoModel').textContent=[p.agent,p.model].filter(Boolean).join(' · ')
  const chats=(p.chats||[]).filter(c=>!c.archived).map(c=>chatRow(p,c)).sort(compareChats)
  $('infoChats').replaceChildren(...chats.map(row=>{
    const button=el('button',row.c.name)
    if(row.label)button.append(el('small',row.label))
    button.onclick=()=>{dialog.close();select(id,row.c.id)}
    return button
  }))
  if(!chats.length)$('infoChats').textContent='Keine Chats außerhalb des Archivs.'
}

const DEFAULT_PLACEHOLDER='Aufgabe eingeben …'
function activeSuggestion(){
  const p=project(), chat=selectedChat()
  if(!p||!chat)return ''
  const task=actions.get(draftKey())||actions.get(current)
  const busy=!!(chat.progress||task||(p.exclusive??p.busy))
  if(busy||p.status==='deleting')return ''
  return typeof chat.suggestion==='string'?chat.suggestion.trim():''
}
function updateTurnActions(){
  const input=$('prompt')
  const hasInput=!!input.value.trim()||(typeof currentDraftImages==='function'&&currentDraftImages().length>0)
  const running=!$('turnActions').hidden
  const suggestion=!running?activeSuggestion():''
  const showSuggestion=!hasInput&&!!suggestion
  input.placeholder=showSuggestion?suggestion:DEFAULT_PLACEHOLDER
  input.classList?.toggle('has-suggestion',showSuggestion)
  const visibleText=hasInput?input.value:(showSuggestion?suggestion:'')
  if(input.clientWidth>0&&visibleText){
    const cols=Math.max(16,Math.floor((input.clientWidth-12)/8.5))
    const lines=visibleText.split('\n').reduce((n,line)=>n+Math.max(1,Math.ceil(line.length/cols)),0)
    input.rows=Math.min(4,Math.max(2,lines))
  }else if('rows' in input){
    input.rows=2
  }
  $('interrupt').hidden=hasInput
  $('queue').hidden=$('steer').hidden=!hasInput
  const accept=$('acceptSuggestion')
  if(accept){
    accept.hidden=!showSuggestion
    accept.title=suggestion?'Vorschlag übernehmen (Enter): '+suggestion:'Vorschlag übernehmen (Enter)'
  }
  $('send').hidden=running||!hasInput
}
function acceptSuggestion(){
  const suggestion=activeSuggestion()
  if(!suggestion)return
  const input=$('prompt')
  input.value=suggestion
  if(current){
    if(typeof setDraft==='function')setDraft(draftKey(),suggestion)
    else drafts.set(draftKey(),suggestion)
  }
  updateTurnActions()
  if(typeof renderTree==='function')renderTree()
  input.focus?.()
  input.setSelectionRange?.(suggestion.length,suggestion.length)
}
$('acceptSuggestion').onclick=acceptSuggestion
$('prompt').oninput=()=>{
  if(current||composingNewChat){
    if(typeof setDraft==='function')setDraft(draftKey(),$('prompt').value)
    else if($('prompt').value)drafts.set(draftKey(),$('prompt').value)
    else drafts.delete(draftKey())
  }
  updateTurnActions()
  if(typeof syncQuickNewChatDiscard==='function')syncQuickNewChatDiscard()
  if(typeof renderTree==='function')renderTree()
}

function renderChatActions(chat,hidden){
  const bar=$('replyStatus'), buttons=$('chatActions')
  const notice=$('quotaNotice')
  notice.hidden=hidden||!chat?.lastSeq||chat.archived||!chat.canQuotaResume
  if(!notice.hidden){
    const waiting=!!chat.quotaResume, estimate=quotaTime(chat.quotaResetAt)
    $('quotaTitle').textContent=waiting?'Wartet auf Kontingent':'Nutzungslimit erreicht'
    $('quotaForecast').textContent=estimate
      ?(waiting?'Fortsetzung':'Reset')+' voraussichtlich '+estimate
      :'Kontingentprüfung alle 15 Minuten'
    const button=$('quotaResume')
    button.className=waiting?'':'primary'
    button.textContent=waiting?'Abbrechen':'Automatisch fortsetzen'
    button.setAttribute('aria-label',waiting?'Automatische Fortsetzung abbrechen':'Bei freiem Kontingent automatisch fortsetzen')
  }
  const below=!hidden&&!chat?.quotaResume&&(isUnread(chat)||chat.savedForLater)
  bar.hidden=!below
  buttons.hidden=hidden
  if(hidden)return
  if(below&&buttons.parentNode!==bar)bar.append(buttons)
  if(!below&&buttons.parentNode===bar)($('regenTitle')||$('editChat')).after(buttons)
  $('saveLater').hidden=!chat.completedAt
  $('saveLater').setAttribute('aria-pressed',String(!!chat.savedForLater))
  $('archiveArrow').setAttribute('transform',chat.archived?'rotate(180 12 14.5)':'rotate(0)')
  for(const [button,label] of [
    [$('saveLater'),chat.savedForLater?'Vormerkung aufheben':'Für später vormerken'],
    [$('archiveChat'),chat.archived?'Wiederherstellen':'Archivieren']
  ]){
    button.title=label
    button.setAttribute('aria-label',label)
    button.querySelector('span').textContent=label
  }
}

function render(){
  const p=project(), chat=selectedChat(), progress=chat?.progress
  document.body.classList.toggle('overview',!p&&!composingNewChat)
  const anchor=(p||composingNewChat)?$('feed'):$('list')
  for(const id of ['warning','login']){
    if($(id).parentNode!==anchor.parentNode)anchor.before($(id))
  }
  renderTree()
  if(typeof renderShareTarget==='function')renderShareTarget()
  if(typeof renderAttachments==='function')renderAttachments()
  $('sessionRecovery').hidden=true
  if($('sections').open)syncChatOverview(p,chat)
  if(composingNewChat&&!p){
    renderQuickNewChat()
    return
  }
  const inChat=!files&&!secretsTab&&!scriptsTab
  const readingView=inChat&&chat?current+'/'+chat.id:''
  if($('feed').dataset.readingView!==readingView)$('feed').dataset.readingView=readingView
  const vmStatus=p&&actions.has('stop:'+p.id)?'stopping':p&&actions.has('start:'+p.id)?'starting':p?.status
  $('status').classList.toggle('stopping',vmStatus==='stopping'||vmStatus==='starting')
  $('status').classList.toggle('active',vmStatus==='running')
  renderChatActions(chat,!inChat||!chat||!!progress||actions.has(draftKey()))
  $('editChat').hidden=!chat||!inChat
  const regen=$('regenTitle')
  if(regen){
    const regenKey=current&&chat?current+'/'+chat.id:''
    const regenBusy=!!regenKey&&regeneratingTitles.has(regenKey)
    const emptyChat=!!chat&&chat.lastSeq===0&&!chat.lastReplyAt
    regen.hidden=!chat||!inChat
    regen.disabled=regenBusy||emptyChat
    regen.classList?.toggle('spinning',regenBusy)
    regen.title=regenBusy?'Titel wird generiert …':emptyChat?'Erst nach der ersten Nachricht verfügbar':'Titel neu generieren'
  }
  const moveBtn=$('moveChat')
  if(moveBtn){
    const canShowMove=Boolean(p&&chat&&inChat&&chat.id!=='main'&&projects.length>1)
    const task=actions.get(draftKey())
    const moveBusy=Boolean(actions.has(current)||(p?.exclusive??p?.busy)||
      (!task?.quickStart&&(progress||task||chat?.canMoveProject===false)))
    moveBtn.hidden=!canShowMove
    moveBtn.disabled=moveBusy
  }
  $('title').textContent=p&&inChat&&chat?chat.name:p?.name||'Status'
  $('title').disabled=$('toggle').hidden=!p
  $('feed').dataset.agent=chat?.agent||p?.agent||'codex'
  $('feed').classList.toggle('files-mode',!!p&&files)
  renderQuestion(p)
  const statusLabel=({off:'Aus',running:'Aktiv',starting:'Startet',stopping:'Fährt herunter',deleting:'Löschen ausstehend'})[vmStatus]||''
  const projectName=p&&inChat&&chat?p.name:''
  $('status').textContent=[statusLabel,projectName].filter(Boolean).join(' · ')
  $('status').title=projectName
  const showInput=p&&inChat&&$('questionForm').hidden
  $('composer').hidden=!showInput||renderSessionRecovery(draftKey())
  $('warning').textContent=p?.idle_error?'Automatischer Stopp fehlgeschlagen. Die VM kann weiter Kosten verursachen. Erneuter Versuch folgt.':account.state==='error'?'ChatGPT-Anmeldung prüfen und erneut verbinden.':''
  if(p?.idle_error&&p.status==='running'&&p.vm){
    const discard=el('button','VM ohne Sicherung löschen')
    discard.disabled=p.exclusive||actions.has('stop:'+p.id)||actions.has(p.id)
    discard.onclick=()=>{
      if(project()?.id===p.id&&confirm('VM '+p.vm+' für „'+p.name+'“ bei Hetzner endgültig löschen? Es werden keine Daten übertragen. Alle Änderungen seit der letzten Sicherung gehen verloren.')){
        action('stop',{discardVm:p.vm})
      }
    }
    $('warning').append(' ',discard)
  }
  $('warning').hidden=!$('warning').textContent
  $('account').textContent=account.state==='connected'?'ChatGPT abmelden':account.state==='pending'?'Anmeldung läuft …':account.state==='checking'?'Kontostatus wird geprüft …':'ChatGPT anmelden'
  $('account').disabled=account.state==='pending'||account.state==='checking'||!!accountRequest?.manual
  $('accountStatus').textContent=({connected:'Angemeldet',pending:'Anmeldung läuft …',checking:'Kontostatus wird geprüft …',error:'Anmeldung fehlgeschlagen',disconnected:'Nicht angemeldet'})[account.state]||''
  $('login').hidden=!account.code
  $('code').textContent=account.code||''
  if(!p){
    if(projects.length){
      $('feed').replaceChildren(empty('Neuer Chat','Starte oben über ＋ einen neuen Chat oder wähle links ein Projekt aus.',false))
    }else if(managedProjects){
      $('feed').replaceChildren(empty('Keine Projekte konfiguriert','Projekte werden deklarativ über Nix verwaltet.',false))
    }else{
      $('feed').replaceChildren(empty('Dein erstes Projekt','Lege ein Projekt an, um mit dem Agenten zu arbeiten.',true))
    }
    return
  }
  const auth=chat?.auth||p.auth
  const task=actions.get(draftKey())||actions.get(current)
  const busy=!!(progress||task||(p.exclusive??p.busy))
  $('toggle').textContent=vmStatus==='starting'?'VM startet …':vmStatus==='stopping'?'VM fährt herunter …':p.status==='off'?'VM starten':p.status==='running'?'Sichern & stoppen':'Stoppen'
  $('turnActions').hidden=!progress?.controllable||progress.interrupt==='stop'
  renderWaiting(progress)
  $('send').disabled=busy||p.status==='deleting'||(auth==='chatgpt'&&account.state==='checking')
  updateTurnActions()
  window.updateSpeechActions?.()
  $('toggle').disabled=p.busy||actions.has('stop:'+current)||actions.has('start:'+current)||p.chats?.some(c=>actions.has(current+'/'+c.id))
  if(isDynamicCatalogAuth(auth))loadAntigravityModels(auth)
  renderChatAuth(p,chat,busy)
  renderModels({...p,...(chat||{})},busy)
  if(typeof renderContextUsage==='function')renderContextUsage(chat)
  const viewProgress=progress||((p.exclusive||p.status==='starting'&&!p.chats?.some(c=>c.progress))?p.progress:null)
  $('progress').hidden=!(viewProgress||task?.prompt)
  renderProgressStep($('step'),viewProgress)
  if(typeof renderProgressSteps==='function'&&$('progressSteps'))renderProgressSteps($('progressSteps'),viewProgress,draftKey())
  tick()
  $('hint').textContent=busy?(task?.label||(viewProgress?'':'Auftrag läuft …')):
    vmStatus==='starting'?'Nachrichten werden nach dem Start ausgeführt.':
    vmStatus==='stopping'?'Neue Nachrichten starten die VM nach dem Herunterfahren erneut.':
    p.status==='off'?'Senden startet eine kostenpflichtige VM.':
    'Automatischer Stopp nach '+(p.idle_minutes||30)+' Min. ohne Aktivität.'
  const mode=$('permissionMode')
  mode.hidden=!usesPermissionModes(auth)
  mode.disabled=busy
  if(!mode.hidden){
    mode.value=modeChoices.get(draftKey())||chat?.permissionMode||'auto'
    const applied=chat?.activeMode
    mode.options[0].text=mode.value==='auto'&&chat?.permissionMode==='auto'&&applied&&!['auto','smart-approve','bypass','auto-approve'].includes(applied)
      ?'Auto → '+(applied==='accept-edits'?'Änderungen erlauben':'Nachfragen'):'Auto (mit Prüfung)'
  }
  if(!busy && auth==='chatgpt' && account.state!=='connected'){
    $('hint').textContent='Vor dem ersten Auftrag ChatGPT anmelden. Die Nachricht bleibt als Entwurf erhalten.'
  }
  if(inChat&&chat){
    const emptyNode=$('feed').querySelector?.('.empty[data-empty-chat]')
    if(emptyNode)updateEmptyAuthPicker(emptyNode,p,chat,busy)
  }
}
let editingQueued=null
function enterSubmits(){
  return !window.Android && (Boolean(window.desktop) || innerWidth>740)
}

const busyQueued=new Set()
function queueIcon(kind){
  if(typeof document==='undefined'||!document.createElementNS)return null
  const ns='http://www.w3.org/2000/svg'
  const svg=document.createElementNS(ns,'svg')
  svg.setAttribute('aria-hidden','true')
  svg.setAttribute('viewBox','0 0 24 24')
  const p=document.createElementNS(ns,'path')
  p.setAttribute('d',kind==='steer'
    ?'M5 20v-6a6 6 0 0 1 6-6h9m-5-5 5 5-5 5'
    :kind==='edit'
      ?'M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z'
      :'M3 6h18M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2m2 0v14a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V6m4 5v6m4-6v6')
  svg.append(p)
  return svg
}
function normalizedQueuedItems(progress){
  if(Array.isArray(progress?.queuedItems)){
    return progress.queuedItems.map(item=>({
      id:item.id,
      text:typeof item.text==='string'?item.text:'',
      label:typeof item.label==='string'?item.label:(item.text||''),
      images:Array.isArray(item.images)?item.images:[]
    }))
  }
  return (progress?.queued||[]).map((label,i)=>({id:null,text:label,label,images:[],readonly:true,fallbackIndex:i}))
}
async function mutateQueuedItem(item,action,extra=null){
  const pid=current, cid=chatId(), key=draftKey()
  if(!pid||!item?.id)return
  const busyKey=key+':'+item.id
  if(busyQueued.has(busyKey))return
  busyQueued.add(busyKey)
  render()
  try{
    const res=await request('/'+pid+'/queue',{chatId:cid,action,id:item.id,...(extra||{})})
    if(editingQueued&&editingQueued.key===key&&editingQueued.id===item.id)editingQueued=null
    const chat=projects.find(p=>p.id===pid)?.chats?.find(c=>c.id===cid)
    if(chat?.progress){
      if(Array.isArray(res?.queued))chat.progress.queued=res.queued
      if(Array.isArray(res?.queuedItems))chat.progress.queuedItems=res.queuedItems
      if(action==='steer')chat.progress.interrupt='steer'
    }
  }catch{
    if(editingQueued&&editingQueued.key===key&&editingQueued.id===item.id&&action!=='edit')editingQueued=null
  }finally{
    busyQueued.delete(busyKey)
    render()
    refresh()
  }
}
function renderWaiting(progress){
  const box=$('waiting')
  if(!box)return
  const key=current?draftKey():''
  const controllable=Boolean(progress?.controllable&&progress.interrupt!=='stop')
  const items=normalizedQueuedItems(progress)
  if(editingQueued&&(editingQueued.key!==key||!controllable||!items.some(it=>it.id&&it.id===editingQueued.id))){
    editingQueued=null
  }
  const editingId=editingQueued?.id||null
  const busyIds=items.filter(it=>it.id&&busyQueued.has(key+':'+it.id)).map(it=>it.id)
  const sig=JSON.stringify([
    key,
    controllable,
    editingId,
    busyIds,
    items.map(it=>[it.id,it.label,it.text,it.images.length,Boolean(it.readonly)])
  ])
  if(box.dataset?.sig===sig)return
  if(box.dataset)box.dataset.sig=sig
  if(!items.length){
    box.replaceChildren?.()
    return
  }
  const activeEl=typeof document!=='undefined'?document.activeElement:null
  const prevEdit=activeEl?.classList?.contains?.('queued-edit-input')?activeEl:null
  const preserveFocus=Boolean(prevEdit&&editingId&&prevEdit.dataset?.queueId===editingId)
  const selStart=preserveFocus?prevEdit.selectionStart:null
  const selEnd=preserveFocus?prevEdit.selectionEnd:null
  let focusInput=null
  const rows=items.map((item,i)=>{
    const row=el('div','','queued-item')
    if(item.id&&row.dataset)row.dataset.queueId=item.id
    const isBusy=Boolean(item.id&&busyQueued.has(key+':'+item.id))
    const canAct=controllable&&!item.readonly&&Boolean(item.id)
    if(canAct&&editingId===item.id){
      row.classList?.add('editing')
      const editor=el('div','','queued-edit')
      const input=el('textarea','','queued-edit-input')
      if(input.dataset)input.dataset.queueId=item.id
      input.rows=Math.min(5,Math.max(2,(editingQueued.draft||'').split('\n').length))
      input.value=editingQueued.draft
      input.disabled=isBusy
      input.setAttribute?.('aria-label','Eingereihte Nachricht bearbeiten')
      const saveBtn=el('button','Speichern','primary queued-save')
      saveBtn.type='button'
      const canSave=()=>Boolean(input.value.trim()||item.images.length)
      saveBtn.disabled=isBusy||!canSave()
      const cancelBtn=el('button','Abbrechen','queued-cancel')
      cancelBtn.type='button'
      cancelBtn.disabled=isBusy
      const save=()=>{
        const nextText=input.value.trim()
        if(!nextText&&!item.images.length)return input.focus?.()
        mutateQueuedItem(item,'edit',{prompt:nextText})
      }
      input.oninput=()=>{
        if(editingQueued&&editingQueued.id===item.id)editingQueued.draft=input.value
        input.rows=Math.min(5,Math.max(2,input.value.split('\n').length))
        saveBtn.disabled=isBusy||!canSave()
      }
      input.onkeydown=e=>{
        if(e.key==='Escape'){
          e.preventDefault()
          e.stopPropagation?.()
          editingQueued=null
          renderWaiting(selectedChat()?.progress)
          return
        }
        if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&enterSubmits()){
          e.preventDefault()
          e.stopPropagation?.()
          save()
        }
      }
      saveBtn.onclick=save
      cancelBtn.onclick=()=>{
        editingQueued=null
        renderWaiting(selectedChat()?.progress)
      }
      const controls=el('div','','queued-edit-actions')
      if(item.images.length){
        const tag=item.images.length===1?'1 Bild bleibt angehängt':item.images.length+' Bilder bleiben angehängt'
        controls.append(el('span',tag,'queued-edit-note'))
      }
      controls.append(cancelBtn,saveBtn)
      editor.append(input,controls)
      row.append(el('span',(i+1)+'.','queued-index'),editor)
      focusInput=input
      return row
    }
    const textSpan=el('span',item.label,'queued-text')
    row.append(el('span',(i+1)+'.','queued-index'),textSpan)
    if(canAct){
      const actBar=el('div','','queued-actions')
      const makeBtn=(kind,label,title,cls,onClick)=>{
        const btn=el('button','','queued-btn '+cls)
        btn.type='button'
        btn.disabled=isBusy
        btn.title=title
        btn.setAttribute?.('aria-label',label)
        const icon=queueIcon(kind)
        if(icon)btn.append(icon)
        else btn.textContent=label
        btn.onclick=onClick
        return btn
      }
      actBar.append(
        makeBtn('steer','Direkt abschicken (Steer)','Direkt abschicken (Steer) – Antwort unterbrechen und sofort senden','queued-steer',()=>mutateQueuedItem(item,'steer')),
        makeBtn('edit','Editieren','Eingereihte Nachricht bearbeiten','queued-edit-btn',()=>{
          editingQueued={key,id:item.id,draft:item.text,focus:true}
          renderWaiting(selectedChat()?.progress)
        }),
        makeBtn('delete','Löschen','Aus Warteschlange löschen','queued-delete',()=>mutateQueuedItem(item,'delete'))
      )
      row.append(actBar)
    }
    return row
  })
  box.replaceChildren?.(...rows)
  if(focusInput){
    if(editingQueued?.focus){
      editingQueued.focus=false
      focusInput.focus?.()
      const end=focusInput.value.length
      focusInput.setSelectionRange?.(end,end)
    }else if(preserveFocus){
      focusInput.focus?.()
      if(selStart!=null&&selEnd!=null)focusInput.setSelectionRange?.(selStart,selEnd)
    }
  }
}
function updateEmptyAuthPicker(node,p,chat,busy){
  const section=node.querySelector?.('.chat-auth-section')
  const picker=node.querySelector?.('.chat-auth-picker')
  if(!section||!picker)return
  if(!canEditChatAuth(p,chat)){
    section.hidden=true
    return
  }
  const currentAuth=chat.auth||p.auth
  const options=authOptionsFor(currentAuth)
  section.hidden=!options.length
  const sig=JSON.stringify([currentAuth,Boolean(busy),options.map(o=>o.value)])
  if(picker.dataset.sig===sig)return
  picker.dataset.sig=sig
  picker.replaceChildren(...options.map(opt=>{
    const btn=el('button','','chat-auth-option')
    btn.type='button'
    btn.disabled=Boolean(busy)
    btn.setAttribute('aria-pressed',String(opt.value===currentAuth))
    btn.append(el('strong',opt.title),el('span',opt.subtitle))
    btn.onclick=()=>setChatAuth(opt.value)
    return btn
  }))
}
function attachEmptyAuthPicker(node,p){
  const chat=selectedChat()
  if(!node||!p||!chat)return
  node.dataset.emptyChat='1'
  const section=el('div','','chat-auth-section')
  section.hidden=true
  const picker=el('div','','chat-auth-picker')
  picker.setAttribute('role','group')
  picker.setAttribute('aria-label','Agent und Zugang')
  section.append(el('div','Agent und Zugang','chat-auth-label'),picker)
  node.append(section)
  const task=actions.get(draftKey())||actions.get(p.id)
  const busy=!!(chat.progress||task||(p.exclusive??p.busy))
  updateEmptyAuthPicker(node,p,chat,busy)
}
function empty(title,description,create=false){
  const n=el('div','','empty')
  n.append(el('b','›_','logo'),el('h1',title),el('p',description))
  if(create) {
    const b=el('button','Projekt anlegen','primary')
    b.onclick=()=>typeof openCreateProjectDialog==='function'?openCreateProjectDialog():$('newProject').click()
    n.append(b)
  }
  return n
}
function messageTime(seconds,now=new Date(),endSeconds){
  const date=new Date(seconds*1000)
  const end=Number.isFinite(endSeconds)?new Date(endSeconds*1000):null
  if(!end){
    const minutes=Math.floor((now-date)/60000)
    if(minutes<1)return 'jetzt'
    if(minutes<60)return minutes===1?'vor 1 Minute':'vor '+minutes+' Minuten'
  }
  const day=d=>Date.UTC(d.getFullYear(),d.getMonth(),d.getDate())
  if(!messageTime._fmtClock&&typeof Intl!=='undefined'&&Intl.DateTimeFormat){
    messageTime._fmtClock=new Intl.DateTimeFormat('de-DE',{hour:'2-digit',minute:'2-digit'})
    messageTime._fmtWeekday=new Intl.DateTimeFormat('de-DE',{weekday:'long'})
    messageTime._fmtShortDate=new Intl.DateTimeFormat('de-DE',{dateStyle:'short'})
    messageTime._fmtFull=new Intl.DateTimeFormat('de-DE',{dateStyle:'short',timeStyle:'medium'})
  }
  const clock=d=>messageTime._fmtClock?messageTime._fmtClock.format(d):d.toLocaleTimeString('de-DE',{hour:'2-digit',minute:'2-digit'})
  const crossesDay=end&&day(date)!==day(end)
  function dayPrefix(d){
    const days=(day(now)-day(d))/86400000
    if(!days)return crossesDay?'heute, ':''
    const name=days<7
      ?(messageTime._fmtWeekday?messageTime._fmtWeekday.format(d):d.toLocaleDateString('de-DE',{weekday:'long'}))
      :(messageTime._fmtShortDate?messageTime._fmtShortDate.format(d):d.toLocaleDateString('de-DE',{dateStyle:'short'}))
    return name+', '
  }
  const startTime=clock(date)
  const start=dayPrefix(date)+startTime
  if(!end)return start
  const endTime=clock(end)
  if(crossesDay)return start+' –\n'+dayPrefix(end)+endTime
  return startTime===endTime?start:start+'–'+endTime
}

function stamp(node,time,endSeconds){
  if(!Number.isFinite(time))return null
  const label=el('time',messageTime(time,new Date(),endSeconds))
  label.dataset.seconds=time
  const d=new Date(time*1000)
  label.dateTime=d.toISOString()
  label.title=messageTime._fmtFull?messageTime._fmtFull.format(d):d.toLocaleString('de-DE')
  if(Number.isFinite(endSeconds)){
    label.dataset.endSeconds=endSeconds
    label.title=messageTime._fmtFull?.formatRange?.(d,endSeconds*1000)
      ??label.title+' – '+new Date(endSeconds*1000).toLocaleString('de-DE')
  }
  node.append(label)
  return label
}
setInterval(()=>{
  if(typeof document!=='undefined'&&document.hidden)return
  const now=new Date()
  for(const label of document.querySelectorAll('time[data-seconds]')){
    const value=messageTime(Number(label.dataset.seconds),now,Number(label.dataset.endSeconds))
    if(label.textContent!==value)label.textContent=value
  }
},10000)

function toolText(value){
  if(typeof value==='string')return value
  if(value==null)return ''
  return JSON.stringify(value,null,2)
}

function forkIcon(){
  if(typeof document==='undefined'||!document.createElementNS)return null
  const ns='http://www.w3.org/2000/svg'
  const svg=document.createElementNS(ns,'svg')
  svg.setAttribute('aria-hidden','true')
  svg.setAttribute('viewBox','0 0 24 24')
  for(const [cx,cy] of [[6,6],[18,6],[6,18]]){
    const c=document.createElementNS(ns,'circle')
    c.setAttribute('cx',String(cx))
    c.setAttribute('cy',String(cy))
    c.setAttribute('r','2.5')
    svg.append(c)
  }
  const p=document.createElementNS(ns,'path')
  p.setAttribute('d','M6 8.5v7M18 8.5c0 4-3 5.5-12 5.5')
  svg.append(p)
  return svg
}

function historyNodes(data,feed,opts=null){
  const nodes=[], tools=[], calls=new Map(), nodeMeta=new WeakMap()
  const opened=new Set([...feed.querySelectorAll('details[open]')].map(n=>n.dataset.key))
  function fold(key,title,cls){
    const box=el('details','',cls)
    box.dataset.key=key
    box.open=opened.has(key)
    box.append(el('summary',title))
    return box
  }
  function pushCall(node,seq,kind){
    nodeMeta.set(node,{seq,kind})
    nodes.push(node)
  }
  function collapseToolRuns(from,to){
    if(from==null||to<=from)return
    const replaced=[]
    let i=from
    while(i<to){
      const meta=nodeMeta.get(nodes[i])
      if(!meta){
        replaced.push(nodes[i++])
        continue
      }
      let j=i
      while(j<to&&nodeMeta.has(nodes[j]))j++
      const run=nodes.slice(i,j)
      const trailing=j===to
      let split=0
      if(trailing){
        let keep=1
        if(run.length>=2&&nodeMeta.get(run[run.length-1]).kind==='permission'&&nodeMeta.get(run[run.length-2]).kind==='tool'){
          keep=2
        }
        split=run.length-keep
      }else if(run.length>=2){
        split=run.length
      }
      if(split>=1){
        const label=split===1?'1 Aufruf':split+' Aufrufe'
        const box=fold('calls'+meta.seq,label,'steps tool-group')
        box.append(...run.slice(0,split))
        replaced.push(box,...run.slice(split))
      }else{
        replaced.push(...run)
      }
      i=j
    }
    nodes.splice(from,to-from,...replaced)
  }
  function message(text,cls,time,images,msgSeq,streaming=false){
    const node=el('article',text||'',cls)
    if(msgSeq!=null&&node.dataset)node.dataset.seq=String(msgSeq)
    if(text)renderMessage(node,streaming?{cache:false}:undefined)
    if(cls==='agent'&&typeof showChatImages==='function')showChatImages(node,current,chatId())
    if(images?.length){
      const strip=el('div','','message-images')
      for(const img of images){
        const btn=el('button','','chat-image')
        btn.type='button'
        btn.title=img.name||'Bild'
        btn.append(el('span',img.name||'Bild','chat-image-label'))
        if(typeof attachChatImage==='function')attachChatImage(btn,{...img,remote:true})
        strip.append(btn)
      }
      node.append(strip)
    }
    const stampNode=stamp(node,time)
    nodes.push(node)
    return {node,stampNode}
  }
  function mergeTool(call,event){
    Object.assign(call.info,event)
    const output=event._meta?.terminal_output_delta??event._meta?.terminal_output
    if(typeof output?.data==='string')call.terminal+=output.data
  }
  function isReview(call){
    return /^guardian[ _-]+review\b/i.test(call.info.title||call.info.kind||'')
  }
  function extractStepList(info){
    if(!info||typeof info!=='object')return null
    let raw=info.rawInput
    if(typeof raw==='string'){
      const t=raw.trim()
      if(t.startsWith('{')&&t.endsWith('}')){
        try{raw=JSON.parse(t)}catch{raw=null}
      }else raw=null
    }
    if(!raw||typeof raw!=='object'||Array.isArray(raw))return null
    const name=String(info.title||info.name||info._meta?.toolName||'').trim()
    const named=/^(?:default_api:)?(?:update[_ -]?steps|update[_ -]?plan|todo[_ -]?write)\b/i.test(name)
    const keys=named?['steps','plan','todos','entries']:['steps']
    const known=new Set(['done','completed','complete','in_progress','inprogress','in-progress','running','active','skipped','cancelled','canceled','failed','error','pending','todo','not_started','queued'])
    for(const key of keys){
      const arr=raw[key]
      if(!Array.isArray(arr))continue
      if(!named){
        if(!arr.length)continue
        if(!arr.every(it=>it&&typeof it==='object'&&known.has(String(it.status||'').trim().toLowerCase())&&['title','content','step','activeForm'].some(k=>typeof it[k]==='string'&&it[k].trim())))continue
      }
      const list=[]
      for(const it of arr){
        if(!it||typeof it!=='object')continue
        const title=['title','content','step','activeForm','label','name'].map(k=>it[k]).find(v=>typeof v==='string'&&v.trim())
        if(!title)continue
        const st=String(it.status||'pending').trim().toLowerCase()
        const status=st==='done'||st==='completed'||st==='complete'?'done'
          :st==='in_progress'||st==='inprogress'||st==='in-progress'||st==='running'||st==='active'?'in_progress'
          :st==='skipped'||st==='cancelled'||st==='canceled'?'skipped'
          :st==='failed'||st==='error'?'failed'
          :'pending'
        list.push({title:title.trim(),status})
      }
      if(list.length||named)return list
    }
    return null
  }
  function toolOutput({info,terminal}){
    return info.content?.map(item=>item.type==='terminal'?terminal:item.content?.text??toolText(item))
      .filter(Boolean).join('\n')||terminal||toolText(info.rawOutput)
  }
  let start,first,answer,answerNode,answerStamp,chunk,previousTool,turnAgent=null,turnStartSeq=null
  function flush(streaming=false){
    if(!chunk)return
    const created=message(chunk.text,'agent',chunk.time,null,chunk.seq,streaming)
    if(turnAgent&&created.node.dataset)created.node.dataset.agent=turnAgent
    if(turnStartSeq!=null&&created.node.dataset)created.node.dataset.turnSeq=String(turnStartSeq)
    answer=nodes.length-1
    answerNode=created.node
    answerStamp=created.stampNode
    chunk=null
  }
  let lastContext=null,pendingCompaction=null
  for(const {event:e,time,seq} of data){
    if(e.agentSwitch||e.sessionRecovered||e.projectMove){
      lastContext=pendingCompaction=null
    }
    if(e.stopReason||e.role==='user')pendingCompaction=null
    if(Number.isSafeInteger(e.contextSample)){
      const used=e.contextSample
      if(pendingCompaction&&lastContext>used){
        const reduction=Math.round(100*(lastContext-used)/lastContext)
        const counts=lastContext.toLocaleString('de-DE')+' → '+used.toLocaleString('de-DE')
        pendingCompaction.append(el('span',counts+' Tokens (≈ −'+reduction+' %)', 'compaction-counts'))
        pendingCompaction.title='Letzte Kontextmessung vor und erste nach der Komprimierung'
      }
      pendingCompaction=null
      lastContext=used
      continue
    }
    if(e.contextCompacted){
      flush()
      const box=el('div','','agent-switch-divider compaction-divider')
      if(seq!=null&&box.dataset)box.dataset.seq=String(seq)
      const label=el('span','↻ Kontext komprimiert')
      box.append(label)
      nodes.push(box)
      if(pendingCompaction)lastContext=null
      pendingCompaction=label
      continue
    }
    if(e.sessionUpdate==='agent_message_chunk'&&e.content?.type==='text'){
      chunk??={text:'',time,seq}
      chunk.text+=e.content.text
      continue
    }
    if(e.sessionUpdate==='tool_call_update'&&calls.has(e.toolCallId)){
      mergeTool(calls.get(e.toolCallId),e)
      continue
    }
    if(e.role==='user'){
      flush()
      if(start!=null)collapseToolRuns(first,nodes.length)
      if(e.agent==='codex'||e.agent==='antigravity'||e.agent==='vibe')turnAgent=e.agent
      else if(e.auth==='google'||e.auth==='gemini-api-key')turnAgent='antigravity'
      else if(e.auth==='mistral'||e.auth==='mistral-api-key')turnAgent='vibe'
      else if(e.auth==='chatgpt'||e.auth==='api-key')turnAgent='codex'
      message(e.text,'you',time,e.images,seq)
      start=time
      turnStartSeq=seq
      first=nodes.length
      answer=undefined
      answerNode=answerStamp=null
      calls.clear()
    }else if(e.questionAnswers){
      flush()
      for(const row of e.questionAnswers){
        message(row.title,'agent',time,null,seq)
        message(row.value,'you',time,null,seq)
      }
    }else if(['tool_call','tool_call_update'].includes(e.sessionUpdate)){
      flush()
      const node=el('div','','tool')
      const call={info:{},node,seq,terminal:'',reviews:[]}
      mergeTool(call,e)
      calls.set(e.toolCallId,call)
      const previous=previousTool
      if(previous&&previous.node===nodes.at(-1)&&!isReview(previous)&&isReview(call)){
        previous.reviews.push(call)
        continue
      }
      tools.push(call)
      previousTool=call
      pushCall(node,seq,'tool')
    }else if(e.permissionGranted||e.permission){
      flush()
      const scope=e.permissionGranted||(e.permission==='selected'?'allow_once':'cancelled')
      if(e.permissionReview&&typeof e.permissionReview==='object'){
        const r=e.permissionReview
        const prefix=scope==='auto_review'?'Automatisch freigegeben':'Von Prüfung abgelehnt'
        const title=r.summary?prefix+': '+r.summary:prefix
        const row=el('div','','tool')
        if(r.reason){
          const box=fold('perm-review-'+seq,title,'')
          box.append(el('pre',r.reason))
          row.append(box)
        }else{
          row.textContent=title
        }
        pushCall(row,seq,'permission')
      }else{
        const label={
          allow_once:'Einmalige Freigabe erteilt',
          task:'Für diesen Auftrag freigegeben',
          project:'Für dieses Projekt freigegeben'+(e.permissionGrantLabel?' ('+e.permissionGrantLabel+')':''),
          bypass:'Ohne Rückfrage erlaubt (VM)'+(e.permissionSummary?': '+e.permissionSummary:''),
          auto_review:'Automatisch freigegeben (Prüfung)',
          allow_always:'Dauerfreigabe an '+(turnAgent==='vibe'?'Mistral Vibe':turnAgent==='codex'?'Codex':'Antigravity')+' gesendet',
          cancelled:'Berechtigungsanfrage abgelehnt'+(e.reason?' – '+e.reason:'')
        }
        pushCall(el('div',label[scope]||'Freigabe gesendet','tool'),seq,'permission')
      }
    }else if(e.secretDecision){
      flush()
      const name=e.secretName||''
      let label
      if(e.secretDecision==='granted'){
        if(e.secretScope==='chat'){
          const sp=e.secretPath||'/home/runner/.chat-secrets/'+name
          label='Secret „'+name+'“ für diesen Chat freigegeben ('+sp+')'
        }else if(e.secretScope==='project'){
          const sp=e.secretPath||'/home/runner/.secrets/'+name
          label='Secret „'+name+'“ für dieses Projekt freigegeben ('+sp+')'
        }else{
          label='Secret „'+name+'“ freigegeben (/home/runner/.secrets/'+name+')'
        }
      }else{
        label='Secret-Anfrage für „'+name+'“ abgelehnt'+(e.reason?' – '+e.reason:'')
      }
      pushCall(el('div',label,'tool'),seq,'permission')
    }else if(e.scriptDecision){
      flush()
      const name=e.scriptName||''
      pushCall(el('div','Skript-Ausführung für „'+name+'“ abgelehnt'+(e.reason?' – '+e.reason:''),'tool'),seq,'permission')
    }else if(e.scriptRun){
      flush()
      const r=e.scriptRun
      const sec=Number.isFinite(r.durationMs)?(r.durationMs/1000).toFixed(1).replace('.',',')+' s':''
      const where=r.target==='worker'?'Worker-VM':'Controller'
      const outcome=r.timedOut?'Zeitüberschreitung':r.exitCode===0?'Exit 0':'Exit '+r.exitCode
      const label='Skript „'+(r.name||'')+'“ ('+where+') · '+outcome+(sec?' · '+sec:'')
      const hasOutput=typeof r.stdout==='string'||typeof r.stderr==='string'
      if(hasOutput){
        const row=el('div','','tool')
        const summary=label+(r.truncated?' · gekürzt':'')
        const box=fold('script-run-'+seq,summary,'')
        if(Array.isArray(r.args)&&r.args.length){
          box.append(el('div','Args: '+r.args.join(' '),'script-run-args'))
        }
        const parts=[]
        if(r.stdout)parts.push(r.stdout)
        if(r.stderr)parts.push('[stderr]\n'+r.stderr)
        box.append(el('pre',parts.join('\n')||'Keine Ausgabe'))
        row.append(box)
        pushCall(row,seq,'tool')
      }else{
        pushCall(el('div',label,'tool'),seq,'tool')
      }
    }else if(e.cronTrigger){
      flush()
      const t=e.cronTrigger
      const label=t.job
        ?'Ausgelöst durch Cron-Job „'+t.job+'“ (Skript „'+(t.script||'')+'“)'
        :'Ausgelöst durch Skript „'+(t.script||'')+'“'
      nodes.push(el('div',label,'tool'))
    }else if(e.sessionRecovered){
      flush()
      const box=el('div','','agent-switch-divider')
      box.append(el('span','Codex-Sitzung aus dem Chatverlauf wiederhergestellt'))
      stamp(box,time)
      nodes.push(box)
    }else if(e.projectMove){
      flush()
      const mv=e.projectMove
      const box=el('div','','project-move-divider')
      box.append(el('span','Verschoben von „'+(mv.fromProjectName||mv.fromProjectId||'Projekt')+'“ nach „'+(mv.toProjectName||mv.toProjectId||'Projekt')+'“'))
      nodes.push(box)
    }else if(e.agentSwitch){
      flush()
      const sw=e.agentSwitch
      if(sw.toAgent==='codex'||sw.toAgent==='antigravity'||sw.toAgent==='vibe')turnAgent=sw.toAgent
      const targetName=sw.toAgent==='antigravity'?'Antigravity':sw.toAgent==='vibe'?'Mistral Vibe':'Codex'
      const suffix=sw.resumed
        ?(sw.handoff?'Sitzung fortgesetzt · Kontext übergeben':'Sitzung fortgesetzt')
        :(sw.handoff?'Kontext übergeben':'')
      const box=el('div','','agent-switch-divider')
      box.append(el('span','Wechsel zu '+targetName+(suffix?' · '+suffix:'')))
      nodes.push(box)
    }else if(e.forkedFrom){
      flush()
      const f=e.forkedFrom
      const box=el('div','','fork-divider')
      const label='Geforkt aus „'+(f.chatName||f.chatId||'Chat')+'“'
      const icon=forkIcon()
      if(f.chatId&&typeof opts?.onOpenForkSource==='function'){
        const btn=el('button','','fork-source-link')
        btn.type='button'
        btn.title='Zum Ursprungs-Chat wechseln'
        if(icon)btn.append(icon)
        btn.append(el('span',label))
        btn.onclick=()=>opts.onOpenForkSource(f.chatId)
        box.append(btn)
      }else{
        const span=el('span',label)
        if(icon)box.append(icon)
        box.append(span)
      }
      nodes.push(box)
    }else if(e.stopReason){
      previousTool=null
      flush()
      if(e.stopReason==='end_turn'&&answer===nodes.length-1&&answerNode&&typeof opts?.onFork==='function'&&Number.isFinite(seq)){
        const footer=el('div','','message-footer')
        if(answerStamp){
          if(Array.isArray(answerNode.children)){
            const idx=answerNode.children.indexOf(answerStamp)
            if(idx>=0)answerNode.children.splice(idx,1)
          }
          footer.append(answerStamp)
        }
        const btn=el('button','','fork-btn')
        btn.type='button'
        btn.title='Chat ab hier forken'
        btn.setAttribute?.('aria-label','Chat ab hier forken')
        btn.dataset.afterSeq=String(seq)
        btn.disabled=Boolean(opts.disabled)
        const icon=forkIcon()
        if(icon)btn.append(icon)
        btn.append(el('span','Fork'))
        btn.onclick=()=>opts.onFork(seq,btn)
        footer.append(btn)
        answerNode.append(footer)
      }
      if(e.stopReason!=='end_turn'){
        if(start!=null)collapseToolRuns(first,nodes.length)
        nodes.push(el('div',e.stopReason,'tool'))
      }else if(start!=null&&answer===nodes.length-1){
        const seconds=Math.max(0,Math.round(time-start))
        const title='Für '+Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0')+' Minuten gearbeitet'
        const steps=nodes.splice(first,answer-first)
        const header=steps.length?fold('turn'+seq,title,'steps'):el('div',title,'steps')
        if(header.dataset){
          if(seq!=null)header.dataset.seq=String(seq)
          if(turnStartSeq!=null)header.dataset.turnSeq=String(turnStartSeq)
        }
        header.append(...steps)
        nodes.splice(first,0,header)
      }else if(start!=null){
        collapseToolRuns(first,nodes.length)
      }
      start=undefined
      turnStartSeq=null
      answer=undefined
      answerNode=answerStamp=null
    }
  }
  flush(true)
  if(start!=null)collapseToolRuns(first,nodes.length)
  for(const call of tools){
    const {info,node,seq,reviews}=call
    const actions=reviews.length?el('div','','tool-actions'):node
    if(isReview(call))reviews.unshift(call)
    else {
      const stepList=extractStepList(info)
      if(stepList){
        const doneCount=stepList.filter(s=>s.status==='done').length
        const finishedCount=stepList.filter(s=>s.status==='done'||s.status==='skipped').length
        const activeTitles=stepList.filter(s=>s.status==='in_progress').map(s=>s.title)
        const suffix=activeTitles.length
          ?' · '+activeTitles.slice(0,2).join(' · ')
          :stepList.length&&finishedCount===stepList.length?' · Alle erledigt':''
        const summaryLabel=stepList.length
          ?'Schritte ('+doneCount+'/'+stepList.length+')'+suffix
          :'Schritte geleert'
        if(stepList.length){
          const request=fold('in'+seq,summaryLabel,'')
          const lines=stepList.map(s=>{
            const icon=s.status==='done'?'✓':s.status==='in_progress'?'●':s.status==='skipped'?'–':s.status==='failed'?'✕':'○'
            return icon+' '+s.title
          })
          request.append(el('pre',lines.join('\n')))
          node.append(request)
        }else{
          node.append(el('div','› '+summaryLabel))
        }
        const output=toolOutput(call)
        if(info.status==='failed'){
          const result=fold('out'+seq,'Fehler','')
          result.append(el('pre',output||'Keine Ausgabe'))
          actions.append(result)
        }
      }else{
        const title=info.title||info.kind||'Werkzeug'
        const input=toolText(info.rawInput)
        const preview=title.replace(/\s+/g,' ').slice(0,90)
        if(input||preview!==title){
          const request=fold('in'+seq,preview+(preview!==title?' …':''),'')
          request.append(el('pre',[title,input].filter(Boolean).join('\n')))
          node.append(request)
        }else node.append(el('div','› '+title))
        const output=toolOutput(call)
        if(output||['completed','failed'].includes(info.status)){
          const result=fold('out'+seq,info.status==='failed'?'Fehler':'Antwort','')
          result.append(el('pre',output||'Keine Ausgabe'))
          actions.append(result)
        }
      }
    }
    for(const review of reviews){
      const {title,rawInput,status}=review.info
      const box=fold('review'+review.seq,status==='failed'?'Guardian Review (Fehler)':'Guardian Review','')
      const details=[title,toolText(rawInput),toolOutput(review)||status].filter(Boolean)
      box.append(el('pre',details.join('\n')))
      actions.append(box)
    }
    if(actions!==node)node.append(actions)
  }
  return nodes
}

let pendingMessageJump=null, jumpHighlightTimer=null
function findFeedMessageBySeq(feed,targetSeq){
  if(!feed||!Number.isFinite(targetSeq))return null
  const children=Array.from(feed.children||[])
  const exact=children.find(n=>Number(n.dataset?.seq)===targetSeq)
  if(exact)return exact
  const byTurn=children.find(n=>Number(n.dataset?.turnSeq)===targetSeq&&(n.tagName==='ARTICLE'||n.tag==='article'))
  if(byTurn)return byTurn
  const byTurnAny=children.find(n=>Number(n.dataset?.turnSeq)===targetSeq)
  if(byTurnAny)return byTurnAny
  let best=null, bestSeq=Infinity
  for(const n of children){
    const s=Number(n.dataset?.seq)
    if(Number.isFinite(s)&&s>=targetSeq&&s<bestSeq){
      best=n
      bestSeq=s
    }
  }
  return best
}
function scrollToFeedMessage(feed,node){
  if(!feed||!node)return
  const reduced=typeof matchMedia==='function'&&matchMedia('(prefers-reduced-motion: reduce)').matches
  if(typeof node.scrollIntoView==='function'){
    node.scrollIntoView({behavior:reduced?'instant':'smooth',block:'center'})
  }else if(typeof node.getBoundingClientRect==='function'&&typeof feed.getBoundingClientRect==='function'){
    feed.scrollTop+=node.getBoundingClientRect().top-feed.getBoundingClientRect().top-Math.round((feed.clientHeight||0)/3)
  }
  if(node.classList){
    if(jumpHighlightTimer){clearTimeout(jumpHighlightTimer);jumpHighlightTimer=null}
    for(const prev of feed.querySelectorAll?.('.message-jump-highlight')||[]){
      prev.classList?.remove('message-jump-highlight')
    }
    node.classList.remove('message-jump-highlight')
    void node.offsetWidth
    node.classList.add('message-jump-highlight')
    jumpHighlightTimer=setTimeout(()=>{
      node.classList.remove('message-jump-highlight')
      jumpHighlightTimer=null
    },2200)
  }
}
function applyPendingMessageJump(feed,stale){
  const jump=pendingMessageJump
  if(!jump||jump.origin!==config||jump.pid!==current||jump.cid!==chatId()||tabName()!=='history')return false
  const target=findFeedMessageBySeq(feed,jump.seq)
  if(target){
    pendingMessageJump=null
    show._unread=false
    scrollToFeedMessage(feed,target)
    return true
  }
  if(!stale)pendingMessageJump=null
  return false
}
function jumpToChatMessage(pid,cid,targetSeq){
  if(!pid||!cid||!Number.isFinite(targetSeq))return
  pendingMessageJump={pid,cid,seq:targetSeq,origin:config}
  if($('sections')?.open)$('sections').close()
  if(current===pid&&chatId()===cid){
    if(tabName()!=='history')selectTab('history')
    else applyPendingMessageJump($('feed'),false)
  }else{
    select(pid,cid)
  }
}

function show(data,p,stale=false) {
  const started=performance.now()
  const key=draftKey(), localTask=actions.get(key)
  const isHistory=!files&&!secretsTab&&!scriptsTab&&Array.isArray(data)
  const task=localTask||(isHistory&&p?.chats?.find(c=>c.id===chatId())?.progress?.pendingMessage)
  if(!lastView)show._ref=null
  const forkDisabled=Boolean(p?.exclusive||actions.has(p?.id))
  if(isHistory){
    if(localTask?.requestId&&data.some(row=>row.event.requestId===localTask.requestId))localTask.accepted=true
    const entry=restored.get(key)
    if(entry&&data.some(row=>row.event.requestId===entry.requestId)){
      restored.delete(key)
      if(entry.text&&drafts.get(key)===entry.text){
        if(typeof setDraft==='function')setDraft(key,'')
        else drafts.delete(key)
      }
      if(entry.text&&$('prompt').value===entry.text){
        $('prompt').value=''
        if(typeof setDraft==='function')setDraft(key,'')
        updateTurnActions()
        if(typeof renderTree==='function')renderTree()
      }
      if(entry.hadImages&&typeof setDraftImages==='function'){setDraftImages(key,[]);renderAttachments();updateTurnActions()}
    }
    const routeNotice=typeof recentRouteNotices!=='undefined'?(recentRouteNotices.get(key)||null):null
    if(lastView&&show._ref===data&&show._key===key&&show._task===(task?.requestId||'')&&show._forkDisabled===forkDisabled&&show._routeNotice===routeNotice){
      if(typeof applyPendingMessageJump==='function')applyPendingMessageJump($('feed'),stale)
      return
    }
  }
  const filesChatsSnap=files?(p?.chats||[]).map(c=>[c.id,c.name,!!c.archived]):null
  const signature=isHistory
    ?null
    :JSON.stringify([key,files,secretsTab,scriptsTab,data,task?.requestId,filesChatsSnap,files?filesScope():null])
  if(!isHistory&&signature===lastView)return
  const feed=$('feed')
  const scroll=!lastView||feed.scrollHeight-feed.scrollTop-feed.clientHeight<80
  if(isHistory){
    show._ref=data
    show._key=key
    show._task=task?.requestId||''
    show._forkDisabled=forkDisabled
    show._routeNotice=typeof recentRouteNotices!=='undefined'?(recentRouteNotices.get(key)||null):null
    lastView=key+':'+data.length
  }else{
    show._ref=null
    lastView=signature
  }
  if(files){
    renderFilesView(data,p,feed)
    recordTiming({operation:'Ansicht darstellen',time:Date.now(),ms:performance.now()-started,result:'OK'})
    return
  }
  if(secretsTab){
    renderProjectSecretsView(data,p,feed)
    if(scroll)feed.scrollTop=0
    recordTiming({operation:'Ansicht darstellen',time:Date.now(),ms:performance.now()-started,result:'OK'})
    return
  }
  if(scriptsTab){
    renderProjectScriptsView(data,p,feed)
    if(scroll)feed.scrollTop=0
    recordTiming({operation:'Ansicht darstellen',time:Date.now(),ms:performance.now()-started,result:'OK'})
    return
  }
  const nodes=[]
  {
    const forkOpts=typeof forkChat==='function'?{
      onFork:(afterSeq,btn)=>forkChat(afterSeq,btn),
      onOpenForkSource:cid=>{if(p?.chats?.some(c=>c.id===cid))select(p.id,cid)},
      disabled:forkDisabled
    }:null
    const routeNotice=typeof recentRouteNotices!=='undefined'?recentRouteNotices.get(key):null
    if(routeNotice){
      const banner=el('div','','route-notice')
      const txt=routeNotice.reason
        ?'Automatisch zugeordnet: „'+p.name+'“ · '+routeNotice.reason
        :'Automatisch zugeordnet: „'+p.name+'“'
      banner.append(el('span',txt))
      if(projects.length>1&&chatId()!=='main'){
        const changeBtn=el('button','Projekt ändern')
        changeBtn.type='button'
        changeBtn.onclick=()=>openMoveChatDialog()
        banner.append(changeBtn)
      }
      const closeBtn=el('button','×')
      closeBtn.type='button'
      closeBtn.setAttribute('aria-label','Hinweis schließen')
      closeBtn.onclick=()=>{recentRouteNotices.delete(key);lastView='';show(data,p)}
      banner.append(closeBtn)
      nodes.push(banner)
    }
    nodes.push(...historyNodes(data,feed,forkOpts))
    if((task?.prompt||task?.previewImages?.length)&&!data.some(row=>row.event.requestId===task.requestId)){
      const pending=el('article',task.prompt||'','you pending')
      if(task.prompt)renderMessage(pending)
      if(task.previewImages?.length){
        const strip=el('div','','message-images')
        for(const img of task.previewImages){
          const btn=el('button','','chat-image')
          btn.type='button'
          btn.title=img.name||'Bild'
          btn.append(el('span',img.name||'Bild','chat-image-label'))
          if(typeof attachChatImage==='function')attachChatImage(btn,{...img,remote:!localTask})
          strip.append(btn)
        }
        pending.append(strip)
      }
      stamp(pending,task.started)
      nodes.push(pending)
    }
    if(!nodes.length){
      const node=empty('Woran arbeiten wir?','Sende die erste Aufgabe für „'+p.name+'“.')
      if(typeof attachEmptyAuthPicker==='function')attachEmptyAuthPicker(node,p)
      nodes.push(node)
    }
  }
  feed.replaceChildren(...nodes)
  if(isHistory&&typeof applyPendingMessageJump==='function'&&applyPendingMessageJump(feed,stale)){
    recordTiming({operation:'Ansicht darstellen',time:Date.now(),ms:performance.now()-started,result:'OK'})
    return
  }
  let target
  if(isHistory&&show._unread&&!stale){
    show._unread=false
    target=nodes.findLast(node=>node.matches('article.agent'))
  }
  if(target)feed.scrollTop+=target.getBoundingClientRect().top-feed.getBoundingClientRect().top
  else if(scroll)feed.scrollTop=feed.scrollHeight
  recordTiming({operation:'Ansicht darstellen',time:Date.now(),ms:performance.now()-started,result:'OK'})
}
const tabName=()=>files?'files':secretsTab?'secrets':scriptsTab?'scripts':'history'
const filesScope=()=>fileBrowser.scope||chatId()
const viewKey=()=>current?current+'/'+tabName()+(tabName()==='files'?'?live=1&scope='+encodeURIComponent(filesScope()):(tabName()==='secrets'||tabName()==='scripts')?'?chatId='+encodeURIComponent(chatId()):tabName()==='history'&&chatId()!=='main'?'?chatId='+encodeURIComponent(chatId()):''):''
function resetView(){
  show._unread=false
  lastView=''
  loadedView=''
  viewFailed=false
  $('feed').replaceChildren()
  updateLoading()
}
function updateLoading(){
  const key=viewKey(), task=viewRequests.get(key)
  const loading=!!key&&loadedView!==key&&!viewFailed&&!(tabName()==='history'&&lastView)
  $('loading').hidden=!loading
  $('feed').setAttribute('aria-busy',String(loading))
  if(loading){
    $('loadingText').textContent=({history:'Chatverlauf',files:'Dateien',secrets:'Secrets',scripts:'Skripte'})[tabName()]+' wird geladen …'
    $('loadingElapsed').textContent=task?duration(performance.now()-task.started):''
  }
}
const seenChatSeqs=new Map(), prefetchQueue=[], prefetchQueued=new Set()
let prefetchInFlight=0
function resetPrefetch(){
  seenChatSeqs.clear()
  prefetchQueue.length=0
  prefetchQueued.clear()
}
function drainPrefetches(){
  if(!historyCache||!config)return
  while(prefetchInFlight<2&&prefetchQueue.length){
    const job=prefetchQueue.shift()
    const jobKey=job.pid+'/'+job.cid
    prefetchQueued.delete(jobKey)
    if(config!==job.origin)continue
    if(current===job.pid&&chatId()===job.cid&&tabName()==='history')continue
    prefetchInFlight++
    ;(async()=>{
      try{
        const cached=await historyCache.load(job.pid,job.cid)
        if(config!==job.origin)return
        let reset=false
        if(cached.lastSeq>job.targetSeq){
          historyCache.invalidate(job.pid,job.cid)
          reset=true
        }else if(cached.lastSeq>=job.targetSeq){
          return
        }
        const params=new URLSearchParams()
        if(job.cid!=='main')params.set('chatId',job.cid)
        params.set('compact','1')
        if(!reset&&cached.lastSeq>0)params.set('after',String(cached.lastSeq))
        const data=await transport({...job.origin,path:'/projects/'+job.pid+'/history?'+params.toString(),body:null,download:''})
        if(config!==job.origin)return
        historyCache.apply(job.pid,job.cid,data,{reset,immediate:true})
      }catch{}
      finally{
        prefetchInFlight--
        drainPrefetches()
      }
    })()
  }
}
function schedulePrefetches(list){
  if(!historyCache||!config||!Array.isArray(list))return
  const origin=config
  for(const p of list){
    for(const c of p.chats||[]){
      if(c.archived||!Number.isFinite(c.lastSeq)||c.lastSeq<=0)continue
      const cid=c.id||'main', jobKey=p.id+'/'+cid
      const prevSeq=seenChatSeqs.get(jobKey)
      seenChatSeqs.set(jobKey,c.lastSeq)
      if(current===p.id&&chatId()===cid&&tabName()==='history')continue
      const unread=!c.progress&&!c.quotaResume&&!c.savedForLater&&Boolean(c.completedAt)&&c.readThrough!==c.completedAt
      const attention=Boolean(c.progress?.question||unread)
      const updatedIdle=prevSeq!==undefined&&c.lastSeq>prevSeq&&!c.progress
      if(!attention&&!updatedIdle)continue
      const mem=historyCache.getMemory(p.id,cid)
      if(mem&&mem.lastSeq===c.lastSeq)continue
      if(prefetchQueued.has(jobKey))continue
      prefetchQueued.add(jobKey)
      if(attention)prefetchQueue.unshift({pid:p.id,cid,targetSeq:c.lastSeq,origin})
      else prefetchQueue.push({pid:p.id,cid,targetSeq:c.lastSeq,origin})
    }
  }
  drainPrefetches()
}
let skipNextListRefresh=false, pollErrorStreak=0, lastAccountRefreshAt=0
const ACCOUNT_POLL_INTERVAL_MS=60000
async function refreshList(){
  if(!config||listRequest)return
  if(skipNextListRefresh){
    skipNextListRefresh=false
    return
  }
  const origin=config, task={}
  listRequest=task
  try{
    const list=await request()
    if(config===origin&&listRequest===task){
      pollErrorStreak=0
      for(const [key,pendingAuth] of pendingAuthSwitches){
        const [pid,cid]=key.split('/')
        const proj=list.find(item=>item.id===pid)
        const chat=proj?.chats?.find(c=>c.id===cid)
        if(chat&&canEditChatAuth(proj,chat)){
          chat.auth=pendingAuth.auth
          chat.agent=AUTH_BY_VALUE[pendingAuth.auth]?.agent||chat.agent
          if(cid==='main'){proj.auth=chat.auth;proj.agent=chat.agent}
        }
      }
      projects=list
      if(typeof notifier!=='undefined'&&notifier)notifier.sync(projects,{current,chatId:current?chatId():null,viewingChat:Boolean(current&&!files&&!secretsTab&&!scriptsTab),actions})
      schedulePrefetches(projects)
      syncAntigravityModels(projects)
      render()
    }
  }catch{if(config===origin&&listRequest===task)pollErrorStreak=Math.min(pollErrorStreak+1,4)}
  finally{if(listRequest===task)listRequest=null}
}
async function refreshAccount(force=false){
  if(!config||accountRequest)return
  if(!force&&account.state==='connected'&&Date.now()-lastAccountRefreshAt<ACCOUNT_POLL_INTERVAL_MS)return
  const origin=config, task={}
  accountRequest=task
  try{
    const info=await request('/account')
    if(config!==origin||accountRequest!==task)return
    lastAccountRefreshAt=Date.now()
    if(account.state==='checking'||(info.state==='connected'&&account.state!=='connected'))loadModels()
    if(Array.isArray(info.authMethods))setAvailableAuths(info.authMethods)
    if(typeof info.managedProjects==='boolean')managedProjects=info.managedProjects
    if(info.newChatSettings&&typeof info.newChatSettings==='object')newChatSettings=info.newChatSettings
    account=info
    $('serverVersion').textContent=account.serverVersion||'unbekannt'
    render()
  }catch{if(config===origin&&accountRequest===task&&account.state==='checking'){account={state:'error'};render()}}
  finally{if(accountRequest===task)accountRequest=null}
}
async function refreshView(){
  const p=project(), key=viewKey()
  if(!config||!p||viewRequests.has(key))return
  const origin=config, task={started:performance.now()}
  const requests=viewRequests
  requests.set(key,task)
  updateLoading()
  try{
    if(tabName()==='history'&&historyCache){
      const pid=p.id, cid=chatId(), chatKey=pid+'/'+cid
      const cached=await historyCache.load(pid,cid)
      if(config!==origin||viewRequests!==requests||viewKey()!==key)return
      if(cached.events.length&&!lastView){
        show(cached.events,project()||p,cached.lastSeq<selectedChat()?.lastSeq)
        updateLoading()
      }
      const latestChat=(project()||p)?.chats?.find(c=>c.id===cid)
      const serverSeq=Number.isFinite(latestChat?.lastSeq)?latestChat.lastSeq:null
      let forceReset=false
      if(serverSeq!==null&&cached.lastSeq>serverSeq){
        historyCache.invalidate(pid,cid)
        forceReset=true
      }else if(serverSeq!==null&&cached.lastSeq===serverSeq&&!latestChat?.progress&&!actions.has(chatKey)){
        show(cached.events,project()||p)
        loadedView=key
        viewFailed=false
        return
      }
      const params=new URLSearchParams()
      if(cid!=='main')params.set('chatId',cid)
      params.set('compact','1')
      if(!forceReset&&cached.lastSeq>0)params.set('after',String(cached.lastSeq))
      const data=await request('/'+pid+'/history?'+params.toString())
      if(config===origin&&viewRequests===requests&&viewKey()===key){
        const activeStreaming=Boolean((project()||p)?.chats?.find(c=>c.id===cid)?.progress||actions.has(chatKey))
        const {entry}=historyCache.apply(pid,cid,data,{reset:forceReset,streaming:activeStreaming})
        show(entry?entry.events:[],project()||p)
        loadedView=key
        viewFailed=false
      }
      return
    }
    const data=await request('/'+key)
    if(config===origin&&viewRequests===requests&&viewKey()===key){
      const latestProj=project()||p
      show(data,latestProj)
      loadedView=key
      viewFailed=false
    }
  }catch{if(config===origin&&viewRequests===requests&&viewKey()===key){viewFailed=true;render()}}
  finally{requests.delete(key);updateLoading()}
}
function refresh(){
  refreshView()
  refreshList()
  refreshAccount()
}
let limitsData=null, limitsError='', limitsLoading=false, limitsOrigin=null, limitsLoadedAt=0, limitsRequest=null
function formatReset(resetsAt,now=Date.now()){
  if(!Number.isFinite(resetsAt)||resetsAt<=0)return ''
  const diff=Math.round(resetsAt-now/1000)
  const date=new Date(resetsAt*1000)
  const clock=date.toLocaleTimeString('de-DE',{hour:'2-digit',minute:'2-digit'})
  if(diff<=0)return 'Reset in Kürze'
  if(diff<3600){
    const mins=Math.max(1,Math.round(diff/60))
    return 'Reset in '+mins+' Min. ('+clock+')'
  }
  if(diff<86400){
    const hrs=Math.floor(diff/3600)
    let mins=Math.round((diff%3600)/60)
    const rel=mins===60?(hrs+1)+' Std.':mins?hrs+' Std. '+mins+' Min.':hrs+' Std.'
    return 'Reset in '+rel+' ('+clock+')'
  }
  const days=Math.round(diff/86400)
  const dayStr=date.toLocaleDateString('de-DE',{weekday:'short',day:'2-digit',month:'2-digit'})
  return 'Reset '+dayStr+', '+clock+' (in '+(days===1?'1 Tag':days+' Tagen')+')'
}
function quotaPercent(win){
  return Number.isFinite(win.usedPercent)?Math.max(0,Math.min(100,Math.round(win.usedPercent))):null
}
function quotaLevel(pct){
  return pct>=90?'high':pct>=70?'warn':''
}
function quotaBar(pct){
  const level=quotaLevel(pct)
  const bar=el('span','','quota-bar')
  const fill=el('span','','quota-fill'+(level?' '+level:''))
  fill.style.width=pct+'%'
  bar.append(fill)
  return bar
}
function providerCard(title,info,now=Date.now()){
  const card=el('div','','quota-card')
  const head=el('div','','quota-head')
  head.append(el('strong',title))
  if(info?.plan)head.append(el('span',info.plan,'quota-badge'))
  card.append(head)
  if(!info||info.state==='disconnected'){
    card.append(el('p','Nicht angemeldet. Unter Einstellungen → Konten anmelden.','quota-note'))
    return card
  }
  if(info.state==='pending'){
    card.append(el('p','Anmeldung läuft …','quota-note'))
    return card
  }
  if(info.state==='error'){
    card.append(el('p',info.error||'Kontingent konnte nicht geladen werden.','quota-error'))
    return card
  }
  if(info.description)card.append(el('p',info.description,'quota-note'))
  const groups=info.groups||[]
  const showGroupTitles=groups.length>1||(groups.length===1&&groups[0].name&&groups[0].name!=='Codex'&&groups[0].name!=='Antigravity')
  for(const group of groups){
    const box=el('div','','quota-group')
    if(showGroupTitles&&group.name&&group.name!==title)box.append(el('div',group.name,'quota-group-title'))
    if(group.description)box.append(el('p',group.description,'quota-note'))
    for(const win of group.windows||[]){
      const item=el('div','','quota-window')
      const row=el('div','','quota-row')
      row.append(el('span',win.label||'Kontingent'))
      const pct=quotaPercent(win)
      const level=quotaLevel(pct)
      const value=win.disabled?'Deaktiviert':pct!=null?pct+' % verbraucht':win.remainingAmount!=null?win.remainingAmount.toLocaleString('de-DE')+' übrig':'–'
      row.append(el('b',value,level))
      item.append(row)
      if(pct!=null&&!win.disabled)item.append(quotaBar(pct))
      const reset=formatReset(win.resetsAt,now)
      if(reset)item.append(el('time',reset))
      if(win.description)item.append(el('p',win.description,'quota-note'))
      box.append(item)
    }
    card.append(box)
  }
  if(!groups.length&&!info.description)card.append(el('p','Keine Kontingentdaten verfügbar.','quota-note'))
  return card
}
function limitsNodes(onRefresh,withHeading=false,now=Date.now()){
  const currentData=limitsOrigin===config?limitsData:null
  const currentError=limitsOrigin===config?limitsError:''
  const section=el('div','','quota-section')
  if(withHeading){
    const header=el('div','','quota-header')
    header.append(el('small','ABO-KONTINGENTE'))
    const btn=el('button',limitsLoading?'Wird geladen …':'Aktualisieren')
    btn.type='button'
    btn.disabled=limitsLoading
    btn.onclick=onRefresh
    header.append(btn)
    section.append(header)
  }
  if(currentError)section.append(el('p',currentError,'quota-error'))
  if(!currentData){
    if(limitsLoading)section.append(el('p','Kontingente werden geladen …','quota-note'))
    else if(!currentError)section.append(el('p','Noch nicht geladen.','quota-note'))
    return [section]
  }
  const cards=[
    providerCard('ChatGPT (Codex)',currentData.chatgpt,now),
    providerCard('Antigravity (Google)',currentData.antigravity,now)
  ]
  if(currentData.vibe)cards.push(providerCard('Mistral Vibe',currentData.vibe,now))
  section.append(...cards)
  if(Number.isFinite(currentData.fetchedAt)){
    section.append(el('time','Stand: '+new Date(currentData.fetchedAt*1000).toLocaleTimeString('de-DE')))
  }
  return [section]
}
function budgetPeriod(win){
  const label=win.label?.split(' · ').pop()
  if(win.windowMins===300||label==='5-Stunden-Fenster')return '5 h'
  if(win.windowMins===10080||label==='Wochenfenster')return 'Woche'
  return null
}
function budgetSummary(data){
  const summary=[]
  for(const [provider,name] of [[data?.chatgpt,'Codex'],[data?.antigravity,'Antigravity'],[data?.vibe,'Mistral Vibe']]){
    if(provider?.state!=='connected')continue
    for(const group of provider.groups||[]){
      let highest=null
      for(const win of group.windows||[]){
        const pct=quotaPercent(win)
        if(win.disabled||pct==null)continue
        const period=budgetPeriod(win)
        if(!period)continue
        const used=Number.isFinite(win.usedPercentExact)?win.usedPercentExact:win.usedPercent
        if(!highest||used>highest.used)highest={name:group.name||name,period,used,pct,resetsAt:win.resetsAt}
      }
      if(highest)summary.push(highest)
    }
  }
  // Preserve the usual order unless more than two rows would be needed.
  if(summary.length>4)summary.sort((a,b)=>b.used-a.used)
  return summary.slice(0,4)
}
function budgetReset(resetsAt,now=Date.now()){
  const minutes=Math.ceil((resetsAt*1000-now)/60000)
  if(minutes<=0)return 'Reset fällig'
  if(minutes<60)return 'Reset in '+minutes+' Min.'
  const hours=Math.floor(minutes/60)
  if(hours<24)return 'Reset in '+hours+' Std.'+(minutes%60?' '+minutes%60+' Min.':'')
  const days=Math.floor(hours/24)
  return 'Reset in '+days+(days===1?' Tag':' Tagen')+(hours%24?' '+hours%24+' Std.':'')
}
function budgetWindow({name,period,pct,resetsAt}){
  const item=el('span','','budget-window')
  const row=el('span','','quota-row')
  const duration=el('span',period,'budget-period')
  row.append(el('span',name,'budget-name'),duration)
  if(period==='Woche'){
    duration.className+=' budget-week'
    row.append(el('span','7 T.','budget-period budget-short'))
  }
  row.append(el('b',pct+' %',quotaLevel(pct)))
  item.append(row,quotaBar(pct))
  if(Number.isFinite(resetsAt)&&resetsAt>0){
    item.append(el('span',budgetReset(resetsAt),'budget-reset'))
  }
  return item
}
function budgetKey(){
  return 'budget:'+config.url
}
function renderBudget(){
  const data=limitsOrigin===config?limitsData:null
  let summary=budgetSummary(data), fetchedAt=data?.fetchedAt
  if(config&&!data){
    try{
      const cached=JSON.parse(localStorage.getItem(budgetKey()))
      if(Array.isArray(cached?.summary)&&cached.fetchedAt){
        summary=cached.summary
        fetchedAt=cached.fetchedAt
      }
    }catch{}
  }
  const age=Date.now()-fetchedAt*1000
  $('budgetAge').textContent=summary.length&&age>300000?
    (age<3600000?Math.floor(age/60000)+' Min.':age<86400000?Math.floor(age/3600000)+' Std.':Math.floor(age/86400000)+' Tg.')+' alt':''
  const box=$('budgetWindows')
  if(summary.length){
    box.replaceChildren(...summary.map(budgetWindow))
    return
  }
  const failed=limitsError||[data?.chatgpt,data?.antigravity,data?.vibe].some(p=>p?.state==='error')
  const note=limitsLoading?'Wird geladen …':failed?'Verbrauch derzeit nicht verfügbar':'Keine 5-Stunden- oder Wochenwerte verfügbar'
  box.replaceChildren(el('span',note,'budget-note'))
}
function loadOverviewLimits(){
  if(!current&&!composingNewChat&&!document.hidden)return loadLimits()
}
function renderLimitsDialog(){
  renderBudget()
  if($('sections').open&&$('sectionLimits').open){
    $('sectionLimitsContent').replaceChildren(...limitsNodes(()=>loadLimits(true),true))
  }
  const dialog=$('limitsDialog')
  if(!dialog)return
  if($('refreshLimits')){
    $('refreshLimits').disabled=limitsLoading
    $('refreshLimits').textContent=limitsLoading?'Wird geladen …':'Aktualisieren'
  }
  if(dialog.open)$('limitsContent').replaceChildren(...limitsNodes(()=>loadLimits(true),false))
}
function resetLimitsCache(clearSaved=true){
  if(clearSaved)try{localStorage.removeItem(budgetKey())}catch{}
  limitsLoadedAt=0
  limitsData=null
  limitsError=''
  limitsRequest=null
  limitsLoading=false
  renderBudget()
}
async function loadLimits(force=false){
  if(!config)return
  if(limitsOrigin!==config){
    limitsOrigin=config
    resetLimitsCache(false)
  }
  if(limitsRequest&&!force)return
  if(!force&&limitsData&&Date.now()-limitsLoadedAt<60000){
    renderLimitsDialog()
    return
  }
  const origin=config, task={}
  const prevSig=limitsData?JSON.stringify([limitsData.chatgpt,limitsData.antigravity,limitsData.vibe]):''
  limitsRequest=task
  limitsLoading=true
  limitsError=''
  renderLimitsDialog()
  let changed=false
  try{
    const data=await request('/limits'+(force?'?refresh=1':''))
    if(config!==origin||limitsRequest!==task)return
    const nextSig=JSON.stringify([data?.chatgpt,data?.antigravity,data?.vibe])
    changed=!prevSig||prevSig!==nextSig
    if(!budgetSummary(data).length&&[data.chatgpt,data.antigravity,data.vibe].some(p=>p?.state==="error")){
      limitsError="Verbrauch derzeit nicht verfügbar"
      return
    }
    limitsData=data
    const summary=budgetSummary(data)
    try{
      if(summary.length)localStorage.setItem(budgetKey(),JSON.stringify({summary,fetchedAt:data.fetchedAt}))
      else localStorage.removeItem(budgetKey())
    }catch{}
    limitsLoadedAt=Date.now()
    limitsError=''
  }catch(e){
    if(config!==origin||limitsRequest!==task)return
    limitsError=e.message
  }finally{
    if(limitsRequest===task){
      limitsRequest=null
      limitsLoading=false
      renderLimitsDialog()
      if(changed&&typeof refreshSectionUsage==='function')refreshSectionUsage()
    }
  }
}
$('limits').onclick=()=>{
  if(!config)return
  $('limitsDialog').showModal()
  renderLimitsDialog()
  loadLimits(false)
}
$('refreshLimits').onclick=()=>loadLimits(true)
$('closeLimits').onclick=()=>$('limitsDialog').close()
async function manageLogin(){
  const origin=config
  const logout=account.state==='connected'
  if(logout&&!confirm('ChatGPT für alle Projekte dieses Controllers abmelden?'))return
  const task={manual:true}
  accountRequest=task
  $('account').disabled=true
  $('accountProblem').hidden=true
  try{
    const info=await request('/account',{action:logout?'logout':'login'})
    resetLimitsCache()
    if(config===origin){
      account=info
      if(!logout&&info.state==='pending')$('connection').close()
    }
  }catch(e){if(config===origin){$('accountProblem').textContent=e.message;$('accountProblem').hidden=false}}
  finally{if(accountRequest===task)accountRequest=null;render()}
}
document.addEventListener('visibilitychange',loadOverviewLimits)
$('connection').addEventListener('close',loadOverviewLimits)
$('account').onclick=manageLogin
$('verify').onclick=()=>transport({login:true})
function selectTab(tab){
  if($('sections')?.open)$('sections').close()
  if(tab===tabName())return
  files=tab==='files';secretsTab=tab==='secrets';scriptsTab=tab==='scripts'
  if(files)resetFileBrowser()
  if(typeof notifier!=='undefined'&&notifier)notifier.activeChanged(current,current?chatId():null,Boolean(current&&!files&&!secretsTab&&!scriptsTab))
  resetView();render();refreshView()
}
// Android system back and the desktop shortcut follow the same route as
// the toolbar. Handle Escape before native dialog dismissal so repeated
// back actions cannot skip an intermediate page.
window.chatOverviewBack=()=>{
  if($('connection').open){
    if(!config||document.querySelector('dialog[open]:not(#connection):not(#sections)'))return false
    backInSettings()
    return true
  }
  if($('sections').open&&$('chatDialog').open){
    $('chatDialog').close()
    return true
  }
  if(document.querySelector('dialog[open]:not(#sections)'))return false
  if($('sections').open)backInOverview()
  else if($('moreChat').getAttribute('aria-expanded')==='true'){
    $('moreChat').setAttribute('aria-expanded','false')
    $('moreChat').focus()
  }
  else if(project()&&tabName()!=='history')openChatOverview()
  else if(project()||composingNewChat)$('backToList').click()
  else return false
  return true
}
document.addEventListener('keydown',event=>{
  if(event.defaultPrevented||event.isComposing)return
  if(event.key!=='Escape'&&!(event.altKey&&event.key==='ArrowLeft'))return
  if(document.querySelector('dialog[open]:not(#sections):not(#connection)'))return
  if(event.repeat){
    if($('sections').open||$('connection').open)event.preventDefault()
    return
  }
  if(window.chatOverviewBack())event.preventDefault()
})
$('title').onclick=()=>openChatOverview()
$('sectionRename').onclick=()=>$('editChat').click()
$('filesTab').onclick=()=>selectTab('files')
$('secretsTab').onclick=()=>selectTab('secrets')
$('scriptsTab').onclick=()=>selectTab('scripts')
if($('contextUsage'))$('contextUsage').onclick=()=>openChatOverview('usage')

function formatCompactTokens(n){
  if(!Number.isFinite(n))return '–'
  if(n<1000)return Math.round(n).toLocaleString('de-DE')
  if(n<100000)return (n/1000).toLocaleString('de-DE',{maximumFractionDigits:1})+'k'
  if(n<1000000)return Math.round(n/1000).toLocaleString('de-DE')+'k'
  return (n/1000000).toLocaleString('de-DE',{maximumFractionDigits:2})+'M'
}
function renderContextUsage(chat){
  const btn=$('contextUsage')
  if(!btn)return
  const ctx=chat?.contextUsage
  if(!ctx||!Number.isFinite(ctx.used)){
    btn.hidden=true
    return
  }
  const pct=Number.isFinite(ctx.percent)?ctx.percent:null
  const level=pct==null?'':pct>=90?'high':pct>=70?'warn':''
  btn.hidden=false
  btn.className='context-usage'+(level?' '+level:'')
  const parts=[]
  if(pct!=null){
    const bar=el('span','','context-bar')
    const fill=el('span','','context-fill'+(level?' '+level:''))
    fill.style.width=Math.max(0,Math.min(100,Math.round(pct)))+'%'
    bar.append(fill)
    parts.push(bar)
  }
  const prefix=ctx.estimated?'~':''
  const label=pct!=null&&Number.isFinite(ctx.size)
    ? prefix+Math.round(pct)+' % Kontext · '+formatCompactTokens(ctx.used)+' / '+formatCompactTokens(ctx.size)
    : prefix+formatCompactTokens(ctx.used)+' Token Kontext'
  parts.push(el('span',label,'context-label'))
  btn.replaceChildren(...parts)
  const exactUsed=ctx.used.toLocaleString('de-DE')
  const exactSize=Number.isFinite(ctx.size)?ctx.size.toLocaleString('de-DE'):null
  const approxNote=ctx.estimated||ctx.sizeEstimated?' (geschätzt)':''
  btn.title=exactSize
    ? 'Kontextfenster'+approxNote+': '+exactUsed+' / '+exactSize+' Token ('+pct.toLocaleString('de-DE',{maximumFractionDigits:1})+' %) – Klicken für Token & Kosten'
    : 'Kontextfenster'+approxNote+': '+exactUsed+' Token – Klicken für Token & Kosten'
}
const USAGE_PROMPTS_PAGE=50
const deIntFormatter=typeof Intl!=='undefined'?new Intl.NumberFormat('de-DE'):null
const deDateTimeFormatter=typeof Intl!=='undefined'
  ?new Intl.DateTimeFormat('de-DE',{day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'})
  :null
const fmtDeInt=n=>deIntFormatter?deIntFormatter.format(n):n.toLocaleString('de-DE')
const fmtDeDateTime=ts=>deDateTimeFormatter?deDateTimeFormatter.format(new Date(ts*1000)):new Date(ts*1000).toLocaleString('de-DE')
// Some providers include cache reads in inputTokens. Check individual
// measurements because a chat can switch models between requests.
function uncachedInputTokens(data){
  let input=data?.totals?.inputTokens
  if(!Number.isFinite(input))return null
  for(const {usage:u} of data.prompts||[]){
    if(!u?.cachedReadTokens||u.inputTokens<u.cachedReadTokens||!Number.isFinite(u.outputTokens))continue
    const base=u.inputTokens+(u.cachedWriteTokens||0)+Math.max(u.outputTokens,u.thoughtTokens||0)
    if(u.totalTokens===base)input-=u.cachedReadTokens
  }
  return input
}
function formatPromptTokenBreakdown(u,cost){
  if(!u||typeof u!=='object')return []
  const fmt=fmtDeInt
  const parts=[]
  if(Number.isFinite(u.cachedReadTokens))parts.push('Cache gelesen: '+fmt(u.cachedReadTokens))
  if(Number.isFinite(cost?.uncachedInputTokens))parts.push('Eingabe ohne Cache: '+fmt(cost.uncachedInputTokens))
  else if(Number.isFinite(u.inputTokens))parts.push('Eingabe: '+fmt(u.inputTokens))
  if(Number.isFinite(u.cachedWriteTokens)&&u.cachedWriteTokens>0)parts.push('Cache geschrieben: '+fmt(u.cachedWriteTokens))
  if(Number.isFinite(u.outputTokens))parts.push('Ausgabe: '+fmt(u.outputTokens))
  if(Number.isFinite(u.thoughtTokens))parts.push('Reasoning: '+fmt(u.thoughtTokens))
  return parts
}
function promptReasonText(entry){
  if(typeof entry?.reason==='string'&&entry.reason)return entry.reason
  const purpose=entry?.purpose||'user'
  const tools=Number.isFinite(entry?.toolCalls)?entry.toolCalls:0
  const labels={
    user:'Antwort auf Nutzereingabe',
    steer:'Umleitung (Steer)',
    queue:'Warteschlange',
    followup:'Antwort auf Rückfrage',
    suggestion:'Vorschlag nächste Chateingabe',
    title_and_suggestion:'Titel & Vorschlag nächste Eingabe',
    title:'Chat-Titel generieren',
    compaction:'Compaction'
  }
  let base=labels[purpose]||labels.user
  if((purpose==='user'||purpose==='steer'||purpose==='queue'||purpose==='followup')&&tools>0){
    const lead={user:'Nutzereingabe',steer:'Umleitung (Steer)',queue:'Warteschlange',followup:'Antwort auf Rückfrage'}[purpose]
    base=lead+' · inkl. '+tools+' '+(tools===1?'Tool-Aufruf':'Tool-Aufrufe')
  }
  if(entry?.compacted&&purpose!=='compaction')base+=' · inkl. Compaction'
  return base
}
function isMetaPurpose(purpose){
  return purpose==='suggestion'||purpose==='title_and_suggestion'||purpose==='title'||purpose==='compaction'
}

function formatUsd(usd){
  if(!Number.isFinite(usd))return '–'
  if(usd===0)return '0,00 $'
  if(usd>0&&usd<0.001)return '< 0,001 $'
  if(usd<0.01)return usd.toLocaleString('de-DE',{minimumFractionDigits:3,maximumFractionDigits:3})+' $'
  return usd.toLocaleString('de-DE',{minimumFractionDigits:2,maximumFractionDigits:2})+' $'
}
function formatBudgetPercent(pct){
  if(!Number.isFinite(pct))return '–'
  if(pct===0)return '0 %'
  if(pct>0&&pct<0.1)return '< 0,1 %'
  if(pct<10)return '~'+pct.toLocaleString('de-DE',{minimumFractionDigits:1,maximumFractionDigits:1})+' %'
  return '~'+Math.round(pct).toLocaleString('de-DE')+' %'
}
function budgetSourceNote(provider){
  const weekly=Math.round(provider.estimatedWeeklyUsd).toLocaleString('de-DE')+' $/Woche'
  const details=[]
  if(provider.plan)details.push(provider.plan)
  details.push('≈ '+weekly)
  const detailText=details.join(' · ')
  if(provider.source==='calibrated'){
    const weeks=Number.isFinite(provider.calibratedWeeks)?provider.calibratedWeeks:0
    if(weeks>1){
      return 'Kalibriert aus '+weeks+' Wochenfenstern ('+detailText+')'
    }
    if(provider.calibratedFromHistory){
      return 'Kalibriert aus früherem Wochenfenster ('+detailText+')'
    }
    return 'Kalibriert aus aktuellem Wochenfenster ('+detailText+')'
  }
  if(provider.source==='plan'){
    return 'Heuristik für '+provider.plan+' (≈ '+weekly+' API-Äquivalent)'
  }
  return 'Heuristik ohne Abo-Abfrage (Annahme ≈ '+weekly+' · Kontingente aktualisieren für Plan)'
}
function usageDetailNodes(data,p,onChat,limit,onMore,onPrompt){
  const nodes=[]
  const fmt=n=>n==null?'–':fmtDeInt(n)
  const activeCid=chatId()
  const activeAuth=p?.chats?.find(c=>c.id===data.chatId)?.auth||p?.auth
  const isChatScope=data.scope!=='project'
  const cards=el('div','','usage-cards')
  const cost=data.cost||{}
  const weekly=data.weeklyBudget||{}
  const providers=Array.isArray(weekly.providers)?weekly.providers:[]
  const apiOnly=!providers.length&&(weekly.apiKeyUsd>0||activeAuth==='api-key'||activeAuth==='gemini-api-key'||activeAuth==='mistral-api-key')

  if(providers.length){
    for(const prov of providers){
      const card=el('div','','usage-card')
      const head=el('div','','usage-card-head')
      const provTitle=prov.poolLabel&&!String(prov.label||'').includes(prov.poolLabel)
        ? prov.label+' · '+prov.poolLabel
        : prov.label
      const cardTitle=providers.length>1
        ? 'Wochenbudget · '+provTitle
        : (prov.poolLabel ? 'Wochenbudget · '+prov.poolLabel : 'Wochenbudget (Heuristik)')
      head.append(el('span',cardTitle,'usage-card-label'))
      if(prov.plan)head.append(el('span',prov.plan,'quota-badge'))
      card.append(head)
      const pct=Number.isFinite(prov.percent)?prov.percent:null
      const level=pct==null?'':pct>=90?'high':pct>=70?'warn':''
      card.append(el('strong',formatBudgetPercent(pct),'usage-card-value'+(level?' '+level:'')))
      if(pct!=null){
        const bar=el('div','','quota-bar')
        const fill=el('div','','quota-fill'+(level?' '+level:''))
        fill.style.width=Math.max(0,Math.min(100,Math.round(pct)))+'%'
        bar.append(fill)
        card.append(bar)
      }
      if(pct!=null&&pct>100){
        const mult=(pct/100).toLocaleString('de-DE',{minimumFractionDigits:1,maximumFractionDigits:1})
        card.append(el('p','Entspricht ca. '+mult+' Wochenbudgets insgesamt.','quota-note'))
      }
      if(Number.isFinite(prov.windowUsd)&&Math.abs(prov.windowUsd-(prov.usd||0))>0.0005){
        card.append(el('p','Aktuelles Wochenfenster: '+formatBudgetPercent(prov.windowPercent)+' (≈ '+formatUsd(prov.windowUsd)+')','quota-note'))
      }
      card.append(el('p',budgetSourceNote(prov),'quota-note'))
      cards.append(card)
    }
  }else if(apiOnly){
    const apiCard=el('div','','usage-card')
    const head=el('div','','usage-card-head')
    head.append(el('span','Wochenbudget','usage-card-label'),el('span','API-Key','quota-badge'))
    apiCard.append(head)
    apiCard.append(el('strong','Nach Verbrauch','usage-card-value'))
    apiCard.append(el('p','Direkte API-Abrechnung – kein Abo-Wochenbudget.','quota-note'))
    cards.append(apiCard)
  }
  if(providers.length||apiOnly)nodes.push(cards)
  const notes=[data.measured+' von '+data.prompts.length+' Anfragen mit Messwert.']
  if(cost.unpricedPrompts)notes.push(cost.unpricedPrompts+' davon ohne Preisschätzung.')
  notes.push('API-Preise und Wochenbudget sind Schätzungen. Reasoning kann in der Ausgabe enthalten sein.')
  nodes.push(el('p',notes.join(' '),'quota-note'))
  const row=(label,value)=>{
    const line=el('div','','file metric')
    line.append(el('span',label),el('b',value))
    nodes.push(line)
  }
  if(!isChatScope){
    row('VM-Laufzeit',fmt(Math.round(data.vmSeconds/60))+' min')
    row('Angefangene VM-Stunden',fmt(data.vmHours))
  }

  const totalTok=Number.isFinite(data.totals?.totalTokens)&&data.totals.totalTokens>0?data.totals.totalTokens:null
  if(!isChatScope&&Array.isArray(data.chats)&&data.chats.length){
    nodes.push(el('h2','Pro Chat'))
    const list=el('div','','usage-chat-list')
    for(const c of data.chats){
      const btn=el('button','','usage-chat-row'+(c.chatId===activeCid?' current':''))
      btn.type='button'
      const left=el('div','','usage-chat-left')
      const titleRow=el('div','','usage-chat-title')
      titleRow.append(el('span',c.name||(c.chatId==='main'?'Hauptchat':c.chatId)))
      if(c.chatId===activeCid)titleRow.append(el('span','aktuell','quota-badge'))
      left.append(titleRow,el('span',c.measured+' / '+c.prompts+' gemessen','metric-sub'))
      const right=el('div','','metric-right')
      right.append(el('b',c.totalTokens!=null?fmt(c.totalTokens)+' Token':'Keine Messung'))
      const subParts=[]
      if(c.costUsd!=null)subParts.push('≈ '+formatUsd(c.costUsd))
      if(c.weeklyBudgetPercent!=null)subParts.push(formatBudgetPercent(c.weeklyBudgetPercent)+' Woche')
      if(subParts.length)right.append(el('span',subParts.join(' · '),'metric-sub'))
      btn.append(left,right)
      btn.onclick=()=>onChat(c.chatId)
      list.append(btn)
    }
    nodes.push(list)
  }

  if(Array.isArray(data.byPurpose)&&data.byPurpose.length){
    nodes.push(el('h2','Nach Benutzungsart'))
    for(const b of data.byPurpose){
      const item=el('div','','metric usage-prompt')
      const top=el('div','','file usage-prompt-top')
      const left=el('div','','usage-prompt-left')
      const badgeCls='usage-reason'+(isMetaPurpose(b.purpose)?' meta':b.purpose==='user_tools'?' tools':'')
      const stats=el('div','','usage-group-head')
      if(totalTok&&Number.isFinite(b.totalTokens)&&data.byPurpose.length>1){
        stats.append(el('span',Math.round((b.totalTokens/totalTok)*100)+' %','quota-badge'))
      }
      stats.append(el('span',b.measured+' / '+b.prompts+' gemessen','metric-sub'))
      left.append(el('span',b.label||b.purpose,badgeCls),stats)
      const right=el('div','','metric-right')
      right.append(el('b',b.totalTokens!=null?fmt(b.totalTokens)+' Token':'Keine Messung'))
      const subParts=[]
      if(b.costUsd!=null)subParts.push('≈ '+formatUsd(b.costUsd))
      if(b.weeklyBudgetPercent!=null)subParts.push(formatBudgetPercent(b.weeklyBudgetPercent)+' Woche')
      if(subParts.length)right.append(el('span',subParts.join(' · '),'metric-sub'))
      top.append(left,right)
      item.append(top)
      nodes.push(item)
    }
  }

  nodes.push(el('h2','Einzelne Anfragen'))
  const multiChat=!isChatScope&&Array.isArray(data.chats)&&data.chats.length>1
  const allPrompts=Array.isArray(data.prompts)?data.prompts:[]
  if(!allPrompts.length){
    nodes.push(el('p',isChatScope?'Noch keine Anfragen in diesem Chat.':'Noch keine Anfragen in diesem Projekt.','quota-note'))
  }
  const visibleCount=Math.min(allPrompts.length,limit)
  for(let idx=allPrompts.length-1;idx>=allPrompts.length-visibleCount;idx--){
    const entry=allPrompts[idx]
    const item=el('button','','metric usage-prompt')
    item.type='button'
    const top=el('div','','file usage-prompt-top')
    const left=el('div','','usage-prompt-left')
    const labelParts=[entry.model||'Standardmodell']
    if(entry.cost?.fallback)labelParts.push('Ersatztarif '+entry.cost.rateModel)
    if(multiChat)labelParts.push(entry.chatName||(entry.chatId==='main'?'Hauptchat':entry.chatId))
    left.append(el('span',labelParts.join(' · '),'usage-prompt-meta'),el('span',fmtDeDateTime(entry.time),'metric-sub'))
    const reasonCls='usage-reason'+(isMetaPurpose(entry.purpose)?' meta':entry.toolCalls>0?' tools':'')
    left.append(el('span',promptReasonText(entry),reasonCls))
    const right=el('div','','metric-right')
    right.append(el('b',entry.usage?fmt(entry.usage.totalTokens)+' Token':'Keine Messung'))
    const subParts=[]
    if(entry.cost?.usd!=null)subParts.push('≈ '+formatUsd(entry.cost.usd))
    if(entry.weeklyBudgetPercent!=null)subParts.push(formatBudgetPercent(entry.weeklyBudgetPercent)+' Woche')
    if(subParts.length)right.append(el('span',subParts.join(' · '),'metric-sub'))
    top.append(left,right)
    item.append(top)
    const breakdown=formatPromptTokenBreakdown(entry.usage,entry.cost)
    if(breakdown.length){
      const bd=el('div','','usage-breakdown')
      for(const part of breakdown)bd.append(el('span',part,'usage-token-part'))
      item.append(bd)
    }
    if(typeof onPrompt==='function'){
      item.onclick=()=>onPrompt(entry)
    }
    nodes.push(item)
  }
  if(allPrompts.length>visibleCount){
    const remaining=allPrompts.length-visibleCount
    const moreBtn=el('button','Weitere Anfragen anzeigen ('+fmt(remaining)+' weitere)','usage-more-btn')
    moreBtn.type='button'
    moreBtn.onclick=onMore
    nodes.push(moreBtn)
  }
  return nodes
}

function formatBytes(bytes){
  if(!Number.isFinite(bytes))return '–'
  if(bytes<1024)return bytes+' B'
  if(bytes<1048576)return (bytes/1024).toFixed(bytes<10240?1:0).replace('.',',')+' KB'
  return (bytes/1048576).toFixed(1).replace('.',',')+' MB'
}
function fileBadge(path){
  const name=path.split('/').pop()||''
  const dot=name.lastIndexOf('.')
  const ext=dot>0?name.slice(dot+1).toLowerCase():''
  if(['png','jpg','jpeg','gif','webp','bmp','ico'].includes(ext))return 'IMG'
  if(['md','markdown','mdx'].includes(ext))return 'MD'
  if(ext&&ext.length<=4)return ext.toUpperCase()
  return 'FILE'
}
function shortWorktreeId(id){
  if(!id)return ''
  return id.length>10?id.slice(0,8)+'…':id
}
function extractWorktreeIds(filesObj,serverWorktrees){
  const ids=new Set()
  if(Array.isArray(serverWorktrees)){
    for(const id of serverWorktrees)if(typeof id==='string'&&id&&id!=='.git')ids.add(id)
  }
  for(const path of Object.keys(filesObj||{})){
    if(path.startsWith('worktrees/')){
      const seg=path.split('/')[1]
      if(seg&&seg!=='.git')ids.add(seg)
    }
  }
  return [...ids].sort((a,b)=>a.localeCompare(b))
}
function describeWorktreeScope(p,scope,activeChatId){
  const chats=p?.chats||[]
  if(scope==='all'){
    return {
      id:'all',
      label:'Alle Worktrees & Workspace',
      path:'workspace + worktrees',
      fullPath:'/home/runner',
      badge:'Alle Bereiche',
      isActive:false,
      isMain:false,
      isAll:true,
      isKnownChat:false,
      archived:false,
      shortId:'',
    }
  }
  if(scope==='main'){
    const mainChat=chats.find(c=>c.id==='main')
    const isActive=activeChatId==='main'
    return {
      id:'main',
      label:mainChat?.name||'Hauptchat',
      path:'workspace',
      fullPath:'/home/runner/workspace',
      badge:isActive?'Aktiver Chat':'Hauptchat',
      isActive,
      isMain:true,
      isAll:false,
      isKnownChat:true,
      archived:!!mainChat?.archived,
      shortId:'workspace',
    }
  }
  const chat=chats.find(c=>c.id===scope)
  const isActive=scope===activeChatId
  const shortId=shortWorktreeId(scope)
  return {
    id:scope,
    label:chat?.name||('Worktree '+shortId),
    path:'worktrees/'+shortId,
    fullPath:'/home/runner/worktrees/'+scope,
    badge:isActive?'Aktiver Chat':chat?(chat.archived?'Archivierter Chat':'Anderer Chat'):'Ohne Chat',
    isActive,
    isMain:false,
    isAll:false,
    isKnownChat:!!chat,
    archived:!!chat?.archived,
    shortId,
  }
}
function buildWorktreeScopes(p,activeChatId,worktreeIds,filesObj){
  const chats=p?.chats||[]
  const chatMap=new Map(chats.map(c=>[c.id,c]))
  const knownIds=new Set(extractWorktreeIds(filesObj,worktreeIds))
  const active=describeWorktreeScope(p,activeChatId||'main',activeChatId||'main')
  const others=[]
  if(active.id!=='main')others.push(describeWorktreeScope(p,'main',active.id))
  const knownChats=[]
  const unknownIds=[]
  for(const id of knownIds){
    if(id===active.id||id==='main')continue
    const chat=chatMap.get(id)
    if(chat)knownChats.push(chat)
    else unknownIds.push(id)
  }
  knownChats.sort((a,b)=>{
    if(!!a.archived!==!!b.archived)return a.archived?1:-1
    const diff=(b.lastReplyAt||0)-(a.lastReplyAt||0)
    if(diff)return diff
    return (a.name||'').localeCompare(b.name||'','de')
  })
  for(const c of knownChats)others.push(describeWorktreeScope(p,c.id,active.id))
  for(const id of unknownIds)others.push(describeWorktreeScope(p,id,active.id))
  const hasOtherWorktrees=others.length>0
  const allScope=hasOtherWorktrees?describeWorktreeScope(p,'all',active.id):null
  return {active,others,allScope,hasOtherWorktrees}
}
function scopeFilesForDisplay(filesObj,scope){
  const displayFiles={}
  const realPaths=new Set()
  const prefix=scope&&scope!=='main'&&scope!=='all'?'worktrees/'+scope+'/':''
  for(const [realPath,item] of Object.entries(filesObj||{})){
    if(scope==='main'){
      if(realPath.startsWith('worktrees/'))continue
      displayFiles[realPath]={...(item||{}),realPath}
      realPaths.add(realPath)
    }else if(prefix){
      if(!realPath.startsWith(prefix))continue
      const rel=realPath.slice(prefix.length)
      if(!rel)continue
      displayFiles[rel]={...(item||{}),realPath}
      realPaths.add(realPath)
    }else{
      displayFiles[realPath]={...(item||{}),realPath}
      realPaths.add(realPath)
    }
  }
  return {displayFiles,realPaths}
}
function worktreeFolderInfo(dirPath,p,activeChatId){
  if(!dirPath.startsWith('worktrees/'))return null
  const parts=dirPath.split('/')
  if(parts.length!==2)return null
  const cid=parts[1]
  const meta=describeWorktreeScope(p,cid,activeChatId)
  return {
    label:meta.label,
    hint:meta.isActive?'Aktiver Chat':meta.archived?'archiviert':meta.isKnownChat?meta.shortId:'ohne Chat',
    isActive:meta.isActive,
    title:meta.label+' ('+meta.fullPath+')',
  }
}
function buildFileTree(filesObj,query='',dirMeta=null){
  const needle=query.trim().toLowerCase()
  const root={name:'',path:'',dirs:new Map(),files:[],count:0}
  for(const [path,item] of Object.entries(filesObj||{})){
    let extraText=''
    if(needle&&dirMeta&&path.startsWith('worktrees/')){
      const seg=path.split('/')[1]
      const info=seg?dirMeta('worktrees/'+seg):null
      if(info?.label)extraText=info.label.toLowerCase()
    }
    if(needle&&!path.toLowerCase().includes(needle)&&(!extraText||!extraText.includes(needle)))continue
    const parts=path.split('/')
    let node=root
    node.count++
    for(let i=0;i<parts.length-1;i++){
      const part=parts[i]
      const dirPath=node.path?node.path+'/'+part:part
      if(!node.dirs.has(part))node.dirs.set(part,{name:part,path:dirPath,dirs:new Map(),files:[],count:0})
      node=node.dirs.get(part)
      node.count++
    }
    node.files.push({name:parts.at(-1),path,realPath:item?.realPath||path,size:item?.size||0,mtime:item?.mtime})
  }
  const sortNode=node=>{
    const dirs=[...node.dirs.values()].sort((a,b)=>{
      const infoA=dirMeta?dirMeta(a.path):null
      const infoB=dirMeta?dirMeta(b.path):null
      if(!!infoA?.isActive!==!!infoB?.isActive)return infoA?.isActive?-1:1
      const nameA=infoA?.label||a.name
      const nameB=infoB?.label||b.name
      return nameA.localeCompare(nameB,'de')
    })
    dirs.forEach(sortNode)
    node.sortedDirs=dirs
    node.files.sort((a,b)=>a.name.localeCompare(b.name,'de'))
    return node
  }
  return sortNode(root)
}
let fileBrowser={query:'',selectedPath:null,source:'snapshot',scope:null,files:{},worktrees:[],truncated:false,preview:null,openDirs:new Set(),initializedDirs:false,previewSeq:0}
function resetFileBrowser(){
  fileBrowser={query:'',selectedPath:null,source:'snapshot',scope:null,files:{},worktrees:[],truncated:false,preview:null,openDirs:new Set(),initializedDirs:false,previewSeq:0}
}
function selectFileScope(scope){
  const target=scope||chatId()
  if(filesScope()===target)return
  fileBrowser.scope=target
  fileBrowser.selectedPath=null
  fileBrowser.preview=null
  fileBrowser.openDirs=new Set()
  fileBrowser.initializedDirs=false
  lastView=''
  refreshView()
}
function readFileAsBase64(file){
  return new Promise((resolve,reject)=>{
    if(!file)return reject(Error('Bitte eine Datei auswählen.'))
    if(file.size===0)return reject(Error('Die gewählte Datei ist leer.'))
    if(file.size>512*1024)return reject(Error('Datei ist zu groß (maximal 512 KB).'))
    const reader=new FileReader()
    reader.onload=()=>{
      const result=String(reader.result||'')
      const idx=result.indexOf(',')
      resolve(idx>=0?result.slice(idx+1):'')
    }
    reader.onerror=()=>reject(Error('Datei konnte nicht gelesen werden.'))
    reader.readAsDataURL(file)
  })
}
async function downloadProjectFile(p,path,source,button){
  if(button)button.disabled=true
  try{
    const qs='path='+encodeURIComponent(path)+(source==='live'?'&source=live':'')
    await request('/'+p.id+'/download?'+qs,null,path.split('/').pop())
  }catch{}
  finally{if(button)button.disabled=false}
}
async function openFilePreview(p,path,source,displayPath=path){
  const seqId=++fileBrowser.previewSeq
  fileBrowser.selectedPath=path
  fileBrowser.preview={path,displayPath,source,loading:true,error:'',data:null,rawMode:false}
  paintFilesView(p,$('feed'))
  try{
    const data=await request('/'+p.id+'/file?path='+encodeURIComponent(path)+'&source='+encodeURIComponent(source))
    if(fileBrowser.previewSeq!==seqId||current!==p.id||!files)return
    fileBrowser.preview={path,displayPath,source,loading:false,error:'',data,rawMode:false}
    paintFilesView(p,$('feed'))
  }catch(e){
    if(fileBrowser.previewSeq!==seqId||current!==p.id||!files)return
    fileBrowser.preview={path,displayPath,source,loading:false,error:e.message,data:null,rawMode:false}
    paintFilesView(p,$('feed'))
  }
}
function renderFilesView(raw,p,feed){
  const wrapped=raw&&typeof raw==='object'&&'files' in raw&&typeof raw.files==='object'
  fileBrowser.source=wrapped?raw.source:'snapshot'
  fileBrowser.files=wrapped?raw.files:(raw||{})
  fileBrowser.worktrees=extractWorktreeIds(fileBrowser.files,wrapped?raw.worktrees:null)
  fileBrowser.truncated=wrapped?!!raw.truncated:false
  const scoped=scopeFilesForDisplay(fileBrowser.files,filesScope())
  if(!fileBrowser.initializedDirs){
    fileBrowser.initializedDirs=true
    const topDirs=new Set(Object.keys(scoped.displayFiles).filter(k=>k.includes('/')).map(k=>k.split('/')[0]))
    if(topDirs.size<=3){
      for(const d of topDirs)if(d!=='node_modules')fileBrowser.openDirs.add(d)
    }
  }
  if(fileBrowser.selectedPath&&!scoped.realPaths.has(fileBrowser.selectedPath)){
    fileBrowser.selectedPath=null
    fileBrowser.preview=null
  }
  paintFilesView(p,feed)
}
function paintFilesView(p,feed){
  const activeCid=chatId()
  const currentScope=filesScope()
  const meta=describeWorktreeScope(p,currentScope,activeCid)
  const scopes=buildWorktreeScopes(p,activeCid,fileBrowser.worktrees,fileBrowser.files)
  const scoped=scopeFilesForDisplay(fileBrowser.files,currentScope)
  const entries=Object.entries(scoped.displayFiles)

  const worktreeBar=el('div','','files-worktree-bar '+(meta.isActive?'is-active':meta.isAll?'is-all':'is-other'))
  const wtCurrent=el('div','','worktree-current')
  const wtPill=el('span',meta.badge,'worktree-pill '+(meta.isActive?'active':meta.isAll?'all':'other'))
  const wtTitle=el('strong',meta.label,'worktree-title')
  const wtPath=el('code',meta.path,'worktree-path')
  wtPath.title=meta.fullPath
  wtCurrent.append(wtPill,wtTitle,wtPath)
  worktreeBar.append(wtCurrent)

  if(scopes.hasOtherWorktrees||!meta.isActive){
    const wtControls=el('div','','worktree-controls')
    if(!meta.isActive){
      const backActive=el('button','Zum aktiven Chat','worktree-reset-btn')
      backActive.type='button'
      backActive.onclick=()=>selectFileScope(activeCid)
      wtControls.append(backActive)
    }
    if(scopes.hasOtherWorktrees){
      const pickerWrap=el('label','','worktree-picker')
      pickerWrap.append(el('span','Worktree','worktree-picker-label'))
      const sel=el('select','','worktree-select')
      sel.setAttribute('aria-label','Worktree auswählen')
      const activeGroup=document.createElement('optgroup')
      activeGroup.label='Aktiver Chat'
      const activeOpt=new Option(scopes.active.label+(scopes.active.isMain?' · workspace':''),scopes.active.id)
      activeGroup.append(activeOpt)
      sel.append(activeGroup)
      if(scopes.others.length){
        const otherGroup=document.createElement('optgroup')
        otherGroup.label='Weitere Worktrees'
        for(const item of scopes.others){
          const suffix=item.isMain?' · workspace':item.archived?' (archiviert)':!item.isKnownChat?' (ohne Chat)':''
          otherGroup.append(new Option(item.label+suffix,item.id))
        }
        sel.append(otherGroup)
      }
      if(scopes.allScope){
        const allGroup=document.createElement('optgroup')
        allGroup.label='Gesamtansicht'
        allGroup.append(new Option(scopes.allScope.label,scopes.allScope.id))
        sel.append(allGroup)
      }
      if(![...sel.options].some(o=>o.value===currentScope)){
        sel.append(new Option(meta.label,meta.id))
      }
      sel.value=currentScope
      sel.onchange=()=>selectFileScope(sel.value)
      pickerWrap.append(sel)
      wtControls.append(pickerWrap)
    }
    worktreeBar.append(wtControls)
  }

  const totalBytes=entries.reduce((sum,[,item])=>sum+(item.size||0),0)
  const toolbar=el('div','','files-toolbar')
  const badge=el('span',fileBrowser.source==='live'?'Live auf der VM':'Letzte Sicherung','source-badge'+(fileBrowser.source==='live'?' live':''))
  const summary=el('span',entries.length.toLocaleString('de-DE')+' '+(entries.length===1?'Datei':'Dateien')+' · '+formatBytes(totalBytes)+(fileBrowser.truncated?' (begrenzt)':''),'files-summary')
  const search=el('input','','files-search')
  search.type='search'
  search.placeholder='Dateien filtern …'
  search.setAttribute('aria-label','Dateien filtern')
  search.value=fileBrowser.query
  const reloadBtn=el('button','↻','icon-btn')
  reloadBtn.type='button'
  reloadBtn.title='Dateiliste aktualisieren'
  reloadBtn.setAttribute('aria-label','Dateiliste aktualisieren')
  reloadBtn.onclick=()=>{lastView='';refreshView()}
  toolbar.append(badge,summary)
  if(entries.length)toolbar.append(search)
  toolbar.append(reloadBtn)

  if(!entries.length){
    let title,desc
    if(!meta.isMain&&!meta.isAll){
      title='Noch keine Dateien in diesem Worktree'
      desc='Für „'+meta.label+'“ gibt es '+(fileBrowser.source==='live'?'auf der VM':'in der letzten Sicherung')+' noch keine Dateien im Worktree.'+(scopes.hasOtherWorktrees?' Wähle oben bei Bedarf einen anderen Worktree aus.':'')
    }else{
      title=fileBrowser.source==='live'?'Noch keine Dateien im Workspace':'Keine gesicherten Dateien'
      desc=fileBrowser.source==='live'?'Sobald der Agent Dateien erstellt, erscheinen sie hier live.':'Starte die VM oder sichere das Projekt beim Stoppen.'
    }
    feed.replaceChildren(worktreeBar,toolbar,empty(title,desc))
    return
  }

  const split=el('div','','files-split'+(fileBrowser.selectedPath?' has-preview':''))
  const treePane=el('div','','files-tree')
  const treeScroll=el('div','','files-tree-scroll')
  treePane.append(treeScroll)
  const previewPane=el('div','','files-preview')
  split.append(treePane,previewPane)
  const dirMeta=currentScope==='all'?dirPath=>worktreeFolderInfo(dirPath,p,activeCid):null

  function renderTreeNodes(){
    const tree=buildFileTree(scoped.displayFiles,fileBrowser.query,dirMeta)
    if(!tree.count){
      treeScroll.replaceChildren(el('p','Keine passenden Dateien gefunden.','muted-note'))
      return
    }
    const searching=!!fileBrowser.query.trim()
    function buildBranch(node){
      const frag=document.createDocumentFragment()
      for(const dir of node.sortedDirs){
        const open=searching||fileBrowser.openDirs.has(dir.path)
        const wtInfo=dirMeta?dirMeta(dir.path):null
        const wrap=el('div','','tree-dir')
        const btn=el('button','','tree-dir-btn'+(wtInfo?.isActive?' is-active-worktree':''))
        btn.type='button'
        btn.setAttribute('aria-expanded',String(open))
        if(wtInfo?.title)btn.title=wtInfo.title
        btn.append(el('span',open?'▾':'▸','chev'),el('span',wtInfo?wtInfo.label:dir.name,'folder-name'))
        if(wtInfo?.hint)btn.append(el('span',wtInfo.hint,'folder-tag'+(wtInfo.isActive?' active':'')))
        btn.append(el('span',String(dir.count),'folder-count'))
        btn.onclick=()=>{
          if(fileBrowser.openDirs.has(dir.path))fileBrowser.openDirs.delete(dir.path)
          else fileBrowser.openDirs.add(dir.path)
          renderTreeNodes()
        }
        wrap.append(btn)
        if(open){
          const kids=el('div','','tree-children')
          kids.append(buildBranch(dir))
          wrap.append(kids)
        }
        frag.append(wrap)
      }
      for(const file of node.files){
        const row=el('div','','tree-file-row'+(fileBrowser.selectedPath===file.realPath?' active':''))
        const openBtn=el('button','','tree-file-open')
        openBtn.type='button'
        openBtn.title=file.realPath
        openBtn.append(el('span',fileBadge(file.path),'file-badge'),el('span',file.name,'file-name'),el('span',formatBytes(file.size),'file-size'))
        openBtn.onclick=()=>openFilePreview(p,file.realPath,fileBrowser.source,file.path)
        const dlBtn=el('button','↓','tree-dl')
        dlBtn.type='button'
        dlBtn.title='Herunterladen'
        dlBtn.setAttribute('aria-label',file.name+' herunterladen')
        dlBtn.onclick=e=>{e.stopPropagation();downloadProjectFile(p,file.realPath,fileBrowser.source,dlBtn)}
        row.append(openBtn,dlBtn)
        frag.append(row)
      }
      return frag
    }
    treeScroll.replaceChildren(buildBranch(tree))
  }
  search.oninput=()=>{fileBrowser.query=search.value;renderTreeNodes()}
  renderTreeNodes()

  const pv=fileBrowser.preview
  if(!pv){
    const ph=el('div','','preview-placeholder')
    ph.append(el('h3','Dateivorschau'),el('p','Wähle links eine Datei aus, um Text, Code, Markdown oder Bilder direkt anzuzeigen.'))
    previewPane.replaceChildren(ph)
  }else{
    const head=el('div','','preview-head')
    const backBtn=el('button','← Liste','preview-back')
    backBtn.type='button'
    backBtn.onclick=()=>{fileBrowser.selectedPath=null;fileBrowser.preview=null;paintFilesView(p,feed)}
    const pathLabel=el('span',pv.displayPath||pv.path,'preview-path')
    pathLabel.title=pv.path
    const actionsRow=el('div','','preview-actions')
    const dl=el('button','↓ Herunterladen')
    dl.type='button'
    dl.onclick=()=>downloadProjectFile(p,pv.path,pv.source,dl)
    head.append(backBtn,pathLabel)
    if(pv.data){
      const lines=pv.data.encoding==='utf8'?pv.data.content.split('\n').length:null
      head.append(el('span',formatBytes(pv.data.size)+(lines?' · '+lines.toLocaleString('de-DE')+' Zeilen':''),'preview-meta'))
      if(pv.data.kind==='markdown'){
        const toggle=el('button',pv.rawMode?'Vorschau':'Quelltext')
        toggle.type='button'
        toggle.onclick=()=>{pv.rawMode=!pv.rawMode;paintFilesView(p,feed)}
        actionsRow.append(toggle)
      }
      if(pv.data.encoding==='utf8'&&navigator.clipboard?.writeText){
        const copy=el('button','Kopieren')
        copy.type='button'
        copy.onclick=async()=>{
          try{await navigator.clipboard.writeText(pv.data.content);copy.textContent='Kopiert ✓';setTimeout(()=>{copy.textContent='Kopieren'},1500)}
          catch{}
        }
        actionsRow.append(copy)
      }
    }
    actionsRow.append(dl)
    head.append(actionsRow)

    const body=el('div','','preview-body')
    if(pv.loading){
      body.append(el('p','Datei wird geladen …','muted-note'))
    }else if(pv.error){
      body.append(el('div',pv.error,'inline-error'))
    }else if(pv.data){
      if(pv.data.truncated){
        body.append(el('div','Vorschau gekürzt (erste 256 KB). Für die vollständige Datei herunterladen.','preview-notice'))
      }
      if(pv.data.kind==='image'){
        const wrap=el('div','','preview-image-wrap')
        const img=el('img','','preview-image')
        img.src='data:'+pv.data.mime+';base64,'+pv.data.content
        img.alt=pv.displayPath||pv.path
        wrap.append(img)
        body.append(wrap)
      }else if(pv.data.kind==='markdown'&&!pv.rawMode){
        const art=el('article',pv.data.content,'preview-markdown')
        renderMessage(art)
        body.append(art)
      }else if(pv.data.encoding==='utf8'){
        const pre=el('pre','','code-view')
        const lines=pv.data.content.split('\n')
        const frag=document.createDocumentFragment()
        for(let i=0;i<lines.length;i++){
          const row=el('div','','code-line')
          row.append(el('span',String(i+1),'code-ln'),el('span',lines[i]||' ','code-txt'))
          frag.append(row)
        }
        pre.append(frag)
        body.append(pre)
      }else{
        const ph=el('div','','preview-placeholder')
        ph.append(
          el('h3',pv.data.kind==='too_large'?'Datei zu groß für die Vorschau':'Binärdatei'),
          el('p',pv.data.mime+' · '+formatBytes(pv.data.size)),
        )
        const bigDl=el('button','↓ Datei herunterladen','primary')
        bigDl.type='button'
        bigDl.onclick=()=>downloadProjectFile(p,pv.path,pv.source,bigDl)
        ph.append(bigDl)
        body.append(ph)
      }
    }
    previewPane.replaceChildren(head,body)
  }
  const focused=document.activeElement?.classList?.contains('files-search')
  const pos=focused?document.activeElement.selectionStart:null
  feed.replaceChildren(worktreeBar,toolbar,split)
  if(focused){search.focus();if(pos!=null)search.setSelectionRange(pos,pos)}
}

function grantDuration(parent,caption='Freigabedauer '){
  const label=el('label',caption,'grant-duration')
  const select=el('select','')
  for(const [minutes,text] of [[15,'15 Minuten'],[60,'1 Stunde'],[240,'4 Stunden'],[1440,'24 Stunden'],[0,'Unbefristet']]){
    const option=el('option',text)
    option.value=String(minutes)
    select.append(option)
  }
  select.value='60'
  label.append(select)
  parent.append(label)
  return ()=>({durationMinutes:Number(select.value)})
}

function appendSecretBindings(parent,item,showEmpty=false){
  const scripts=item?.scripts||[]
  if(!scripts.length&&!showEmpty)return
  const block=el('div','','secret-bindings')
  block.append(el('b','Gebundene Skripte'))
  if(!scripts.length)block.append(el('span','Keine','secret-desc'))
  for(const script of scripts){
    const tag=el('span','','secret-binding')
    tag.append(el('code',typeof script==='string'?script:script.name))
    if(script.target)tag.append(el('span',script.target==='worker'?'Worker-VM':'Controller'))
    block.append(tag)
  }
  parent.append(block)
}

const secretAccessModes={selected:'Ausgewählte Projekte',all:'Alle Projekte',scripts:'Nur Skripte'}

function secretAccessPicker(parent,initial=null,currentProject=null){
  const picker=el('div','','secret-access-picker')
  const label=el('label','Wer darf dieses Secret anfragen?')
  const select=el('select','')
  const placeholder=el('option','Bitte auswählen …')
  placeholder.value=''
  select.append(placeholder)
  for(const [mode,title] of Object.entries(secretAccessModes)){
    if(currentProject&&mode==='scripts')continue
    const option=el('option',title)
    option.value=mode
    select.append(option)
  }
  select.value=initial?.mode||''
  label.append(select)
  const choices=el('div','','secret-projects')
  const checks=[]
  const available=new Map(projects.map(p=>[p.id,p.name]))
  if(currentProject)available.set(currentProject.id,currentProject.name)
  for(const [id,name] of available){
    const check=el('input','')
    check.type='checkbox'
    check.value=id
    check.disabled=id===currentProject?.id
    check.checked=check.disabled||!!initial?.projectIds?.includes(id)
    const projectLabel=el('label','')
    projectLabel.append(check,el('span',name+(check.disabled?' (dieses Projekt)':'')))
    choices.append(projectLabel)
    checks.push(check)
  }
  const hint=el('div','','secret-access-hint')
  select.onchange=()=>{
    choices.hidden=select.value!=='selected'
    hint.textContent=select.value==='scripts'
      ?'Kein Projekt kann das Secret direkt anfragen. Nur gebundene Skripte können es verwenden.'
      :'Die Auswahl bestimmt, wer Name und Beschreibung sieht. Für den Wert ist eine separate Freigabe nötig.'
  }
  select.onchange()
  picker.append(label,choices,hint)
  parent.append(picker)
  return ()=>{
    const mode=select.value
    if(!mode)throw Error('Bitte auswählen, wer das Secret anfragen darf.')
    if(mode!=='selected')return {mode}
    const projectIds=checks.filter(check=>check.checked).map(check=>check.value)
    if(!projectIds.length)throw Error('Bitte mindestens ein Projekt auswählen.')
    return {mode,projectIds}
  }
}

function updateGrantTime(node){
  const until=node.grantExpiresAt
  const minutes=Math.ceil((until*1000-Date.now())/60000)
  const left=minutes<60?minutes+' Min.':Math.floor(minutes/60)+' Std.'+(minutes%60?' '+minutes%60+' Min.':'')
  const date=new Date(until*1000).toLocaleString('de-DE',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})
  node.textContent=minutes>0?'Noch '+left+' · bis '+date:'Abgelaufen'
}

function grantEditor(parent,until,path,target,reload){
  const status=el('span','Unbefristet','secret-pill')
  if(until){
    status.className+=' grant-expiry'
    status.grantExpiresAt=until
    updateGrantTime(status)
  }
  const editor=el('details','','grant-editor')
  const controls=el('div','','secret-actions')
  const duration=grantDuration(controls,'Neue Dauer ab jetzt ')
  const save=el('button','Übernehmen')
  save.type='button'
  save.onclick=async()=>{
    save.disabled=true
    try{
      await request(path,{action:'set_duration',...target,...duration()})
      if(reload)await reload()
      lastView=''
      refresh()
    }catch(e){save.disabled=false;alert(e.message)}
  }
  controls.append(save)
  editor.append(el('summary','Dauer ändern'),controls)
  parent.append(status,editor)
}

function renderProjectSecretsView(data,p,feed){
  const wrap=el('div','','secrets-view')
  const dir=data.directory||'/home/runner/.secrets'
  const activeChatId=data.chatId||(typeof chatId==='function'?chatId():'main')
  const chatDir=data.chatDirectory||'/home/runner/.chat-secrets/'+activeChatId
  const chatMetaList=Array.isArray(data.chats)&&data.chats.length?data.chats:(p?.chats||[])
  const chatNameById=new Map(chatMetaList.map(c=>[c.id,c.name||(c.id==='main'?'Hauptchat':c.id)]))
  const activeChatName=chatNameById.get(activeChatId)||(activeChatId==='main'?'Hauptchat':activeChatId)
  const grantedSet=new Set(data.granted||[])
  const chatGranted=Array.isArray(data.chatGranted)?data.chatGranted:[]
  const chatGrantedSet=new Set(chatGranted)
  const available=data.available||[]
  const byName=new Map(available.map(item=>[item.name,item]))

  const banner=el('div','','secrets-banner')
  const info=el('p','')
  info.append(
    'Chat-Secrets liegen nur während aktiver Aufträge dieses Chats unter ',
    el('code',chatDir+'/<name>'),
    ' (0600) und werden danach wieder von der VM entfernt. Projekt-Secrets liegen unter ',
    el('code',dir+'/<name>'),
    ' – nie im Chatverlauf und nie in der Storage Box.'
  )
  const pill=el('span',data.vmRunning?'VM aktiv · Sofort synchronisiert':'VM aus · Übertragung beim Start','source-badge'+(data.vmRunning?' live':''))
  banner.append(info,pill)
  info.append(' Nach Ablauf endet nur die Freigabe. Das Secret bleibt auf dem Server gespeichert.')
  function editDuration(col,name,chatId){
    const scope=chatId?'chat:'+chatId:'project'
    const controls=el('div','','secret-actions')
    grantEditor(controls,data.secretExpiries?.[scope]?.[name],'/'+p.id+'/secrets',
      chatId?{name,scope:'chat',chatId}:{name,scope:'project'})
    col.append(controls)
  }
  wrap.append(banner)

  const chatSec=el('section','','secrets-section')
  chatSec.append(el('h3','Nur für diesen Chat („'+activeChatName+'“) ('+chatGrantedSet.size+')'))
  if(!chatGrantedSet.size){
    chatSec.append(el('p','Noch keine eigenen Secrets speziell für diesen Chat freigegeben.','muted-note'))
  }else{
    for(const name of chatGranted){
      const item=byName.get(name)
      const row=el('div','','secret-row')
      const col=el('div','','secret-info')
      const title=el('div','','secret-title')
      title.append(el('strong',name),el('span','Nur dieser Chat','secret-pill chat-scope'))
      if(item?.readonly)title.append(el('span','Server','secret-pill'))
      col.append(title)
      if(item?.description)col.append(el('div',item.description,'secret-desc'))
      const meta=el('div','','secret-meta')
      meta.append(el('code',chatDir+'/'+name))
      if(item){
        meta.append(el('span',formatBytes(item.size)))
      }else meta.append(el('span','Auf dem Server nicht mehr vorhanden'))
      col.append(meta)
      appendSecretBindings(col,item)
      editDuration(col,name,activeChatId)
      const acts=el('div','','secret-actions')
      if(navigator.clipboard?.writeText){
        const cp=el('button','Pfad kopieren')
        cp.type='button'
        cp.onclick=async()=>{
          try{await navigator.clipboard.writeText(chatDir+'/'+name);cp.textContent='Kopiert ✓';setTimeout(()=>{cp.textContent='Pfad kopieren'},1400)}
          catch{}
        }
        acts.append(cp)
      }
      const promotion=el('details','','grant-editor')
      promotion.append(el('summary','Projektweit freigeben'))
      const promotionControls=el('div','','secret-actions')
      const duration=grantDuration(promotionControls)
      const promote=el('button','Für alle Chats freigeben')
      promotionControls.append(promote)
      promotion.append(el('small','Ersetzt die Chat-Freigaben dieses Secrets.'),promotionControls)
      promote.type='button'
      promote.onclick=async()=>{
        promote.disabled=true
        try{
          await request('/'+p.id+'/secrets',{action:'grant',...duration(),scope:'project',name})
          lastView=''
          refresh()
        }catch{promote.disabled=false}
      }
      const revoke=el('button','Entziehen','danger-btn')
      revoke.type='button'
      revoke.onclick=async()=>{
        revoke.disabled=true
        try{
          await request('/'+p.id+'/secrets',{action:'revoke',scope:'chat',chatId:activeChatId,name})
          lastView=''
          refresh()
        }catch{revoke.disabled=false}
      }
      acts.append(promotion,revoke)
      row.append(col,acts)
      chatSec.append(row)
    }
  }
  wrap.append(chatSec)

  const grantedSec=el('section','','secrets-section')
  grantedSec.append(el('h3','Für das ganze Projekt freigegeben ('+grantedSet.size+')'))
  if(!grantedSet.size){
    grantedSec.append(el('p','Noch keine Secrets projektweit freigegeben.','muted-note'))
  }else{
    for(const name of data.granted){
      const item=byName.get(name)
      const row=el('div','','secret-row')
      const col=el('div','','secret-info')
      const title=el('div','','secret-title')
      title.append(el('strong',name),el('span','Ganzes Projekt','secret-pill granted'))
      if(item?.readonly)title.append(el('span','Server','secret-pill'))
      col.append(title)
      if(item?.description)col.append(el('div',item.description,'secret-desc'))
      const meta=el('div','','secret-meta')
      meta.append(el('code',dir+'/'+name))
      if(item){
        meta.append(el('span',formatBytes(item.size)))
      }else meta.append(el('span','Auf dem Server nicht mehr vorhanden'))
      col.append(meta)
      appendSecretBindings(col,item)
      editDuration(col,name)
      const acts=el('div','','secret-actions')
      if(navigator.clipboard?.writeText){
        const cp=el('button','Pfad kopieren')
        cp.type='button'
        cp.onclick=async()=>{
          try{await navigator.clipboard.writeText(dir+'/'+name);cp.textContent='Kopiert ✓';setTimeout(()=>{cp.textContent='Pfad kopieren'},1400)}
          catch{}
        }
        acts.append(cp)
      }
      const revoke=el('button','Entziehen','danger-btn')
      revoke.type='button'
      revoke.onclick=async()=>{
        revoke.disabled=true
        try{
          await request('/'+p.id+'/secrets',{action:'revoke',scope:'project',name})
          lastView=''
          refresh()
        }catch{revoke.disabled=false}
      }
      acts.append(revoke)
      row.append(col,acts)
      grantedSec.append(row)
    }
  }
  wrap.append(grantedSec)

  const otherChatEntries=[]
  for(const [cid,names] of Object.entries(data.chatGrants||{})){
    if(cid===activeChatId||!Array.isArray(names)||!names.length)continue
    const cname=chatNameById.get(cid)||(cid==='main'?'Hauptchat':cid)
    for(const name of names){
      otherChatEntries.push({cid,cname,name})
    }
  }
  if(otherChatEntries.length){
    const otherSec=el('section','','secrets-section')
    otherSec.append(el('h3','In anderen Chats freigegeben ('+otherChatEntries.length+')'))
    for(const entry of otherChatEntries){
      const item=byName.get(entry.name)
      const row=el('div','','secret-row')
      const col=el('div','','secret-info')
      const title=el('div','','secret-title')
      title.append(el('strong',entry.name),el('span','Chat: '+entry.cname,'secret-pill chat-scope'))
      col.append(title)
      if(item?.description)col.append(el('div',item.description,'secret-desc'))
      appendSecretBindings(col,item)
      editDuration(col,entry.name,entry.cid)
      const acts=el('div','','secret-actions')
      const revoke=el('button','Entziehen','danger-btn')
      revoke.type='button'
      revoke.onclick=async()=>{
        revoke.disabled=true
        try{
          await request('/'+p.id+'/secrets',{action:'revoke',scope:'chat',chatId:entry.cid,name:entry.name})
          lastView=''
          refresh()
        }catch{revoke.disabled=false}
      }
      acts.append(revoke)
      row.append(col,acts)
      otherSec.append(row)
    }
    wrap.append(otherSec)
  }

  const ungranted=available.filter(item=>!grantedSet.has(item.name)&&!chatGrantedSet.has(item.name))
  const availSec=el('section','','secrets-section')
  availSec.append(el('h3','Weitere Server-Secrets ('+ungranted.length+')'))
  if(!ungranted.length){
    const note=el('p',available.length?'Alle Server-Secrets sind bereits für diesen Chat oder das Projekt freigegeben.':'Noch keine zentralen Server-Secrets hinterlegt.','muted-note')
    availSec.append(note)
  }else{
    for(const item of ungranted){
      const row=el('div','','secret-row')
      const col=el('div','','secret-info')
      const title=el('div','','secret-title')
      title.append(el('strong',item.name))
      if(item.readonly)title.append(el('span','Server','secret-pill'))
      col.append(title)
      if(item.description)col.append(el('div',item.description,'secret-desc'))
      const meta=el('div','','secret-meta')
      meta.append(el('span',formatBytes(item.size)))
      col.append(meta)
      appendSecretBindings(col,item)
      const grantControls=el('div','','secret-actions')
      const duration=grantDuration(grantControls)
      const grantChat=el('button','Für diesen Chat','primary')
      grantChat.type='button'
      grantChat.onclick=async()=>{
        grantChat.disabled=true
        try{
          await request('/'+p.id+'/secrets',{action:'grant',...duration(),scope:'chat',chatId:activeChatId,name:item.name})
          lastView=''
          refresh()
        }catch{grantChat.disabled=false}
      }
      const grantProj=el('button','Ganzes Projekt')
      grantProj.type='button'
      grantProj.onclick=async()=>{
        grantProj.disabled=true
        try{
          await request('/'+p.id+'/secrets',{action:'grant',...duration(),scope:'project',name:item.name})
          lastView=''
          refresh()
        }catch{grantProj.disabled=false}
      }
      grantControls.append(grantChat,grantProj)
      row.append(col,grantControls)
      availSec.append(row)
    }
  }
  const manageBtn=el('button','Server-Secrets in den Einstellungen verwalten')
  manageBtn.type='button'
  manageBtn.onclick=()=>{openSettings('secretsSettings');loadServerSecrets()}
  availSec.append(manageBtn)
  wrap.append(availSec)

  const form=el('form','','secret-form')
  form.append(el('h3','Neues Secret hinzufügen & freigeben'))
  const errBox=el('div','','inline-error')
  errBox.setAttribute('role','alert')
  errBox.hidden=true

  let createScope='chat'
  const scopeSwitch=el('div','','mode-switch')
  const scopeChatBtn=el('button','Nur für diesen Chat ('+activeChatName+')')
  const scopeProjBtn=el('button','Ganzes Projekt')
  scopeChatBtn.type=scopeProjBtn.type='button'
  scopeChatBtn.setAttribute('aria-pressed','true')
  scopeProjBtn.setAttribute('aria-pressed','false')
  scopeSwitch.append(scopeChatBtn,scopeProjBtn)

  const nameLabel=el('label','Name')
  const nameInput=el('input','')
  nameInput.required=true
  nameInput.maxLength=128
  nameInput.pattern='[A-Za-z0-9][A-Za-z0-9._\\-]*'
  nameInput.placeholder='github-token oder deploy.env'
  nameInput.autocomplete='off'
  nameLabel.append(nameInput)

  const descLabel=el('label','Beschreibung (optional)')
  const descInput=el('input','')
  descInput.maxLength=256
  descInput.placeholder='Kurzbeschreibung für dich und den Agenten'
  descInput.autocomplete='off'
  descLabel.append(descInput)

  let fileMode=false
  const switcher=el('div','','mode-switch')
  const textBtn=el('button','Text / Schlüssel'), fileBtn=el('button','Datei hochladen')
  textBtn.type=fileBtn.type='button'
  textBtn.setAttribute('aria-pressed','true')
  fileBtn.setAttribute('aria-pressed','false')
  switcher.append(textBtn,fileBtn)

  const textWrap=el('div','')
  const headRow=el('div','','secret-input-head')
  const valLabel=el('label','Wert')
  const revealBtn=el('button','Anzeigen','ghost-btn')
  revealBtn.type='button'
  headRow.append(valLabel,revealBtn)
  const valArea=el('textarea','','secret-masked')
  valArea.rows=3
  valArea.autocomplete='off'
  valArea.spellcheck=false
  valArea.placeholder='Geheimen Wert eingeben'
  revealBtn.onclick=()=>{
    const masked=valArea.classList.toggle('secret-masked')
    revealBtn.textContent=masked?'Anzeigen':'Verbergen'
  }
  textWrap.append(headRow,valArea)

  const fileWrap=el('div','')
  fileWrap.hidden=true
  const fLabel=el('label','Secret-Datei (max. 512 KB)')
  const fInput=el('input','')
  fInput.type='file'
  const fInfo=el('div','','muted-note')
  fInput.onchange=()=>{
    const f=fInput.files?.[0]
    fInfo.textContent=f?f.name+' ('+formatBytes(f.size)+')':''
    if(f&&!nameInput.value.trim()){
      const clean=f.name.replace(/[^A-Za-z0-9._-]/g,'-').replace(/^[.-]+/,'').slice(0,128)
      if(clean)nameInput.value=clean
    }
  }
  fLabel.append(fInput)
  fileWrap.append(fLabel,fInfo)

  textBtn.onclick=()=>{fileMode=false;textBtn.setAttribute('aria-pressed','true');fileBtn.setAttribute('aria-pressed','false');textWrap.hidden=false;fileWrap.hidden=true}
  fileBtn.onclick=()=>{fileMode=true;textBtn.setAttribute('aria-pressed','false');fileBtn.setAttribute('aria-pressed','true');textWrap.hidden=true;fileWrap.hidden=false}

  const actionsDiv=el('div','','secret-form-actions')
  const submit=el('button','Speichern & für Chat freigeben','primary')
  actionsDiv.append(submit)

  scopeChatBtn.onclick=()=>{
    createScope='chat'
    scopeChatBtn.setAttribute('aria-pressed','true')
    scopeProjBtn.setAttribute('aria-pressed','false')
    submit.textContent='Speichern & für Chat freigeben'
  }
  scopeProjBtn.onclick=()=>{
    createScope='project'
    scopeChatBtn.setAttribute('aria-pressed','false')
    scopeProjBtn.setAttribute('aria-pressed','true')
    submit.textContent='Speichern & für Projekt freigeben'
  }

  form.append(errBox,nameLabel,descLabel)
  const readAccess=secretAccessPicker(form,null,p)
  form.append(switcher,textWrap,fileWrap,scopeSwitch)
  const duration=grantDuration(form)
  form.append(actionsDiv)
  form.onsubmit=async e=>{
    e.preventDefault()
    errBox.hidden=true
    submit.disabled=true
    try{
      const name=nameInput.value.trim()
      const description=descInput.value.trim()
      let content, encoding='utf8'
      if(fileMode){
        content=await readFileAsBase64(fInput.files?.[0])
        encoding='base64'
      }else{
        content=valArea.value
        if(!content)throw Error('Bitte einen Wert eingeben.')
      }
      if(!data.supportsSecretAccess)throw Error('Bitte zuerst den Controller aktualisieren.')
      const payload={action:'create_and_grant',access:readAccess(),...duration(),scope:createScope,name,description,content,encoding}
      if(createScope==='chat')payload.chatId=activeChatId
      await request('/'+p.id+'/secrets',payload)
      valArea.value=''
      fInput.value=''
      lastView=''
      refresh()
    }catch(err){
      errBox.textContent=err.message
      errBox.hidden=false
      submit.disabled=false
    }
  }
  wrap.append(form)
  feed.replaceChildren(wrap)
}

function appendDecisionField(form,permission){
  const field=el('textarea')
  field.rows=2
  field.maxLength=1000
  field.placeholder='Begründung (optional)'
  field.setAttribute('aria-label',field.placeholder)
  form.append(field,el('small',permission
    ? 'Der Agent erhält deine Begründung nach der laufenden Antwort.'
    : 'Der Agent erhält deine Begründung bei Freigabe und Ablehnung. Keine Zugangsdaten eingeben.'))
  return ()=>{
    const reason=(field.value||'').trim()
    return reason ? {reason} : {}
  }
}

function renderSecretQuestion(form,p,q,agent){
  const req=q.secretRequest
  let scope=req.defaultScope==='project'?'project':'chat'
  const chatBase=(req.chatTargetPath||req.targetPath||('/home/runner/.chat-secrets/'+(q.chatId||'main')+'/'+req.name)).replace(/\/[^/]+$/,'')
  const projBase=(req.projectTargetPath||('/home/runner/.secrets/'+req.name)).replace(/\/[^/]+$/,'')

  form.replaceChildren(el('strong',agent+' fragt ein Secret an'))
  const card=el('div','','secret-request-card')
  const row1=el('p','')
  row1.append('Angefragtes Secret: ',el('code',req.name))
  const row2=el('p','Begründung: '+req.reason)
  const targetCode=el('code',scope==='chat'?chatBase+'/'+req.name:projBase+'/'+req.name)
  const row3=el('p','')
  row3.append('Ziel auf der VM: ',targetCode,' (0600)')
  const scopeNote=el('small','')
  const note=el('small','Nach Ablauf endet nur die Freigabe. Das Secret bleibt auf dem Server gespeichert. Der Wert erscheint nicht im Chatverlauf.')
  card.append(row1,row2)
  if(req.exists&&req.description)card.append(el('p','Server-Beschreibung: '+req.description))
  card.append(row3,scopeNote,note)
  form.append(card)

  const scopeSwitch=el('div','','mode-switch')
  const scopeChatBtn=el('button','Nur für diesen Chat')
  const scopeProjBtn=el('button','Ganzes Projekt')
  scopeChatBtn.type=scopeProjBtn.type='button'
  scopeSwitch.append(scopeChatBtn,scopeProjBtn)
  form.append(scopeSwitch)

  const fieldsWrap=el('div','','secret-form-fields')
  let mode=req.exists?'grant_existing':'create_and_grant'
  let readAccess, existingSelect=null, nameInput=null, descInput=null, valArea=null, fInput=null, fileMode=false

  const cancel=el('button','Ablehnen')
  cancel.type='button'
  const submit=el('button','','primary')

  function currentTargetName(){
    if(mode==='grant_existing')return (existingSelect?.value||req.name).trim()||req.name
    return (nameInput?.value||req.name).trim()||req.name
  }
  function syncScopeUI(){
    scopeChatBtn.setAttribute('aria-pressed',String(scope==='chat'))
    scopeProjBtn.setAttribute('aria-pressed',String(scope==='project'))
    const chosen=currentTargetName()
    targetCode.textContent=(scope==='chat'?chatBase:projBase)+'/'+chosen
    scopeNote.textContent=scope==='chat'
      ?'Wird nur während aktiver Aufträge dieses Chats auf der VM bereitgestellt und danach automatisch entfernt.'
      :'Steht allen Chats dieses Projekts für die gewählte Dauer zur Verfügung.'
    if(mode==='grant_existing'){
      submit.textContent=scope==='chat'?'Für diesen Chat freigeben':'Für dieses Projekt freigeben'
    }else{
      submit.textContent=scope==='chat'?'Speichern & für Chat freigeben':'Speichern & für Projekt freigeben'
    }
  }
  scopeChatBtn.onclick=()=>{scope='chat';syncScopeUI()}
  scopeProjBtn.onclick=()=>{scope='project';syncScopeUI()}

  if(!req.exists){
    fieldsWrap.append(el('p','„'+req.name+'“ ist noch nicht auf dem Controller hinterlegt. Du kannst es hier direkt sicher anlegen oder ein vorhandenes Secret zuordnen.'))
    const hasExisting=(req.available||[]).length>0
    const existingWrap=el('div','')
    const createWrap=el('div','')
    if(hasExisting){
      const modeSwitch=el('div','','mode-switch')
      const createBtn=el('button','Neu anlegen & freigeben')
      const pickBtn=el('button','Vorhandenes zuordnen')
      createBtn.type=pickBtn.type='button'
      createBtn.setAttribute('aria-pressed','true')
      pickBtn.setAttribute('aria-pressed','false')
      modeSwitch.append(createBtn,pickBtn)
      fieldsWrap.append(modeSwitch)
      existingWrap.hidden=true
      const selLabel=el('label','Vorhandenes Server-Secret')
      existingSelect=el('select','')
      for(const s of req.available){
        existingSelect.append(new Option(s.description?s.name+' – '+s.description:s.name,s.name))
      }
      existingSelect.onchange=syncScopeUI
      selLabel.append(existingSelect)
      existingWrap.append(selLabel)
      createBtn.onclick=()=>{mode='create_and_grant';createBtn.setAttribute('aria-pressed','true');pickBtn.setAttribute('aria-pressed','false');createWrap.hidden=false;existingWrap.hidden=true;syncScopeUI()}
      pickBtn.onclick=()=>{mode='grant_existing';createBtn.setAttribute('aria-pressed','false');pickBtn.setAttribute('aria-pressed','true');createWrap.hidden=true;existingWrap.hidden=false;syncScopeUI()}
    }
    const nLabel=el('label','Secret-Name')
    nameInput=el('input','')
    nameInput.type='text'
    nameInput.value=req.name
    nameInput.maxLength=128
    nameInput.pattern='[A-Za-z0-9][A-Za-z0-9._\\-]*'
    nameInput.oninput=syncScopeUI
    nLabel.append(nameInput)

    const dLabel=el('label','Beschreibung (optional)')
    descInput=el('input','')
    descInput.type='text'
    descInput.maxLength=256
    descInput.placeholder='Kurzbeschreibung'
    dLabel.append(descInput)

    const srcSwitch=el('div','','mode-switch')
    const txtBtn=el('button','Text / Schlüssel'), flBtn=el('button','Datei hochladen')
    txtBtn.type=flBtn.type='button'
    txtBtn.setAttribute('aria-pressed','true')
    flBtn.setAttribute('aria-pressed','false')
    srcSwitch.append(txtBtn,flBtn)

    const txtWrap=el('div','')
    const hRow=el('div','','secret-input-head')
    const vLabel=el('label','Geheimer Wert')
    const revBtn=el('button','Anzeigen','ghost-btn')
    revBtn.type='button'
    hRow.append(vLabel,revBtn)
    valArea=el('textarea','','secret-masked')
    valArea.rows=3
    valArea.autocomplete='off'
    valArea.spellcheck=false
    valArea.placeholder='Wert eingeben (landet nur im Controller-Speicher & auf der VM unter dem Zielpfad)'
    revBtn.onclick=()=>{
      const masked=valArea.classList.toggle('secret-masked')
      revBtn.textContent=masked?'Anzeigen':'Verbergen'
    }
    txtWrap.append(hRow,valArea)

    const flWrap=el('div','')
    flWrap.hidden=true
    const flLabel=el('label','Secret-Datei (max. 512 KB)')
    fInput=el('input','')
    fInput.type='file'
    const flInfo=el('div','','muted-note')
    fInput.onchange=()=>{const f=fInput.files?.[0];flInfo.textContent=f?f.name+' ('+formatBytes(f.size)+')':''}
    flLabel.append(fInput)
    flWrap.append(flLabel,flInfo)

    txtBtn.onclick=()=>{fileMode=false;txtBtn.setAttribute('aria-pressed','true');flBtn.setAttribute('aria-pressed','false');txtWrap.hidden=false;flWrap.hidden=true}
    flBtn.onclick=()=>{fileMode=true;txtBtn.setAttribute('aria-pressed','false');flBtn.setAttribute('aria-pressed','true');txtWrap.hidden=true;flWrap.hidden=false}

    createWrap.append(nLabel,dLabel)
    readAccess=secretAccessPicker(createWrap,null,p)
    createWrap.append(srcSwitch,txtWrap,flWrap)
    fieldsWrap.append(createWrap,existingWrap)
    form.append(fieldsWrap)
  }

  syncScopeUI()
  const duration=grantDuration(form)
  const warning=el('div','','questionError')
  warning.setAttribute('role','alert')
  const decisionReason=appendDecisionField(form,!!q.permission)
  form.append(warning,cancel,submit)

  async function respond(action){
    if(submit.disabled)return
    warning.textContent=''
    let content={}
    if(action==='accept'){
      try{
        if(mode==='grant_existing'){
          content={...duration(),mode:'grant_existing',name:existingSelect?existingSelect.value:req.name,scope}
        }else{
          const name=nameInput.value.trim()
          if(!name)throw Error('Bitte einen Secret-Namen angeben.')
          const description=descInput.value.trim()
          let value, encoding='utf8'
          if(fileMode){
            value=await readFileAsBase64(fInput.files?.[0])
            encoding='base64'
          }else{
            value=valArea.value
            if(!value)throw Error('Bitte einen Secret-Wert eingeben.')
          }
          if(!req.supportsSecretAccess)throw Error('Bitte zuerst den Controller aktualisieren.')
          content={...duration(),mode:'create_and_grant',access:readAccess(),name,description,content:value,encoding,scope}
        }
      }catch(e){
        warning.textContent=e.message
        return
      }
    }
    cancel.disabled=submit.disabled=true
    try{
      await request('/'+p.id+'/answer',{id:q.id,chatId:q.chatId,action,content,...decisionReason()})
      if(valArea)valArea.value=''
      refresh()
    }catch(e){
      warning.textContent=e.message
      cancel.disabled=submit.disabled=false
    }
  }
  cancel.onclick=()=>respond('cancel')
  form.onsubmit=e=>{e.preventDefault();respond('accept')}
}

function scriptSecretEnvName(name){
  let tok=String(name||'').replace(/[^A-Za-z0-9]+/g,'_').replace(/^_+|_+$/g,'').toUpperCase()
  if(!tok||/^\d/.test(tok))tok='S_'+tok
  return 'AI_SECRET_'+tok
}

function parseScriptArgs(raw){
  const text=String(raw||'').trim()
  if(!text)return []
  const args=[]
  let cur='', quote=null, esc=false
  for(const ch of text){
    if(esc){cur+=ch;esc=false;continue}
    if(ch==='\\'&&quote!=="'"){esc=true;continue}
    if(quote){
      if(ch===quote)quote=null
      else cur+=ch
    }else if(ch==='"'||ch==="'"){
      quote=ch
    }else if(/\s/.test(ch)){
      if(cur){args.push(cur);cur=''}
    }else{
      cur+=ch
    }
  }
  if(esc)cur+='\\'
  if(cur)args.push(cur)
  return args
}

function formatScriptPolicyParts(item){
  const parts=[]
  if(item?.target==='controller'){
    if(item.sandbox===false){
      parts.push('Ohne Sandbox')
    }else if(item.sandbox){
      const mode=item.nixDaemon
        ?'Sandbox (Nix-Daemon)'
        :item.storePathCount?'Sandbox ('+item.storePathCount+' Store-Pfade)':'Sandbox'
      parts.push(mode)
      if(item.network===false)parts.push('Offline')
    }
    if(item.readPaths?.length)parts.push('Lesen: '+item.readPaths.join(', '))
    if(item.writePaths?.length)parts.push('Schreiben: '+item.writePaths.join(', '))
  }
  if(item?.memoryMax)parts.push('RAM ≤ '+item.memoryMax)
  if(item?.cpuQuota)parts.push('CPU ≤ '+item.cpuQuota)
  if(item?.tasksMax!=null)parts.push('Tasks ≤ '+item.tasksMax)
  return parts
}

function renderScriptCodePreview(content){
  const box=el('details','','script-code-preview')
  box.append(el('summary','Skript-Inhalt anzeigen (schreibgeschützt, Nix)'),el('pre',content||''))
  return box
}

function formatRunTimestamp(ts){
  if(!ts)return '–'
  const d=new Date(ts*1000)
  return d.toLocaleString('de-DE',{day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'})
}

function formatRunSource(source,job){
  if(source==='cron')return job?'Cron · '+job:'Cron'
  if(source==='agent')return 'Agent'
  if(job)return 'Manuell · '+job
  return 'Manuell'
}

function formatRunStatusBadge(run){
  if(!run)return {text:'–',cls:''}
  if(run.status==='running')return {text:'Läuft …',cls:'running'}
  if(run.status==='timeout'||run.timedOut)return {text:'Zeitüberschreitung',cls:'err'}
  if(run.status==='interrupted')return {text:'Unterbrochen',cls:'paused'}
  if(run.status==='error')return {text:'Fehler',cls:'err'}
  if(run.status==='completed'||run.exitCode===0)return {text:'Exit 0',cls:'ok'}
  return {text:run.exitCode!=null?'Exit '+run.exitCode:'Fehlgeschlagen',cls:'err'}
}

function openTriggeredChat(projectId,chatIdTarget){
  if(!projectId)return
  if($('connection').open&&config)$('connection').close()
  select(projectId,chatIdTarget||'main')
  if(!projects.some(pr=>pr.id===projectId))refreshList()
}

function renderTriggerChips(triggers){
  if(!Array.isArray(triggers)||!triggers.length)return null
  const wrap=el('div','','script-run-triggers')
  wrap.append(el('span','Ausgelöste Chats:','muted-note'))
  for(const trig of triggers){
    const label=(trig.projectName||trig.projectId||'Projekt')+' · '+(trig.chatName||trig.chatId||'Chat')
    const btn=el('button',label+' →','script-trigger-link')
    btn.type='button'
    if(trig.promptPreview)btn.title=trig.promptPreview
    btn.onclick=()=>openTriggeredChat(trig.projectId,trig.chatId)
    wrap.append(btn)
  }
  return wrap
}

function renderScriptRunRow(run){
  const row=el('div','','secret-row')
  const col=el('div','','secret-info')
  const title=el('div','','secret-title')
  title.append(el('strong',run.script||'(unbekannt)'))
  const badge=formatRunStatusBadge(run)
  title.append(el('span',badge.text,'secret-pill '+badge.cls))
  title.append(el('span',formatRunSource(run.source,run.job),'secret-pill target'))
  if(run.target==='worker')title.append(el('span','Worker-VM','secret-pill'))
  col.append(title)

  const meta=el('div','','secret-meta')
  meta.append(el('span',formatRunTimestamp(run.startedAt)))
  if(Number.isFinite(run.durationMs))meta.append(el('span',(run.durationMs/1000).toFixed(2).replace('.',',')+' s'))
  if(run.projectName||run.project)meta.append(el('span','Projekt: '+(run.projectName||run.project)))
  if(run.args?.length)meta.append(el('span','Args: '+run.args.join(' ')))
  col.append(meta)

  if(run.error)col.append(el('div',run.error,'script-run-error'))
  const trigWrap=renderTriggerChips(run.triggers)
  if(trigWrap)col.append(trigWrap)

  row.append(col)
  if(run.stdout||run.stderr){
    const details=el('details','','script-run-log')
    details.append(el('summary','Ausgabe anzeigen'+(run.truncated?' (gekürzt)':'')))
    const parts=[]
    if(run.stdout)parts.push(run.stdout)
    if(run.stderr)parts.push('[stderr]\n'+run.stderr)
    details.append(el('pre',parts.join('\n'),'script-output'))
    row.append(details)
  }
  return row
}

function renderCronJobRow(job,onUpdated){
  const row=el('div','','secret-row')
  const col=el('div','','secret-info')
  const title=el('div','','secret-title')
  title.append(
    el('strong',job.name),
    el('code',job.schedule,'cron-schedule'),
    el('span',job.running?'Läuft …':job.enabled?'Aktiv':'Pausiert','secret-pill '+(job.running?'running':job.enabled?'ok':'paused'))
  )
  if(!job.scriptExists)title.append(el('span','Skript fehlt','secret-pill err'))
  col.append(title)
  if(job.description)col.append(el('div',job.description,'secret-desc'))
  const meta=el('div','','secret-meta')
  meta.append(el('span','Skript: '+job.script+' ('+(job.target==='worker'?'Worker-VM':'Controller')+')'))
  if(job.projectName||job.project)meta.append(el('span','Projekt: '+(job.projectName||job.project)))
  if(job.timezone)meta.append(el('span','Zeitzone: '+job.timezone))
  if(job.enabled&&job.nextRunAt)meta.append(el('span','Nächster Lauf: '+formatRunTimestamp(job.nextRunAt)))
  if(job.lastRun){
    const lb=formatRunStatusBadge(job.lastRun)
    meta.append(el('span','Zuletzt: '+formatRunTimestamp(job.lastRun.startedAt)+' ('+lb.text+')'))
  }else{
    meta.append(el('span','Noch nicht ausgeführt'))
  }
  col.append(meta)

  const acts=el('div','','secret-actions')
  const runBtn=el('button','Jetzt ausführen','primary')
  runBtn.type='button'
  runBtn.disabled=!job.scriptExists||job.running
  runBtn.onclick=async()=>{
    runBtn.disabled=true
    try{
      await request('/cron',{action:'run',name:job.name})
      if(onUpdated)onUpdated()
    }catch(e){
      runBtn.disabled=false
      alert(e.message)
    }
  }
  const toggleBtn=el('button',job.enabled?'Pausieren':'Aktivieren')
  toggleBtn.type='button'
  toggleBtn.onclick=async()=>{
    toggleBtn.disabled=true
    try{
      await request('/cron',{action:'toggle',name:job.name,enabled:!job.enabled})
      if(onUpdated)onUpdated()
    }catch(e){
      toggleBtn.disabled=false
      alert(e.message)
    }
  }
  acts.append(runBtn,toggleBtn)
  row.append(col,acts)
  return row
}

function renderScriptGrants(data,p,activeChatId,chatNameById){
  const current=[],project=[],others=[]
  const activeName=chatNameById.get(activeChatId)
  const approvalFor=(entry,cid)=>cid===activeChatId?entry.chatAutoApprove:data.chatOverrides?.[cid]?.[entry.name]

  function grantRow(entry,cid,approval,prefixes=[],exactArgs=[]){
    const row=el('div','','secret-row script-grants')
    const title=el('div','','secret-title')
    const scope=cid===null?'Projektstandard':cid===activeChatId?'Nur dieser Chat':'Chat „'+chatNameById.get(cid)+'“'
    title.append(el('strong',entry.name),el('span',scope,'secret-pill '+(cid===null?'granted':'chat-scope')))
    if(approval===false)title.append(el('span',prefixes.length||exactArgs.length?'Sonst mit Rückfrage':'Mit Rückfrage','secret-pill'))
    row.append(title)

    function addRule(label,body){
      const args=body.prefix
      const kind=!args?'all':body.action==='remove_exact'?'exact':'prefix'
      const target={name:entry.name,kind,args:args||[],...(cid===null?{}:{chatId:cid})}
      const timed=entry.timedGrants?.find(g=>g.chatId===cid&&g.kind===kind&&JSON.stringify(g.args)===JSON.stringify(target.args))
      const line=el('div','','script-grant-rule secret-actions')
      const value=el('div','','secret-meta')
      value.append(el('span',label,args?'':'secret-pill auto'))
      for(const arg of args||[])value.append(el('code',JSON.stringify(arg)))
      if(data.supportsDuration){
        grantEditor(value,timed?.expiresAt,'/'+p.id+'/scripts',target)
        body={action:'revoke_grant',...target}
      }
      const revoke=el('button','Entziehen','danger-btn')
      revoke.type='button'
      const description=args?label+' '+JSON.stringify(args):label
      revoke.setAttribute('aria-label',description+' für '+entry.name+' ('+scope+') entziehen')
      revoke.onclick=async()=>{
        revoke.disabled=true
        try{
          await request('/'+p.id+'/scripts',{name:entry.name,...body})
          lastView=''
          refresh()
        }catch{revoke.disabled=false}
      }
      line.append(value,revoke)
      row.append(line)
    }

    if(approval===true){
      const body=cid===null
        ? {action:'enable',autoApprove:false}
        : {action:'chat_approval',chatId:cid,autoApprove:entry.autoApprove?false:null}
      addRule('Alle Aufrufe ohne Rückfrage',body)
    }
    const target=cid===null?{}:{chatId:cid}
    for(const args of prefixes)addRule('Präfix',{action:'remove_prefix',prefix:args,...target})
    for(const args of exactArgs)addRule(args.length?'Exakt':'Ohne Argumente',{action:'remove_exact',prefix:args,...target})
    return row
  }

  for(const entry of data.enabled){
    if(!entry.autoApprove&&!entry.prefixes?.length&&!entry.exactArgs?.length)continue
    const row=grantRow(entry,null,entry.autoApprove||null,entry.prefixes,entry.exactArgs)
    const exceptions=[]
    for(const [cid,name] of chatNameById){
      if(approvalFor(entry,cid)===false)exceptions.push('„'+name+'“')
    }
    if(exceptions.length)row.append(el('div','Gilt nicht in '+exceptions.join(', '),'secret-desc'))
    if(entry.autoApproveOnRestart)row.append(el('div','Nix erlaubt beim nächsten Controller-Start wieder alle Aufrufe.','secret-desc'))
    project.push(row)
  }
  for(const cid of chatNameById.keys()){
    for(const entry of data.enabled){
      const approval=approvalFor(entry,cid)
      const prefixes=data.prefixesByChat?.[cid]?.[entry.name]
      const exactArgs=data.exactArgsByChat?.[cid]?.[entry.name]
      if(typeof approval!=='boolean'&&!prefixes?.length&&!exactArgs?.length)continue
      const rows=cid===activeChatId?current:others
      rows.push(grantRow(entry,cid,approval,prefixes,exactArgs))
    }
  }

  function section(label,rows,empty){
    const sec=el('section','','secrets-section')
    sec.append(el('h3',label+' ('+rows.length+')'))
    if(rows.length)sec.append(...rows)
    else sec.append(el('p',empty,'muted-note'))
    return sec
  }
  return {
    current:section('Nur für diesen Chat „'+activeName+'“',current,'Für diesen Chat gelten die Projektregeln.'),
    project:section('Projektweite Freigaben',project,'Keine projektweiten Freigaben ohne Rückfrage.'),
    others:others.length?section('Regeln in anderen Chats',others):null
  }
}

function renderProjectScriptsView(data,p,feed){
  const wrap=el('div','','secrets-view')
  const enabledList=data.enabled||[]
  const enabledMap=new Map(enabledList.map(item=>[item.name,item]))
  const available=data.available||[]
  const byName=new Map(available.map(item=>[item.name,item]))
  const chats=data.chats||[{id:'main',name:'Hauptchat'}]
  const chatNameById=new Map(chats.map(c=>[c.id,c.name||(c.id==='main'?'Hauptchat':c.id)]))
  const activeChatId=data.chatId||(typeof chatId==='function'?chatId():'main')
  if(!chatNameById.has(activeChatId))chatNameById.set(activeChatId,activeChatId==='main'?'Hauptchat':activeChatId)
  const cronJobs=data.cronJobs||[]
  const runs=data.runs||[]

  const banner=el('div','','secrets-banner')
  const info=el('p','')
  info.append('Nach Ablauf fragt der Agent wieder nach, sofern keine andere Regel greift. Der Ablauf stoppt keine laufenden Skripte. Bei einem ',el('strong','Präfix'),' darf er weitere Argumente anhängen. Bei ',el('strong','Exakt'),' müssen alle Argumente übereinstimmen.')
  const pill=el('span',data.vmRunning?'VM aktiv · Controller & Worker-VM verfügbar':'VM aus · Controller-Skripte verfügbar','source-badge'+(data.vmRunning?' live':''))
  banner.append(info,pill)
  wrap.append(banner)

  const grants=enabledList.length?renderScriptGrants(data,p,activeChatId,chatNameById):null
  if(grants)wrap.append(grants.current,grants.project)

  const enabledSec=el('section','','secrets-section')
  enabledSec.append(el('h3','Für dieses Projekt aktiviert ('+enabledList.length+')'))
  const details=el('details','','script-help')
  const note=el('p','')
  note.append('Die Nix-Option ',el('code','services.ai-controller.scripts'),' definiert die Skripte. Aktivierte Skripte können vom Agenten, per Cron-Job oder hier manuell ausgeführt werden. Gebundene Secrets sind nur im Skriptlauf verfügbar (',el('code','$AI_SECRETS_DIR/<name>'),' / ',el('code','$AI_SECRET_*'),'). Controller-Skripte können über ',el('code','ai-chat'),' einen KI-Chat anstoßen.')
  details.append(el('summary','Skripte und gebundene Secrets'),note)
  enabledSec.append(details)
  if(!enabledList.length){
    enabledSec.append(el('p','Noch keine Skripte für dieses Projekt aktiviert.','muted-note'))
  }else{
    for(const entry of enabledList){
      const item=byName.get(entry.name)
      const hasChatOverride=typeof entry.chatAutoApprove==='boolean'
      const row=el('div','','secret-row')
      const col=el('div','','secret-info')
      const title=el('div','','secret-title')
      title.append(el('strong',entry.name))
      if(item){
        title.append(el('span',item.target==='worker'?'Worker-VM':'Controller','secret-pill target'))
        title.append(el('span','Nix','secret-pill'))
      }
      col.append(title)
      if(item?.description)col.append(el('div',item.description,'secret-desc'))
      const meta=el('div','','secret-meta')
      if(item){
        meta.append(el('span','Timeout: '+item.timeout+' s'))
        if(entry.autoApproveOnRestart)meta.append(el('span','Nix erlaubt beim Controller-Start alle Aufrufe.'))
        for(const pText of formatScriptPolicyParts(item))meta.append(el('span',pText))
        if(item.secrets?.length){
          meta.append(el('span','Secrets: '))
          for(const sn of item.secrets)meta.append(el('code',sn))
        }else{
          meta.append(el('span','Keine gebundenen Secrets'))
        }
      }else{
        meta.append(el('span','In der Nix-Konfiguration nicht mehr vorhanden'))
      }
      col.append(meta)

      const acts=el('div','','secret-actions')
      const runPanel=el('div','','script-run-panel')
      runPanel.hidden=true

      if(item){
        const runToggle=el('button','Ausführen','primary')
        runToggle.type='button'
        runToggle.onclick=()=>{runPanel.hidden=!runPanel.hidden}
        acts.append(runToggle)

        const chatAutoLabel=hasChatOverride
          ?(entry.chatAutoApprove?'Chat-Freigabe entfernen':'Projekt-Standard nutzen')
          :(entry.autoApprove?'In diesem Chat nachfragen':'Für Chat ohne Rückfrage')
        const nextChatAuto=hasChatOverride?null:!entry.autoApprove
        const approvalControls=el('div','','secret-actions grant-controls')
        const revokeAll={action:'revoke_grant',kind:'all',name:entry.name}
        const chatTarget=nextChatAuto===true?approvalControls:acts
        const projectTarget=entry.autoApprove?acts:approvalControls
        const duration=data.supportsDuration&&(nextChatAuto===true||!entry.autoApprove)
          ?grantDuration(approvalControls,'Alle Aufrufe freigeben für '):()=>({})
        const chatAutoBtn=el('button',chatAutoLabel)
        chatAutoBtn.type='button'
        chatAutoBtn.onclick=async()=>{
          chatAutoBtn.disabled=true
          try{
            const body=entry.chatAutoApprove===true&&data.supportsDuration
              ?{...revokeAll,chatId:activeChatId}
              :{action:'chat_approval',chatId:activeChatId,name:entry.name,autoApprove:nextChatAuto,
                ...(nextChatAuto===true?duration():{})}
            await request('/'+p.id+'/scripts',body)
            lastView=''
            refresh()
          }catch{chatAutoBtn.disabled=false}
        }
        chatTarget.append(chatAutoBtn)

        const autoBtn=el('button',entry.autoApprove?'Projektweit nachfragen':'Projektweit ohne Rückfrage')
        autoBtn.type='button'
        autoBtn.onclick=async()=>{
          autoBtn.disabled=true
          try{
            const body=entry.autoApprove&&data.supportsDuration
              ?revokeAll
              :{action:'enable',name:entry.name,autoApprove:!entry.autoApprove,...(entry.autoApprove?{}:duration())}
            await request('/'+p.id+'/scripts',body)
            lastView=''
            refresh()
          }catch{autoBtn.disabled=false}
        }
        projectTarget.append(autoBtn)
        if(!entry.autoApprove||nextChatAuto===true)col.append(approvalControls)
      }

      const disable=el('button','Deaktivieren','danger-btn')
      disable.type='button'
      disable.onclick=async()=>{
        disable.disabled=true
        try{
          await request('/'+p.id+'/scripts',{action:'disable',name:entry.name})
          lastView=''
          refresh()
        }catch{disable.disabled=false}
      }
      acts.append(disable)

      if(item){
        const controls=el('div','','script-run-controls')
        const argInput=el('input','')
        argInput.type='text'
        argInput.placeholder='Optionale Argumente (z. B. staging --dry-run)'
        argInput.autocomplete='off'
        controls.append(argInput)
        let chatSel=null
        if(item.target==='worker'&&chats.length>1){
          chatSel=el('select','')
          for(const c of chats)chatSel.append(new Option('Workspace: '+c.name,c.id))
          chatSel.value=chatId()
          controls.append(chatSel)
        }
        const goBtn=el('button','Jetzt ausführen','primary')
        goBtn.type='button'
        if(item.target==='worker'&&!data.vmRunning){
          goBtn.disabled=true
          goBtn.title='Projekt-VM muss aktiv sein'
        }
        controls.append(goBtn)
        const outArea=el('div','')
        runPanel.append(controls,outArea)
        goBtn.onclick=async()=>{
          goBtn.disabled=true
          outArea.replaceChildren(el('div','Skript läuft …','muted-note'))
          try{
            const res=await request('/'+p.id+'/scripts',{
              action:'run',
              name:entry.name,
              args:parseScriptArgs(argInput.value),
              chatId:chatSel?chatSel.value:chatId()
            })
            const metaLine=el('div','','script-output-meta')
            const ok=!res.timedOut&&res.exitCode===0
            metaLine.append(
              el('span',res.timedOut?'Zeitüberschreitung':'Exit '+res.exitCode,ok?'ok':'err'),
              el('span',(res.durationMs/1000).toFixed(2).replace('.',',')+' s')
            )
            if(res.truncated)metaLine.append(el('span','Ausgabe gekürzt'))
            const parts=[]
            if(res.stdout)parts.push(res.stdout)
            if(res.stderr)parts.push('[stderr]\n'+res.stderr)
            const pre=el('pre',parts.length?parts.join('\n'):'(keine Ausgabe)','script-output')
            const trigChips=renderTriggerChips(res.triggers)
            outArea.replaceChildren(...[metaLine,trigChips,pre].filter(Boolean))
            if(res.triggers?.length)refreshList()
          }catch(err){
            const errEl=el('div',err.message,'inline-error')
            outArea.replaceChildren(errEl)
          }finally{goBtn.disabled=item.target==='worker'&&!data.vmRunning}
        }
      }

      row.append(col,acts,runPanel)
      if(item?.content)row.append(renderScriptCodePreview(item.content))
      enabledSec.append(row)
    }
  }
  wrap.append(enabledSec)

  if(cronJobs.length){
    const cronSec=el('section','','secrets-section')
    cronSec.append(el('h3','Cron-Jobs für dieses Projekt ('+cronJobs.length+')'))
    for(const job of cronJobs){
      cronSec.append(renderCronJobRow(job,()=>{lastView='';refresh()}))
    }
    wrap.append(cronSec)
  }

  const runsSec=el('section','','secrets-section')
  runsSec.append(el('h3','Letzte Ausführungen ('+runs.length+')'))
  if(!runs.length){
    runsSec.append(el('p','Noch keine Skript-Ausführungen für dieses Projekt aufgezeichnet.','muted-note'))
  }else{
    for(const run of runs)runsSec.append(renderScriptRunRow(run))
  }
  wrap.append(runsSec)

  const unused=available.filter(item=>!enabledMap.has(item.name))
  const availSec=el('section','','secrets-section')
  availSec.append(el('h3','Weitere Nix-Skripte ('+unused.length+')'))
  if(!unused.length){
    availSec.append(el('p',available.length?'Alle konfigurierten Nix-Skripte sind bereits für dieses Projekt aktiviert.':'Noch keine Skripte über Nix (services.ai-controller.scripts) konfiguriert.','muted-note'))
  }else{
    for(const item of unused){
      const row=el('div','','secret-row')
      const col=el('div','','secret-info')
      const title=el('div','','secret-title')
      title.append(el('strong',item.name),el('span',item.target==='worker'?'Worker-VM':'Controller','secret-pill target'),el('span','Nix','secret-pill'))
      col.append(title)
      if(item.description)col.append(el('div',item.description,'secret-desc'))
      const meta=el('div','','secret-meta')
      meta.append(el('span','Timeout: '+item.timeout+' s'))
      for(const pText of formatScriptPolicyParts(item))meta.append(el('span',pText))
      if(item.secrets?.length)meta.append(el('span','Secrets: '+item.secrets.join(', ')))
      col.append(meta)
      const enable=el('button','Aktivieren','primary')
      enable.type='button'
      enable.onclick=async()=>{
        enable.disabled=true
        try{
          await request('/'+p.id+'/scripts',{action:'enable',name:item.name,autoApprove:false})
          lastView=''
          refresh()
        }catch{enable.disabled=false}
      }
      const acts=el('div','','secret-actions')
      acts.append(enable)
      row.append(col,acts)
      if(item.content)row.append(renderScriptCodePreview(item.content))
      availSec.append(row)
    }
  }
  const footerBtns=el('div','','secret-actions')
  const manageBtn=el('button','Alle Nix-Skripte anzeigen')
  manageBtn.type='button'
  manageBtn.onclick=()=>{openSettings('scriptsSettings');loadServerScripts()}
  const cronBtn=el('button','Cron-Jobs & globaler Verlauf')
  cronBtn.type='button'
  cronBtn.onclick=()=>{openSettings('cronSettings');loadServerCron()}
  footerBtns.append(manageBtn,cronBtn)
  availSec.append(footerBtns)
  wrap.append(availSec)
  if(grants?.others)wrap.append(grants.others)

  feed.replaceChildren(wrap)
}

function renderPermissionQuestion(form,p,q,agent){
  const field=q.fields?.permission||{}
  const req=q.permissionRequest&&typeof q.permissionRequest==='object'?q.permissionRequest:null
  const kindLabels={
    command:'Befehl',
    edit:'Datei ändern',
    read:'Datei lesen',
    delete:'Löschen',
    mcp:'MCP-Werkzeug',
    fetch:'Web',
    tool:'Werkzeug'
  }
  const head=el('div','','perm-head')
  head.append(el('strong',agent+' bittet um Freigabe'))
  if(req?.kind){
    head.append(el('span',kindLabels[req.kind]||'Werkzeug','secret-pill target'))
  }
  if(req?.bypassSandbox){
    head.append(el('span','Ohne Sandbox','secret-pill perm-sandbox-warn'))
  }
  form.replaceChildren(head)

  const card=el('div','','permission-request-card')
  if(req){
    const titleText=String(req.title||'').trim()
    const summaryText=String(req.summary||'').trim()
    if(titleText&&titleText!==req.command){
      card.append(el('p',titleText,'perm-title'))
    }
    if(summaryText&&summaryText!==titleText&&summaryText!==req.command){
      card.append(el('p',summaryText,'perm-summary'))
    }
    if(req.command){
      const pre=el('pre','','perm-command')
      pre.append(el('code',req.command))
      card.append(pre)
    }
    if(req.cwd){
      const cwdRow=el('p','','perm-meta')
      cwdRow.append('Verzeichnis: ',el('code',req.cwd))
      card.append(cwdRow)
    }
    if(req.mcpServer||req.mcpTool){
      const mcpRow=el('p','','perm-meta')
      mcpRow.append('MCP: ',el('code',[req.mcpServer,req.mcpTool].filter(Boolean).join(' / ')))
      card.append(mcpRow)
    }
    if(req.url){
      const urlRow=el('p','','perm-meta')
      urlRow.append('URL: ',el('code',req.url))
      card.append(urlRow)
    }
    if(Array.isArray(req.locations)&&req.locations.length){
      const locRow=el('div','','perm-locations')
      locRow.append(el('span',req.locations.length===1?'Pfad:':'Pfade:'))
      for(const loc of req.locations){
        locRow.append(el('code',loc))
      }
      card.append(locRow)
    }
    if(req.contentPreview){
      card.append(el('pre',req.contentPreview,'perm-preview'))
    }
    if(req.review?.reason){
      const note=el('div','','perm-review-note')
      note.append(el('b','Automatische Prüfung: '),req.review.reason)
      card.append(note)
    }
    if(req.rawDetails){
      const details=el('details','','perm-raw-details')
      details.append(el('summary','Technische Details (JSON)'),el('pre',req.rawDetails))
      card.append(details)
    }
  }else if(field.title){
    card.append(el('pre',field.title,'perm-preview'))
  }
  form.append(card)

  const group=el('fieldset','','perm-choices')
  const options=Array.isArray(field.oneOf)?field.oneOf:[]
  options.forEach((option,idx)=>{
    const label=el('label','')
    const radio=el('input','')
    radio.type='radio'
    radio.required=true
    radio.name='perm-choice'
    radio.value=option.const
    if(idx===0)radio.checked=true
    const caption=el('span',option.title||option.const)
    if(option.description)caption.append(el('small',option.description))
    label.append(radio,caption)
    group.append(label)
  })
  form.append(group)

  const cancel=el('button','Ablehnen')
  cancel.type='button'
  const submit=el('button','Freigabe bestätigen','primary')
  const warning=el('div','','questionError')
  warning.setAttribute('role','alert')
  const decisionReason=appendDecisionField(form,!!q.permission)
  form.append(warning,cancel,submit)

  async function respond(action){
    if(submit.disabled)return
    warning.textContent=''
    const content=Object.create(null)
    if(action==='accept'){
      const choice=group.querySelector('input:checked')
      if(!choice){
        warning.textContent='Bitte eine Freigabe-Option auswählen.'
        return
      }
      content.permission=choice.value
    }
    cancel.disabled=submit.disabled=true
    try{
      await request('/'+p.id+'/answer',{id:q.id,chatId:q.chatId,action,content,...decisionReason()})
      refresh()
    }catch(e){
      warning.textContent=e.message
      cancel.disabled=submit.disabled=false
    }
  }
  cancel.onclick=()=>respond('cancel')
  form.onsubmit=e=>{e.preventDefault();respond('accept')}
}

function renderScriptQuestion(form,p,q,agent){
  const req=q.scriptRequest
  form.replaceChildren(el('strong',agent+' möchte ein Skript ausführen'))
  const card=el('div','','secret-request-card')
  const row1=el('p','')
  row1.append('Skript: ',el('code',req.name),' ',el('span',req.target==='worker'?'Worker-VM (isoliert)':'Controller','secret-pill target'))
  card.append(row1)
  if(req.description)card.append(el('p','Beschreibung: '+req.description))
  card.append(el('p','Begründung: '+req.reason))
  if(req.args?.length){
    const argsRow=el('p','')
    argsRow.append('Argumente: ',el('code',JSON.stringify(req.args)))
    card.append(argsRow)
  }
  if(req.secrets?.length){
    const secRow=el('p','')
    secRow.append('Isolierte Secrets: ')
    for(const s of req.secrets){
      secRow.append(el('code',s),' ')
    }
    card.append(secRow)
  }
  card.append(el('small','Die gebundenen Secrets sind nur innerhalb dieses Skriptlaufs verfügbar und nie für den Agenten lesbar. Ausgaben werden vor der Rückgabe redigiert.'))
  form.append(card)

  let scope='once'
  const scopeSwitch=el('div','','mode-switch')
  const onceBtn=el('button','Einmalig')
  const chatBtn=el('button','Für diesen Chat')
  const projBtn=el('button','Ganzes Projekt')
  onceBtn.type=chatBtn.type=projBtn.type='button'
  scopeSwitch.append(onceBtn,chatBtn,projBtn)
  form.append(scopeSwitch)

  const args=req.args||[]
  let exact=req.supportsExact===true
  let prefixLength=args.length
  const picker=el('div','')
  const choices=el('div','','mode-switch prefix-choices')
  const hint=el('small','')
  const buttons=['Alle Argumente',...args.map(arg=>JSON.stringify(arg))].map((label,index)=>{
    const button=el('button',label)
    button.type='button'
    button.onclick=()=>{exact=false;prefixLength=index;syncScope()}
    choices.append(button)
    return button
  })
  const exactBtn=el('button','Nur dieser Aufruf')
  exactBtn.type='button'
  exactBtn.onclick=()=>{exact=true;syncScope()}
  if(req.supportsExact)choices.append(exactBtn)
  picker.append(el('div','Welche Aufrufe dürfen künftig ohne Rückfrage laufen?'),choices,hint)
  const duration=req.supportsDuration?grantDuration(picker):()=>({})
  if(!req.supportsDuration)picker.append(el('small','Dieser Controller unterstützt nur unbefristete Skriptfreigaben.'))
  form.append(picker)

  const cancel=el('button','Ablehnen')
  cancel.type='button'
  const submit=el('button','Ausführen','primary')
  const warning=el('div','','questionError')
  warning.setAttribute('role','alert')
  const decisionReason=appendDecisionField(form,!!q.permission)
  form.append(warning,cancel,submit)

  function syncScope(){
    picker.hidden=scope==='once'
    exactBtn.setAttribute('aria-pressed',String(exact))
    buttons.forEach((button,index)=>button.setAttribute('aria-pressed',
      String(!exact&&(index===0?prefixLength===0:index<=prefixLength))))
    hint.textContent=exact
      ? (args.length?'Nur mit genau diesen Argumenten in dieser Reihenfolge.':'Nur ohne Argumente.')
      : prefixLength
      ? 'Ohne Rückfrage für '+req.name+' mit '+JSON.stringify(args.slice(0,prefixLength))+' und beliebigen weiteren Argumenten.'
      : 'Ohne Rückfrage für alle Aufrufe von '+req.name+', auch mit anderen Argumenten.'
    onceBtn.setAttribute('aria-pressed',String(scope==='once'))
    chatBtn.setAttribute('aria-pressed',String(scope==='chat'))
    projBtn.setAttribute('aria-pressed',String(scope==='project'))
    submit.textContent=scope==='chat'
      ?'Ausführen & für Chat erlauben'
      :scope==='project'
        ?'Ausführen & für Projekt erlauben'
        :'Ausführen'
  }
  onceBtn.onclick=()=>{scope='once';syncScope()}
  chatBtn.onclick=()=>{scope='chat';syncScope()}
  projBtn.onclick=()=>{scope='project';syncScope()}
  syncScope()

  async function respond(action){
    if(submit.disabled)return
    warning.textContent=''
    cancel.disabled=submit.disabled=true
    try{
      await request('/'+p.id+'/answer',{
        id:q.id,
        chatId:q.chatId,
        action,
        ...decisionReason(),
        content:action==='accept'?{
          autoApprove:scope!=='once',scope,
          ...(scope==='once'?{}:{...duration(),...(exact?{exact:true}:args.length?{prefixLength}:{})})
        }:{}
      })
      refresh()
    }catch(e){
      warning.textContent=e.message
      cancel.disabled=submit.disabled=false
    }
  }
  cancel.onclick=()=>respond('cancel')
  form.onsubmit=e=>{e.preventDefault();respond('accept')}
}

let serverSecrets=[], editingServerSecret=null, serverSecretFileMode=false
let readServerSecretAccess
function resetServerSecretAccess(){
  const container=$('serverSecretAccess')
  container.hidden=false
  container.replaceChildren()
  readServerSecretAccess=secretAccessPicker(container)
}
function resetServerSecretForm(){
  resetServerSecretAccess()
  editingServerSecret=null
  $('serverSecretFormError').hidden=true
  $('serverSecretHeading').textContent='Neues Secret anlegen'
  $('serverSecretName').value=''
  $('serverSecretName').readOnly=false
  $('serverSecretDesc').value=''
  $('serverSecretValue').value=''
  $('serverSecretValue').placeholder='Geheimen Wert eingeben (wird nicht wieder angezeigt)'
  $('serverSecretFile').value=''
  $('serverSecretFileInfo').textContent=''
  $('serverSecretCancel').hidden=true
  $('serverSecretSubmit').textContent='Secret speichern'
}
function secretScriptNames(item){
  return (item?.scripts||[]).map(sc=>typeof sc==='string'?sc:sc?.name).filter(Boolean)
}
function formatServerSecretMeta(item){
  const parts=[formatBytes(item.size)]
  const usedProjects=(item.projects||[]).map(pr=>pr.name).filter(Boolean)
  const usedChats=(item.chats||[]).map(ch=>ch.projectName&&ch.chatName?ch.projectName+' / '+ch.chatName:(ch.chatName||ch.chatId)).filter(Boolean)
  const usedScripts=secretScriptNames(item)
  if(!Array.isArray(item.grants)){
    if(usedProjects.length)parts.push('Projekte: '+usedProjects.join(', '))
    if(usedChats.length)parts.push('Chats: '+usedChats.join(', '))
  }
  if(!item.grants&&!usedProjects.length&&!usedChats.length&&!usedScripts.length)parts.push('Noch keinem Projekt, Chat oder Skript zugeordnet')
  return parts.join(' · ')
}
function appendServerGrants(row,item,type){
  if(!Array.isArray(item.grants))return
  const script=type==='scripts'
  if(!item.grants.length){
    row.append(el('div',script?'Keine Freigaben ohne Rückfrage.':'Keine Chat- oder Projektfreigaben.','server-grant-empty'))
    return
  }
  const reload=script?loadServerScripts:loadServerSecrets
  for(const grant of item.grants){
    const {projectId,projectName,chatId,chatName,kind,args}=grant
    const path='/'+projectId+'/'+type
    const target={name:item.name,...(chatId?{chatId}:{}),
      ...(script?{kind,args}:{scope:chatId?'chat':'project'})}
    const line=el('div','','server-grant')
    const scope=chatId?'Chat „'+chatName+'“':'Ganzes Projekt'
    const title=el('div','','secret-title')
    title.append(el('b',projectName),el('span',scope,'secret-pill '+(chatId?'chat-scope':'granted')))
    line.append(title)
    if(script){
      const rule=el('div','','secret-meta')
      const label=kind==='all'?'Alle Aufrufe':kind==='prefix'?'Präfix':args.length?'Exakt':'Ohne Argumente'
      rule.append(el('span',label))
      for(const arg of args)rule.append(el('code',JSON.stringify(arg)))
      line.append(rule)
      if(grant.exceptChats?.length)line.append(el('div','Ausgenommen: '+grant.exceptChats.join(', '),'secret-desc'))
      if(grant.autoApproveOnRestart)line.append(el('div','Nix erlaubt beim nächsten Controller-Start wieder alle Aufrufe.','secret-desc'))
    }
    const actions=el('div','','secret-actions')
    grantEditor(actions,grant.expiresAt,path,target,reload)
    const revoke=el('button','Entziehen','danger-btn')
    revoke.type='button'
    const ruleName=script?' · '+(kind==='all'?'Alle Aufrufe':(kind==='prefix'?'Präfix ':'Exakt ')+JSON.stringify(args)):''
    revoke.setAttribute('aria-label','Freigabe für '+item.name+' in '+projectName+' ('+scope+ruleName+') entziehen')
    revoke.onclick=async()=>{
      revoke.disabled=true
      try{
        await request(path,{action:script?'revoke_grant':'revoke',...target})
        await reload()
        lastView=''
        refresh()
      }catch(e){revoke.disabled=false;alert(e.message)}
    }
    actions.append(revoke)
    line.append(actions)
    row.append(line)
  }
}

function appendSecretAccess(row,item){
  if(!item.access)return
  const {mode,projectIds}=item.access
  const details=el('details','','secret-access')
  const summary=el('summary','Anfragen · '+secretAccessModes[mode])
  if(mode==='selected'){
    const names=projectIds.map(id=>projects.find(p=>p.id===id)?.name||'Entferntes Projekt')
    summary.append(el('span',names.join(', ')))
  }
  details.append(summary)
  details.ontoggle=()=>{
    if(!details.open||details.children.length>1)return
    const readAccess=secretAccessPicker(details,item.access)
    const save=el('button','Auswahl speichern','primary')
    save.type='button'
    const error=el('div','','inline-error')
    error.setAttribute('role','alert')
    error.hidden=true
    save.onclick=async()=>{
      error.hidden=true
      try{
        const access=readAccess()
        const removed=(item.grants||[]).filter(g=>access.mode==='scripts'||
          (access.mode==='selected'&&!access.projectIds.includes(g.projectId)))
        if(removed.length){
          const names=[...new Set(removed.map(g=>g.projectName))].join(', ')
          if(!confirm('Alle Chat- und Projektfreigaben für „'+item.name+'“ in folgenden Projekten entziehen? '+names+'. Gebundene Skripte behalten Zugriff.'))return
        }
        save.disabled=true
        await request('/secrets',{action:'set_access',name:item.name,access})
        await loadServerSecrets()
        lastView=''
        refresh()
      }catch(e){error.textContent=e.message;error.hidden=false}
      finally{save.disabled=false}
    }
    details.append(error,save)
  }
  row.append(details)
}

function renderServerSecrets(){
  const list=$('serverSecretsList')
  if(!serverSecrets.length){
    list.replaceChildren(el('p','Noch keine Server-Secrets angelegt.','muted-note'))
    return
  }
  list.replaceChildren(...serverSecrets.map(item=>{
    const row=el('div','','secret-row')
    const col=el('div','','secret-info')
    const title=el('div','','secret-title')
    title.append(el('strong',item.name))
    if(item.readonly)title.append(el('span','Server','secret-pill'))
    col.append(title)
    if(item.description)col.append(el('div',item.description,'secret-desc'))
    const meta=el('div',formatServerSecretMeta(item),'secret-meta')
    col.append(meta)
    const acts=el('div','','secret-actions')
    if(!item.readonly){
      const edit=el('button','Aktualisieren')
      edit.type='button'
      edit.onclick=()=>{
        editingServerSecret=item.name
        $('serverSecretFormError').hidden=true
        $('serverSecretAccess').hidden=true
        $('serverSecretHeading').textContent='Secret „'+item.name+'“ aktualisieren'
        $('serverSecretName').value=item.name
        $('serverSecretName').readOnly=true
        $('serverSecretDesc').value=item.description||''
        $('serverSecretValue').value=''
        $('serverSecretValue').placeholder='Leer lassen, um nur die Beschreibung zu ändern'
        $('serverSecretFile').value=''
        $('serverSecretFileInfo').textContent=''
        $('serverSecretCancel').hidden=false
        $('serverSecretSubmit').textContent='Änderungen speichern'
        $('serverSecretDesc').focus()
      }
      const del=el('button','Löschen','danger-btn')
      del.type='button'
      del.onclick=async()=>{
        const scriptNames=secretScriptNames(item)
        const confirmMsg=scriptNames.length
          ?'Secret „'+item.name+'“ wirklich vom Controller löschen? Es wird allen Projekten und Chats entzogen und fehlt anschließend den Skripten: '+scriptNames.join(', ')+'.'
          :'Secret „'+item.name+'“ wirklich vom Controller löschen und allen Projekten und Chats entziehen?'
        if(!confirm(confirmMsg))return
        del.disabled=true
        $('secretsSettingsError').hidden=true
        try{
          await request('/secrets',{action:'delete',name:item.name})
          if(editingServerSecret===item.name)resetServerSecretForm()
          await loadServerSecrets()
          lastView=''
          refresh()
        }catch(e){
          $('secretsSettingsError').textContent=e.message
          $('secretsSettingsError').hidden=false
          del.disabled=false
        }
      }
      acts.append(edit,del)
    }
    row.append(col,acts)
    appendSecretBindings(row,item,true)
    appendSecretAccess(row,item)
    appendServerGrants(row,item,'secrets')
    return row
  }))
}
async function loadServerSecrets(){
  const origin=config
  if(!editingServerSecret)resetServerSecretAccess()
  $('secretsSettingsError').hidden=true
  try{
    const list=await request('/secrets')
    if(config!==origin)return
    serverSecrets=Array.isArray(list)?list:[]
    renderServerSecrets()
  }catch(e){
    if(config===origin){
      $('secretsSettingsError').textContent=e.message
      $('secretsSettingsError').hidden=false
    }
  }
}

let serverScripts=[]
function renderServerScripts(){
  const list=$('serverScriptsList')
  if(!serverScripts.length){
    list.replaceChildren(el('p','Noch keine Skripte über Nix (services.ai-controller.scripts) konfiguriert.','muted-note'))
    return
  }
  list.replaceChildren(...serverScripts.map(item=>{
    const row=el('div','','secret-row')
    const col=el('div','','secret-info')
    const title=el('div','','secret-title')
    title.append(el('strong',item.name),el('span',item.target==='worker'?'Worker-VM':'Controller','secret-pill target'),el('span','Nix','secret-pill'))
    if(item.lastRun){
      const lb=formatRunStatusBadge(item.lastRun)
      title.append(el('span',lb.text,'secret-pill '+lb.cls))
    }
    col.append(title)
    if(item.description)col.append(el('div',item.description,'secret-desc'))
    const used=(item.projects||[]).map(pr=>pr.name).join(', ')
    const secInfo=item.secrets?.length
      ?'Secrets: '+item.secrets.map(s=>s+' ($'+scriptSecretEnvName(s)+')').join(', ')
      :'Keine Secrets'
    const policyParts=formatScriptPolicyParts(item)
    const policyInfo=policyParts.length?' · '+policyParts.join(' · '):''
    const lastInfo=item.lastRun?' · Zuletzt: '+formatRunTimestamp(item.lastRun.startedAt):''
    const meta=el('div',secInfo+' · Timeout '+item.timeout+' s'+policyInfo+(used?' · Aktiv für: '+used:' · Noch keinem Projekt zugeordnet')+lastInfo,'secret-meta')
    col.append(meta)
    row.append(col)
    appendServerGrants(row,item,'scripts')
    if(item.content)row.append(renderScriptCodePreview(item.content))
    return row
  }))
}
async function loadServerScripts(){
  const origin=config
  $('scriptsSettingsError').hidden=true
  try{
    const list=await request('/scripts')
    if(config!==origin)return
    serverScripts=Array.isArray(list)?list:[]
    renderServerScripts()
  }catch(e){
    if(config===origin){
      $('scriptsSettingsError').textContent=e.message
      $('scriptsSettingsError').hidden=false
    }
  }
}

let serverCronData={jobs:[],runs:[]}
function renderServerCron(){
  const jobsList=$('serverCronJobsList')
  const runsList=$('serverScriptRunsList')
  const jobs=serverCronData.jobs||[]
  const runs=serverCronData.runs||[]
  if(!jobs.length){
    jobsList.replaceChildren(el('p','Noch keine Cron-Jobs über Nix (services.ai-controller.cronJobs) konfiguriert.','muted-note'))
  }else{
    jobsList.replaceChildren(...jobs.map(job=>renderCronJobRow(job,()=>loadServerCron())))
  }
  if(!runs.length){
    runsList.replaceChildren(el('p','Noch keine Skript-Ausführungen aufgezeichnet.','muted-note'))
  }else{
    runsList.replaceChildren(...runs.map(run=>renderScriptRunRow(run)))
  }
}
async function loadServerCron(){
  const origin=config
  $('cronSettingsError').hidden=true
  try{
    const data=await request('/cron')
    if(config!==origin)return
    serverCronData={jobs:Array.isArray(data?.jobs)?data.jobs:[],runs:Array.isArray(data?.runs)?data.runs:[]}
    renderServerCron()
  }catch(e){
    if(config===origin){
      $('cronSettingsError').textContent=e.message
      $('cronSettingsError').hidden=false
    }
  }
}
const wideSettings=matchMedia('(min-width: 760px)')
let settingsSection
function backInSettings(){
  if(!wideSettings.matches&&settingsSection)selectSettings(null)
  else $('connection').close()
}
$('connection').oncancel=e=>{
  e.preventDefault()
  if(config)backInSettings()
}
function selectSettings(section){
  const previous=settingsSection
  if(wideSettings.matches&&!section)section='connect'
  settingsSection=section
  $('settingsTabs').hidden=!wideSettings.matches&&!!section
  $('settingsBack').hidden=wideSettings.matches||!section
  $('settingsDetail').hidden=!section
  for(const [tab,panel] of [['connectionTab','connect'],['accountTab','accountSettings'],['defaultsTab','defaultsSettings'],['secretsSettingsTab','secretsSettings'],['scriptsSettingsTab','scriptsSettings'],['cronSettingsTab','cronSettings'],['notificationsTab','notificationsSettings'],['diagnosticsTab','diagnostics'],['errorsTab','errors'],['versionsTab','versions']]){
    const active=panel===section
    $(tab).setAttribute('aria-pressed',String(active))
    $(panel).hidden=!active
    if(!section&&panel===previous)$(tab).focus()
  }
  $('join').hidden=section!=='connect'
  if(section!==previous)$('settingsDetail').scrollTop=0
  if(section&&section!==previous&&!wideSettings.matches)$('settingsBack').focus()
  showDiagnostics()
  showErrors()
}
function openSettings(section){
  if(!config)return
  $('connectionBrand').hidden=true
  $('connectionHeading').hidden=false
  $('settingsTitle').textContent='Einstellungen'
  $('connection').classList.add('settings-view')
  $('cancel').hidden=false
  settingsSection=null
  $('settingsTabs').scrollTop=0
  $('connection').showModal()
  selectSettings(section)
  focusSettingsNavigation()
}
function focusSettingsNavigation(){
  if(!wideSettings.matches&&settingsSection)$('settingsBack').focus()
  else ($('settingsTabs').querySelector('[aria-pressed="true"]')||$('connectionTab')).focus()
}
wideSettings.addEventListener('change',()=>{
  if(!config||!$('connection').open)return
  const inNavigation=$('settingsTabs').contains(document.activeElement)||document.activeElement===$('settingsBack')
  selectSettings(settingsSection)
  if(inNavigation)focusSettingsNavigation()
})
$('settings').onclick=()=>openSettings(null)
$('settingsBack').onclick=()=>selectSettings(null)
$('versionsTab').onclick=()=>selectSettings('versions')
$('connectionTab').onclick=()=>selectSettings('connect')
let googleState='unknown',googleUrl=''
async function googleAccount(action){
  const origin=config
  const code=$('googleCode').value
  if(action)$('googleCode').value=''
  $('googleAccount').disabled=true
  try{
    const info=await request('/google',action?{action,code:action==='confirm'?code:undefined}:null)
    if(action)resetLimitsCache()
    if(origin!==config)return
    googleState=info.state
    googleUrl=info.url||''
    if(googleState==='connected')loadAntigravityModels('google',action==='confirm')
    else if(googleState==='disconnected'){delete agyCatalogs.google;agyModelFetchedAt.delete('google');render()}
    $('googleForm').hidden=googleState!=='pending'
    $('googleStatus').textContent={connected:'Angemeldet',pending:'Anmeldung läuft …',disconnected:'Nicht angemeldet'}[googleState]
    $('googleAccount').textContent={connected:'Google abmelden',pending:'Anmeldung abbrechen',disconnected:'Google anmelden'}[googleState]
    if(action==='login'&&googleUrl)await transport({external:googleUrl})
  }catch(e){
    $('googleStatus').textContent=e.message
    googleState='unknown'
    if(typeof stopMistralPoll==='function')stopMistralPoll()
    mistralState='unknown'
    mistralUrl=''
    mistralCode=''
    $('googleForm').hidden=true
    $('googleAccount').textContent='Erneut prüfen'
  }finally{$('googleAccount').disabled=false}
}
$('googleOpen').onclick=()=>transport({external:googleUrl})
$('googleAccount').onclick=()=>{
  if(googleState==='connected'&&!confirm('Google für alle Antigravity-Chats abmelden?'))return
  googleAccount(googleState==='unknown'?null:googleState==='disconnected'?'login':'logout')
}
$('googleForm').onsubmit=e=>{e.preventDefault();googleAccount('confirm')}
let mistralState='unknown',mistralUrl='',mistralCode='',mistralPollTimer=null
function stopMistralPoll(){
  if(mistralPollTimer){clearTimeout(mistralPollTimer);mistralPollTimer=null}
}
async function mistralAccount(action){
  const origin=config
  if(!$('mistralAccount'))return
  if(action)stopMistralPoll()
  $('mistralAccount').disabled=true
  try{
    const info=await request('/mistral',action?{action}:null)
    if(action)resetLimitsCache()
    if(origin!==config)return
    const prevState=mistralState
    mistralState=info.state
    mistralUrl=info.url||''
    mistralCode=info.code||''
    if(mistralState==='connected'){
      stopMistralPoll()
      loadAntigravityModels('mistral',prevState==='pending')
    }else if(mistralState==='disconnected'){
      stopMistralPoll()
      delete agyCatalogs.mistral;agyModelFetchedAt.delete('mistral');render()
    }else if(mistralState==='pending'){
      stopMistralPoll()
      mistralPollTimer=setTimeout(()=>{
        mistralPollTimer=null
        if(config===origin&&mistralState==='pending')mistralAccount()
      },2000)
    }else{
      stopMistralPoll()
    }
    if($('mistralPending'))$('mistralPending').hidden=mistralState!=='pending'
    if($('mistralCode')){
      $('mistralCode').hidden=!mistralCode
      $('mistralCode').textContent=mistralCode
    }
    $('mistralStatus').textContent={connected:'Angemeldet',pending:'Anmeldung läuft …',disconnected:'Nicht angemeldet',error:'Anmeldung fehlgeschlagen. Bitte erneut versuchen.'}[mistralState]||mistralState
    $('mistralAccount').textContent={connected:'Mistral abmelden',pending:'Anmeldung abbrechen',disconnected:'Mistral anmelden',error:'Mistral anmelden'}[mistralState]||'Erneut prüfen'
    if(action==='login'&&mistralUrl)await transport({external:mistralUrl})
  }catch(e){
    stopMistralPoll()
    if($('mistralStatus'))$('mistralStatus').textContent=e.message
    mistralState='unknown'
    if($('mistralPending'))$('mistralPending').hidden=true
    if($('mistralAccount'))$('mistralAccount').textContent='Erneut prüfen'
  }finally{if($('mistralAccount'))$('mistralAccount').disabled=false}
}
if($('mistralOpen'))$('mistralOpen').onclick=()=>transport({external:mistralUrl})
if($('mistralAccount'))$('mistralAccount').onclick=()=>{
  if(mistralState==='connected'&&!confirm('Mistral für alle Mistral-Vibe-Chats abmelden?'))return
  mistralAccount(mistralState==='unknown'?null:(mistralState==='disconnected'||mistralState==='error')?'login':'logout')
}
$('accountTab').onclick=()=>{selectSettings('accountSettings');googleAccount();mistralAccount()}
$('defaultsTab').onclick=()=>{selectSettings('defaultsSettings');if(typeof loadNewChatSettings==='function')loadNewChatSettings()}
$('secretsSettingsTab').onclick=()=>{selectSettings('secretsSettings');loadServerSecrets()}
$('scriptsSettingsTab').onclick=()=>{selectSettings('scriptsSettings');loadServerScripts()}
$('cronSettingsTab').onclick=()=>{selectSettings('cronSettings');loadServerCron()}
$('refreshCron').onclick=()=>loadServerCron()
$('notificationsTab').onclick=()=>{selectSettings('notificationsSettings');if(typeof notifier!=='undefined'&&notifier)notifier.refreshSettings()}
$('diagnosticsTab').onclick=()=>selectSettings('diagnostics')
$('errorsTab').onclick=()=>selectSettings('errors')
$('cancel').onclick=()=>$('connection').close()
let saved
function updateTokenField(){
  const reuse=saved && saved.url===$('address').value.trim().replace(/\/+$/,'')
  $('token').required=!reuse
  $('token').placeholder=reuse?'Gespeicherten Token verwenden':'Token aus .state/api-token'
}
$('address').oninput=updateTokenField
$('forget').onclick=async()=>{
  try{
    if(typeof notifier!=='undefined'&&notifier)notifier.reset()
    if(typeof historyCache!=='undefined'&&historyCache)await historyCache.clearDisk()
    if(typeof resetPrefetch==='function')resetPrefetch()
    await transport({vault:'forget'})
    location.reload()
  }catch(e){$('problem').textContent=e.message;if(typeof recordError==='function')recordError({operation:'Verbindung löschen',error:e})}
}
$('connect').onsubmit=e=>{
  e.preventDefault()
  const url=$('address').value.trim().replace(/\/+$/,'')
  const token=$('token').value.trim()
  if(token)return connect({url,token})
  if(saved?.url===url)return connect(saved)
  $('problem').textContent='Controller-Token eingeben'
}
async function connect(credentials){
  $('join').disabled=$('forget').disabled=true
  $('join').textContent='Verbindung wird geprüft …'
  try {
    const list=await request('',null,'',credentials)
    if(!Array.isArray(list))throw Error('Unerwartete Antwort des Controllers')
    if(credentials!==saved){
      try{
        await transport({vault:'save',data:credentials})
        saved=credentials
        $('forget').hidden=false
        updateTokenField()
      }catch{
        alert('Verbindung nur für diese Sitzung möglich. Die Zugangsdaten konnten nicht sicher gespeichert werden. Frühere Anmeldedaten können noch gespeichert sein.')
      }
    }
    googleState='unknown'
    if(typeof stopMistralPoll==='function')stopMistralPoll()
    mistralState='unknown'
    mistralUrl=''
    mistralCode=''
    account={state:'checking'}
    $('serverVersion').textContent='wird geladen …'
    listRequest=accountRequest=null
    viewRequests=new Map()
    projects=list
    config=credentials
    $('token').value=''
    $('problem').textContent=''
    $('connection').close()
    current=null
    if(typeof composingNewChat!=='undefined')composingNewChat=false
    if(typeof quickNewChats!=='undefined')quickNewChats=[]
    if(typeof quickNewChat!=='undefined')quickNewChat={projectId:'auto',auth:null,model:'',effort:'',permissionMode:'auto',routing:false,problem:''}
    if(typeof managedProjects!=='undefined')managedProjects=false
    if(typeof newChatSettings!=='undefined')newChatSettings={defaultAuth:null,defaultModel:null,defaultEffort:null,routerAuth:null,routerModel:null,shareChatContext:false}
    if(typeof resolvedRouter!=='undefined')resolvedRouter=null
    if(typeof recentRouteNotices!=='undefined')recentRouteNotices.clear()
    sessionFailures.clear()
    drafts.clear()
    if(typeof draftUpdatedAt!=='undefined')draftUpdatedAt.clear()
    if(typeof localCreatedAt!=='undefined')localCreatedAt.clear()
    restored.clear()
    if(typeof draftImages!=='undefined')draftImages.clear()
    if(typeof uploadedImages!=='undefined')uploadedImages.clear()
    if(typeof remoteImageCache!=='undefined')remoteImageCache.clear()
    if(typeof clearWorktreeImageCache==='function')clearWorktreeImageCache()
    if(typeof historyCache!=='undefined'&&historyCache)historyCache.reset()
    if(typeof resetPrefetch==='function')resetPrefetch()
    expanded.clear()
    projectFilter=null
    readOpen=false
    collapsedReadQuery=''
    $('list').removeAttribute('data-signature')
    if(typeof regeneratingTitles!=='undefined')regeneratingTitles.clear()
    forkingKey=''
    if(typeof resetMessageSearch==='function')resetMessageSearch()
    $('chatSearch').value=''
    if($('showOlder'))$('showOlder').checked=false
    $('showArchived').checked=false
    if(typeof setSearchOpen==='function')setSearchOpen(false)
    selectedChats.clear()
    choices.clear();modeChoices.clear()
    catalog={}
    models=[]
    if(typeof resetAntigravityModels==='function')resetAntigravityModels()
    if(typeof resetAvailableAuths==='function')resetAvailableAuths()
    if(typeof lastAccountRefreshAt!=='undefined')lastAccountRefreshAt=0
    if(typeof pollErrorStreak!=='undefined')pollErrorStreak=0
    if(typeof skipNextListRefresh!=='undefined')skipNextListRefresh=true
    select()
    if(typeof skipNextListRefresh!=='undefined')skipNextListRefresh=false
    if(typeof syncAntigravityModels==='function')syncAntigravityModels(projects)
    if(typeof notifier!=='undefined'&&notifier)notifier.sync(projects,{seed:true,current,chatId:current?chatId():null,viewingChat:false,actions})
    if(typeof schedulePrefetches==='function')schedulePrefetches(projects)
    if(typeof checkSharedImages==='function')checkSharedImages()
  }catch(e){$('problem').textContent=e.message;if(typeof recordError==='function')recordError({operation:'Verbinden',error:e,url:credentials?.url})}
  finally{$('join').disabled=$('forget').disabled=false;$('join').textContent='Verbinden →'}
}
$('newProject').onclick=()=>openQuickNewChat({voice:false})
$('back').onclick=()=>$('create').close()
$('projectForm').onsubmit=async e=>{
  e.preventDefault()
  const name=$('name').value.trim()
  if(!name)return
  const description=$('projectDesc')?$('projectDesc').value.trim():''
  $('create').close()
  try{
    const body={name,auth:$('method').value}
    if(description)body.description=description
    const p=await request('',body)
    $('name').value=''
    if($('projectDesc'))$('projectDesc').value=''
    projects.push(p)
    select(p.id)
  }catch(err){alert(err.message)}
}
function openCreateProjectDialog(){
  if(managedProjects)return
  syncProjectAuthOptions()
  if($('projectDesc'))$('projectDesc').value=''
  $('create').showModal()
  $('name').focus()
}
function quickDraftStore(){
  if(typeof quickNewChats==='undefined')quickNewChats=[]
  return quickNewChats
}
function quickDraftNextId(){
  if(typeof quickNewChatSeq==='undefined')quickNewChatSeq=0
  return 'draft-'+(++quickNewChatSeq)
}
function quickDraftMeaningful(draft){
  if(!draft)return false
  if(typeof isQuickDraftMeaningful==='function')return isQuickDraftMeaningful(draft)
  const k=draft.key||'__new__'
  const hasText=typeof drafts!=='undefined'&&Boolean((drafts.get(k)||'').trim())
  const hasImg=typeof draftImages!=='undefined'&&Boolean(draftImages.get(k)?.length)
  const d=draft.defaults
  const custom=Boolean(d&&(draft.projectId!==d.projectId||draft.auth!==d.auth||(draft.model||'')!==(d.model||'')||(draft.effort||'')!==(d.effort||'')||(draft.permissionMode||'auto')!==(d.permissionMode||'auto')))
  return Boolean(draft.routing||hasText||hasImg||custom)
}
function defaultQuickNewChatState(){
  const pref=newChatSettings||{}
  const defaultAuth=pref.defaultAuth==='auto'
    ?'auto'
    :(pref.defaultAuth&&availableAuths.includes(pref.defaultAuth)?pref.defaultAuth:(availableAuths[0]||'chatgpt'))
  const defaultModel=defaultAuth!=='auto'&&pref.defaultAuth===defaultAuth?(pref.defaultModel||''):''
  const defaultEffort=defaultModel?(pref.defaultEffort||''):''
  const projectId=projects.length>1?'auto':projects[0].id
  return {projectId,auth:defaultAuth,model:defaultModel,effort:defaultEffort,permissionMode:'auto'}
}
function createQuickNewChat(){
  const defaults=defaultQuickNewChatState()
  const id=quickDraftNextId()
  const draft={
    id,
    key:'__new__/'+id,
    ...defaults,
    routing:false,
    problem:'',
    createdAt:Date.now()/1000,
    defaults:{...defaults}
  }
  quickDraftStore().push(draft)
  return draft
}
function removeQuickNewChat(id,key){
  const list=quickDraftStore()
  const idx=list.findIndex(d=>d.id===id)
  const found=idx>=0?list[idx]:null
  const k=key||found?.key
  if(idx>=0)list.splice(idx,1)
  if(k){
    if(typeof setDraft==='function')setDraft(k,'')
    else drafts.delete(k)
    if(typeof setDraftImages==='function')setDraftImages(k,[])
    else if(typeof draftImages!=='undefined')draftImages.delete(k)
    choices.delete(k)
    modeChoices.delete(k)
  }
}
function pruneEmptyQuickNewChats(keepId=null){
  for(const d of [...quickDraftStore()]){
    if(d.id===keepId)continue
    if(!quickDraftMeaningful(d))removeQuickNewChat(d.id,d.key)
  }
}
function syncQuickNewChatDiscard(){
  if(typeof composingNewChat==='undefined'||!composingNewChat)return
  const wrap=$('newChatDiscard')
  if(!wrap)return
  wrap.hidden=Boolean(quickNewChat?.routing)||!quickDraftMeaningful(quickNewChat)
}
function discardQuickNewChat(id){
  const draft=quickDraftStore().find(d=>d.id===id)
  if(!draft||draft.routing)return
  const wasViewing=composingNewChat&&quickNewChat?.id===id
  if(wasViewing)window.cancelDictation?.()
  removeQuickNewChat(draft.id,draft.key)
  if(wasViewing){
    composingNewChat=false
    quickNewChat={projectId:'auto',auth:null,model:'',effort:'',permissionMode:'auto',routing:false,problem:''}
    $('prompt').value=''
    if(typeof select==='function')select()
    else render()
  }else{
    render()
  }
}
function openQuickNewChat({voice=false,draftId=null}={}){
  if(!config)return
  if(!projects.length){
    if(!managedProjects)openCreateProjectDialog()
    else alert('Noch keine Projekte konfiguriert.')
    return
  }
  window.cancelDictation?.()
  if(current||composingNewChat)setDraft(draftKey(),$('prompt').value)
  const list=quickDraftStore()
  let target=draftId?list.find(d=>d.id===draftId):null
  if(!target&&!draftId){
    if(composingNewChat&&quickNewChat&&list.includes(quickNewChat)&&!quickDraftMeaningful(quickNewChat)){
      target=quickNewChat
    }else{
      target=createQuickNewChat()
    }
  }
  if(!target)return
  pruneEmptyQuickNewChats(target.id)
  current=null
  composingNewChat=true
  files=secretsTab=scriptsTab=false
  quickNewChat=target
  const key=draftKey()
  choices.delete(key)
  if(target.model||target.effort)choices.set(key,{model:target.model||'',effort:target.effort||''})
  if(target.permissionMode&&target.permissionMode!=='auto')modeChoices.set(key,target.permissionMode)
  else modeChoices.delete(key)
  $('prompt').value=drafts.get(key)||''
  const auth=target.auth
  if((auth==='google'||auth==='gemini-api-key'||auth==='mistral'||auth==='mistral-api-key')&&typeof loadAntigravityModels==='function')loadAntigravityModels(auth)
  document.body.classList.remove('drawer')
  if(typeof notifier!=='undefined'&&notifier)notifier.activeChanged(null,null,false)
  render()
  if(voice&&!$('dictate').hidden){
    $('dictate').click()
  }else if(typeof innerWidth==='undefined'||innerWidth>740){
    $('prompt').focus?.()
  }
}
function renderQuickNewChat(){
  if($('feed').dataset)delete $('feed').dataset.readingView
  renderChatActions(null,true)
  $('editChat').hidden=true
  if($('regenTitle'))$('regenTitle').hidden=true
  if($('moveChat'))$('moveChat').hidden=true
  $('title').textContent='Neuer Chat'
  $('title').disabled=$('toggle').hidden=true
  $('status').textContent=''
  $('status').title=''
  $('questionForm').hidden=true
  $('turnActions').hidden=true
  if($('contextUsage'))$('contextUsage').hidden=true
  if($('progressSteps'))$('progressSteps').hidden=true
  if($('waiting'))$('waiting').replaceChildren?.()
  $('feed').classList.remove('files-mode')
  const effectiveAgent=quickNewChat.auth==='auto'?'codex':(AUTH_BY_VALUE[quickNewChat.auth]?.agent||'codex')
  $('feed').dataset.agent=effectiveAgent
  $('warning').textContent=account.state==='error'?'ChatGPT-Anmeldung prüfen und erneut verbinden.':''
  $('warning').hidden=!$('warning').textContent
  $('login').hidden=!account.code
  $('code').textContent=account.code||''
  $('composer').hidden=false

  // Ensure selected projectId is still valid.
  if(quickNewChat.projectId!=='auto'&&!projects.some(pr=>pr.id===quickNewChat.projectId)){
    quickNewChat.projectId=projects.length>1?'auto':(projects[0]?.id||'auto')
  }
  const feed=$('feed')
  const cardSig=JSON.stringify([
    projects.map(pr=>[pr.id,pr.name,pr.description||'']),
    quickNewChat.id||'',
    quickNewChat.projectId,quickNewChat.routing,quickNewChat.problem,managedProjects
  ])
  if(feed.dataset.newChatSig!==cardSig||!feed.querySelector?.('.new-chat-card')){
    feed.dataset.newChatSig=cardSig
    const card=el('div','','new-chat-card')
    card.append(el('b','›_','logo'),el('h1','Neuer Chat'))
    card.append(el('p',projects.length>1
      ?'Starte direkt eine Aufgabe – das passende Projekt wird automatisch gewählt oder lässt sich hier festlegen.'
      :'Starte einen neuen Chat in „'+(projects[0]?.name||'Projekt')+'“.'))
    const field=el('label','','new-chat-field')
    field.append(document.createTextNode('Projekt'))
    const sel=el('select','')
    sel.id='newChatProject'
    sel.disabled=quickNewChat.routing
    if(projects.length>1)sel.append(new Option('✨ Automatisch auswählen','auto'))
    for(const pr of projects){
      const desc=(pr.description||'').trim()
      const label=desc?pr.name+' – '+(desc.length>60?desc.slice(0,59)+'…':desc):pr.name
      sel.append(new Option(label,pr.id))
    }
    sel.value=quickNewChat.projectId
    sel.onchange=()=>{quickNewChat.projectId=sel.value;renderQuickNewChat();if(typeof renderTree==='function')renderTree()}
    field.append(sel)
    card.append(field)
    const hintText=quickNewChat.projectId==='auto'
      ?'Ein kleines Modell ordnet die erste Nachricht anhand der Projektbeschreibungen und Repositories zu. Falls es nicht passt, lässt sich der Chat jederzeit in ein anderes Projekt verschieben.'
      :'Der Chat wird direkt in „'+(projects.find(pr=>pr.id===quickNewChat.projectId)?.name||'')+'“ angelegt.'
    card.append(el('div',hintText,'new-chat-routing-hint'))
    if(quickNewChat.problem){
      const err=el('div',quickNewChat.problem,'inline-error')
      err.setAttribute('role','alert')
      card.append(err)
    }
    if(quickNewChat.id){
      const discardWrap=el('div','','new-chat-discard')
      discardWrap.id='newChatDiscard'
      discardWrap.hidden=Boolean(quickNewChat.routing)||!quickDraftMeaningful(quickNewChat)
      const discardBtn=el('button','Entwurf verwerfen','new-chat-secondary')
      discardBtn.type='button'
      discardBtn.disabled=quickNewChat.routing
      discardBtn.onclick=()=>discardQuickNewChat(quickNewChat.id)
      discardWrap.append(discardBtn)
      card.append(discardWrap)
    }
    if(!managedProjects){
      const extra=el('div','','new-chat-extra-actions')
      const projBtn=el('button','＋ Neues Projekt anlegen','new-chat-secondary')
      projBtn.type='button'
      projBtn.disabled=quickNewChat.routing
      projBtn.onclick=openCreateProjectDialog
      extra.append(projBtn)
      card.append(extra)
    }
    feed.replaceChildren(card)
  }
  syncQuickNewChatDiscard()

  // Composer auth/model/effort/permissionMode controls
  const authMenu=$('chatAuth')
  const authOpts=authOptionsFor(quickNewChat.auth==='auto'?null:quickNewChat.auth)
  const menuItems=[...authOpts.map(o=>[o.value,shortAuthLabel(o,authOpts)]),['auto','Automatisch (per Auswahl)']]
  const authSig=JSON.stringify(menuItems)
  if(authMenu.dataset.list!==authSig){
    authMenu.dataset.list=authSig
    authMenu.replaceChildren(...menuItems.map(([v,label])=>new Option(label,v)))
  }
  authMenu.hidden=false
  authMenu.value=quickNewChat.auth||'chatgpt'
  authMenu.disabled=quickNewChat.routing

  if(quickNewChat.auth==='auto'){
    const m=$('model'), ef=$('effort')
    if(m.dataset.list!=='auto'){m.dataset.list='auto';m.replaceChildren(new Option('Automatisch',''))}
    m.value='';m.disabled=true
    if(ef.dataset.list!=='auto'){ef.dataset.list='auto';ef.replaceChildren(new Option('Automatisch',''))}
    ef.value='';ef.disabled=true
  }else{
    if((quickNewChat.auth==='google'||quickNewChat.auth==='gemini-api-key'||quickNewChat.auth==='mistral'||quickNewChat.auth==='mistral-api-key')&&typeof loadAntigravityModels==='function')loadAntigravityModels(quickNewChat.auth)
    renderModels({
      auth:quickNewChat.auth,
      agent:AUTH_BY_VALUE[quickNewChat.auth]?.agent||'codex',
      model:quickNewChat.model||null,
      effort:quickNewChat.effort||null,
      models:[],
      efforts:{}
    },quickNewChat.routing)
  }
  const mode=$('permissionMode')
  mode.hidden=quickNewChat.auth!=='google'&&quickNewChat.auth!=='gemini-api-key'&&quickNewChat.auth!=='mistral'&&quickNewChat.auth!=='mistral-api-key'
  mode.disabled=quickNewChat.routing
  if(!mode.hidden){
    mode.value=quickNewChat.permissionMode||'auto'
    mode.options[0].text='Auto (mit Prüfung)'
  }
  $('progress').hidden=!quickNewChat.routing
  if(quickNewChat.routing){
    renderProgressStep($('step'),{step:'sending',detail:'Passendes Projekt wird gewählt'})
    $('elapsed').textContent=''
  }
  $('send').disabled=quickNewChat.routing||(quickNewChat.auth==='chatgpt'&&account.state==='checking')
  updateTurnActions()
  window.updateSpeechActions?.()
  $('hint').textContent=quickNewChat.routing
    ?'Passendes Projekt wird ermittelt …'
    :quickNewChat.projectId==='auto'
      ?'Senden wählt automatisch das passende Projekt und startet den Chat.'
      :'Neuer Chat in „'+(projects.find(pr=>pr.id===quickNewChat.projectId)?.name||'')+'“.'
}
async function submitQuickNewChat(prompt,attached){
  const draft=quickNewChat
  if(!draft||draft.routing)return
  const origin=config
  const draftKeyVal=draftKey()
  draft.routing=true
  draft.problem=''
  const initialProjectId=draft.projectId
  let targetPid=draft.projectId
  let chosenAuth=draft.auth
  let chosenModel=chosenAuth==='auto'?null:($('model').value||draft.model||null)
  let chosenEffort=chosenAuth==='auto'?null:($('effort').value||draft.effort||null)
  const chosenPermMode=draft.permissionMode||'auto'
  render()
  try{
    let routeInfo=null
    if(targetPid==='auto'||chosenAuth==='auto'){
      routeInfo=await request('/route',{
        prompt,
        images:attached.map(i=>({name:i.name||'Bild'})),
        auth:chosenAuth,
        model:chosenModel,
        effort:chosenEffort
      })
      if(config!==origin)return
      if(targetPid==='auto')targetPid=routeInfo.projectId
      if(routeInfo.auth)chosenAuth=routeInfo.auth
      if(chosenModel==null&&routeInfo.model)chosenModel=routeInfo.model
      if(chosenEffort==null&&routeInfo.effort)chosenEffort=routeInfo.effort
    }
    const targetProj=projects.find(pr=>pr.id===targetPid)
    if(!targetProj)throw Error('Zielprojekt wurde nicht gefunden.')
    if(!chosenAuth||chosenAuth==='auto')chosenAuth=defaultAuthFor(targetProj)
    if(chosenAuth==='google'&&googleState!=='connected'){
      await googleAccount()
      if(config!==origin)return
      if(googleState!=='connected'){
        draft.routing=false
        render()
        $('settings').click()
        $('accountTab').click()
        return
      }
    }
    if(chosenAuth==='mistral'&&mistralState!=='connected'){
      await mistralAccount()
      if(config!==origin)return
      if(mistralState!=='connected'){
        draft.routing=false
        render()
        $('settings').click()
        $('accountTab').click()
        return
      }
    }
    if(chosenAuth==='chatgpt'&&account.state!=='connected'){
      draft.routing=false
      render()
      return manageLogin()
    }
    const createBody={auth:chosenAuth}
    if(chosenModel)createBody.model=chosenModel
    if(chosenEffort)createBody.effort=chosenEffort
    const created=await request('/'+targetPid+'/chats',createBody)
    if(config!==origin)return
    if(!Number.isFinite(created.createdAt))created.createdAt=Date.now()/1000
    localCreatedAt.set(targetPid+'/'+created.id,created.createdAt)
    const latestProj=projects.find(pr=>pr.id===targetPid)||targetProj
    if(!latestProj.chats.some(c=>c.id===created.id))latestProj.chats.push(created)
    if(routeInfo&&initialProjectId==='auto'){
      recentRouteNotices.set(targetPid+'/'+created.id,routeInfo)
    }
    const permMode=(chosenAuth==='google'||chosenAuth==='gemini-api-key'||chosenAuth==='mistral'||chosenAuth==='mistral-api-key')?chosenPermMode:undefined
    const stillViewing=composingNewChat&&quickNewChat===draft
    removeQuickNewChat(draft.id,draftKeyVal)
    draft.routing=false
    if(stillViewing){
      composingNewChat=false
      select(targetPid,created.id)
      await action('chat',{prompt,auth:chosenAuth,permissionMode:permMode,model:chosenModel,effort:chosenEffort},attached,{quickStart:true})
    }else{
      render()
      await action('chat',{prompt,auth:chosenAuth,permissionMode:permMode,model:chosenModel,effort:chosenEffort},attached,{quickStart:true,targetProjectId:targetPid,targetChatId:created.id})
    }
  }catch(err){
    if(config!==origin)return
    draft.routing=false
    draft.problem=err.message||'Chat konnte nicht erstellt werden.'
    render()
  }
}
let moveSource=null
function openMoveChatDialog(){
  const p=project(), chat=selectedChat()
  if(!p||!chat||chat.id==='main'||projects.length<2)return
  const others=projects.filter(item=>item.id!==p.id)
  if(!others.length)return
  const sel=$('moveTargetProject')
  sel.replaceChildren(...others.map(item=>{
    const desc=(item.description||'').trim()
    const label=desc?item.name+' – '+(desc.length>60?desc.slice(0,59)+'…':desc):item.name
    return new Option(label,item.id)
  }))
  const key=p.id+'/'+chat.id, task=actions.get(key)
  const restart=task?.quickStart?task:null
  moveSource={key,restart}
  const hasHistory=(chat.lastSeq||0)>0
  const queued=chat.progress?.queued?.length||chat.progress?.steering?.length
  const busy=Boolean(queued||(!restart&&(task||chat.progress)))
  const hint=$('moveChatHint')
  if(queued)hint.textContent='Bitte leere zuerst die Warteschlange oder warte, bis alle Nachrichten bearbeitet sind.'
  else if(busy)hint.textContent='Bitte warte, bis der laufende Auftrag beendet ist.'
  else if(restart)hint.textContent='Der erste Auftrag in „'+p.name+'“ wird gestoppt. Deine Nachricht und alle Bilder werden im Zielprojekt erneut gesendet. Bisherige Änderungen bleiben in „'+p.name+'“.'
  else if(hasHistory)hint.textContent='Verlauf und Bilder von „'+chat.name+'“ werden von „'+p.name+'“ in das Zielprojekt verschoben. Beim nächsten Auftrag arbeitet der Agent dort mit Kontext-Übergabe weiter.'
  else hint.textContent='Der leere Chat „'+chat.name+'“ wird direkt von „'+p.name+'“ in das Zielprojekt verschoben.'
  $('moveRerunWrap').hidden=!!restart||busy||!hasHistory
  $('moveRerunPrompt').checked=false
  $('moveChatError').hidden=true
  $('moveChatError').textContent=''
  $('confirmMoveChat').textContent=restart?'Verschieben und neu starten':'Verschieben'
  $('confirmMoveChat').disabled=busy
  $('moveChatDialog').showModal()
}
if($('moveChat'))$('moveChat').onclick=openMoveChatDialog
if($('moveChatDialog')){
  $('moveChatDialog').oncancel=e=>{if($('cancelMoveChat').disabled)e.preventDefault()}
  $('moveChatDialog').onclose=()=>{moveSource=null}
}
if($('cancelMoveChat'))$('cancelMoveChat').onclick=()=>$('moveChatDialog').close()
if($('moveChatForm'))$('moveChatForm').onsubmit=async e=>{
  e.preventDefault()
  const p=project(), chat=selectedChat(), targetPid=$('moveTargetProject').value
  if(!p||!chat||!targetPid||$('confirmMoveChat').disabled)return
  const srcPid=p.id, srcCid=chat.id, oldKey=srcPid+'/'+srcCid
  if(moveSource?.key!==oldKey)return
  const {restart}=moveSource
  const rerun=!$('moveRerunWrap').hidden&&$('moveRerunPrompt').checked
  const origin=config
  $('confirmMoveChat').disabled=true
  $('cancelMoveChat').disabled=true
  $('moveTargetProject').disabled=true
  $('moveChatError').hidden=true
  let finishMove, moved=false
  if(restart){
    restart.moving=new Promise(resolve=>{finishMove=resolve})
    $('confirmMoveChat').textContent='Wird verschoben …'
  }
  try{
    const body={chatId:srcCid,targetProjectId:targetPid}
    if(restart)body.interruptRequestId=restart.requestId
    const res=await request('/'+srcPid+'/move',body)
    moved=true
    if(config!==origin)return
    listRequest=null
    const newCid=res.chatId||srcCid
    const newKey=targetPid+'/'+newCid
    const srcProj=projects.find(item=>item.id===srcPid)
    if(srcProj&&Array.isArray(srcProj.chats))srcProj.chats=srcProj.chats.filter(c=>c.id!==srcCid)
    const dstProj=projects.find(item=>item.id===targetPid)
    if(dstProj&&res.chat){
      dstProj.chats=(dstProj.chats||[]).filter(c=>c.id!==newCid)
      dstProj.chats.push(res.chat)
    }
    if(drafts.has(oldKey)){setDraft(newKey,drafts.get(oldKey));setDraft(oldKey,'')}
    if(typeof draftImages!=='undefined'&&draftImages.has(oldKey)){
      setDraftImages(newKey,draftImages.get(oldKey))
      setDraftImages(oldKey,[])
    }
    if(choices.has(oldKey)){choices.set(newKey,choices.get(oldKey));choices.delete(oldKey)}
    if(modeChoices.has(oldKey)){modeChoices.set(newKey,modeChoices.get(oldKey));modeChoices.delete(oldKey)}
    recentRouteNotices.delete(oldKey)
    if(historyCache)historyCache.reset()
    $('moveChatDialog').close()
    if(draftKey()===oldKey)$('prompt').value=''
    select(targetPid,newCid)
    if(restart){
      const {prompt,auth,model,effort,permissionMode,previewImages}=restart
      action('chat',{prompt,auth,model,effort,permissionMode},previewImages,{quickStart:true,keepDraft:true})
    }else if(rerun&&res.lastUserPrompt){
      const movedChat=res.chat||selectedChat()
      const auth=movedChat?.auth||dstProj?.auth||'chatgpt'
      action('chat',{
        prompt:res.lastUserPrompt,
        model:movedChat?.model||null,
        effort:movedChat?.effort||null,
        permissionMode:(auth==='google'||auth==='gemini-api-key'||auth==='mistral'||auth==='mistral-api-key')?(movedChat?.permissionMode||'auto'):undefined
      })
    }else{
      refreshList()
    }
  }catch(err){
    if(config===origin){
      $('moveChatError').textContent=err.message
      $('moveChatError').hidden=false
    }
  }finally{
    finishMove?.(moved)
    $('confirmMoveChat').disabled=false
    $('cancelMoveChat').disabled=false
    $('moveTargetProject').disabled=false
    if(restart)$('confirmMoveChat').textContent='Verschieben und neu starten'
  }
}
function settingsModelsFor(auth){
  if(!auth||auth==='auto')return {list:[],efforts:{},loading:false}
  const opt=AUTH_BY_VALUE[auth]
  if(!opt)return {list:[],efforts:{},loading:false}
  if(opt.agent==='antigravity'||opt.agent==='vibe'){
    const map=agyCatalogs[auth]||{}
    const list=Object.keys(map)
    return {list,efforts:map,loading:!list.length&&agyModelRequests.has(auth)}
  }
  return {list:models,efforts:catalog,loading:false}
}
function pickFastAgyModel(list){
  for(const m of list||[]){
    if(typeof m==='string'&&/hydrogen|flash/i.test(m))return m
  }
  return null
}
function pickFastVibeModel(list){
  for(const m of list||[]){
    if(typeof m==='string'&&/small|mini|nano|flash/i.test(m))return m
  }
  return null
}
function resolveRouterDisplay(selectedAuth){
  const info=typeof resolvedRouter!=='undefined'?resolvedRouter:null
  const isAutoAuth=!selectedAuth
  const effAuth=isAutoAuth?(info?.auto?.auth||null):selectedAuth
  if(!effAuth){
    return info?{auth:null,model:null,effort:null,disconnected:true}:null
  }
  const byAuth=info?.byAuth?.[effAuth]
  let effModel=(isAutoAuth?info?.auto?.model:null)||byAuth?.model||null
  const opt=AUTH_BY_VALUE[effAuth]
  const isAgy=opt?.agent==='antigravity'
  const isVibe=opt?.agent==='vibe'
  if(!effModel&&isAgy){
    effModel=pickFastAgyModel(Object.keys(agyCatalogs[effAuth]||{}))
  }else if(!effModel&&isVibe){
    effModel=pickFastVibeModel(Object.keys(agyCatalogs[effAuth]||{}))
  }
  const levels=settingsModelsFor(effAuth).efforts[effModel]||[]
  const effEffort=(isAutoAuth?info?.auto?.effort:null)||byAuth?.effort||
    ['off','none','minimal','low','medium','high'].find(v=>levels.includes(v))
  const loading=Boolean((isAgy||isVibe)&&!effModel&&agyModelRequests.has(effAuth))
  return {auth:effAuth,model:effModel,effort:effEffort,isAgy,isVibe,loading,disconnected:false}
}
function renderRouterAutoSummary(selectedAuth,selectedModel){
  const box=$('routerAutoSummary')
  if(!box)return
  if(selectedAuth&&selectedModel){
    box.hidden=true
    box.textContent=''
    return
  }
  const eff=resolveRouterDisplay(selectedAuth)
  if(!eff){
    box.hidden=true
    box.textContent=''
    return
  }
  box.hidden=false
  if(eff.disconnected){
    box.textContent='Kein Konto verbunden. Die automatische Auswahl verwendet das zuletzt aktive Projekt.'
    return
  }
  const effortLabel=effortNames[eff.effort]||eff.effort
  const prefix=!selectedAuth
    ?'Titel und Vorschläge nutzen ein kleines Modell des jeweiligen Chat-Zugangs. Projektauswahl: '+authLabel(eff.auth)+' · '
    :'Automatische Modellwahl: '
  if(eff.model){
    box.textContent=prefix+eff.model+(effortLabel?' (Denken: '+effortLabel+')':'')
  }else if(eff.loading){
    box.textContent=prefix+'Modell wird geladen …'
  }else{
    box.textContent=prefix+'Kein kleines Modell bekannt. Der Zugang wird beim Aufruf geprüft.'
  }
}
function renderNewChatSettings(reset=false){
  if(reset){
    for(const id of ['defaultChatAuth','defaultChatModel','defaultChatEffort','routerAuth','routerModel','shareChatContext']){
      if($(id)?.dataset)delete $(id).dataset.loaded
    }
  }
  const dAuth=$('defaultChatAuth'), dModel=$('defaultChatModel'), dEffort=$('defaultChatEffort')
  const rAuth=$('routerAuth'), rModel=$('routerModel')
  if(!dAuth||!dModel||!dEffort||!rAuth||!rModel)return
  const cur=newChatSettings||{}
  const prevDAuth=dAuth.dataset.loaded?dAuth.value:(cur.defaultAuth||'')
  const prevDModel=dModel.dataset.loaded?dModel.value:(cur.defaultModel||'')
  const prevDEffort=dEffort.dataset.loaded?dEffort.value:(cur.defaultEffort||'')
  const prevRAuth=rAuth.dataset.loaded?rAuth.value:(cur.routerAuth||'')
  const prevRModel=rModel.dataset.loaded?rModel.value:(cur.routerModel||'')

  const authOpts=authOptionsFor()
  const dAuthList=[['','Projekt-Standard'],['auto','Automatisch (per Hilfsmodell)'],...authOpts.map(o=>[o.value,o.label])]
  if(prevDAuth&&!dAuthList.some(([v])=>v===prevDAuth))dAuthList.push([prevDAuth,authLabel(prevDAuth)])
  dAuth.replaceChildren(...dAuthList.map(([v,l])=>new Option(l,v)))
  dAuth.value=prevDAuth
  dAuth.dataset.loaded='1'

  const dmInfo=settingsModelsFor(dAuth.value)
  const dmDisabled=!dAuth.value||dAuth.value==='auto'
  const dmItems=[['',dmDisabled?(dAuth.value==='auto'?'Automatisch':'Projekt-Standard'):(dmInfo.loading?'Modelle werden geladen …':'Standard')],...dmInfo.list.map(m=>[m,m])]
  if(!dmDisabled&&prevDModel&&!dmItems.some(([v])=>v===prevDModel))dmItems.push([prevDModel,prevDModel])
  dModel.replaceChildren(...dmItems.map(([v,l])=>new Option(l,v)))
  dModel.value=dmDisabled?'':prevDModel
  dModel.disabled=dmDisabled
  dModel.dataset.loaded='1'

  const deLevels=(!dmDisabled&&dModel.value)?(dmInfo.efforts[dModel.value]||[]):[]
  const deDisabled=dmDisabled||!dModel.value||(!deLevels.length&&!prevDEffort)
  const deItems=[['','Sitzungs-Standard'],...deLevels.map(v=>[v,effortNames[v]||v])]
  if(!dmDisabled&&dModel.value&&prevDEffort&&!deItems.some(([v])=>v===prevDEffort))deItems.push([prevDEffort,effortNames[prevDEffort]||prevDEffort])
  dEffort.replaceChildren(...deItems.map(([v,l])=>new Option(l,v)))
  dEffort.value=(!dmDisabled&&dModel.value)?prevDEffort:''
  dEffort.disabled=deDisabled
  dEffort.dataset.loaded='1'

  const rAuthList=[['','Automatisch (je nach Aufgabe)'],...authOpts.map(o=>[o.value,o.label])]
  if(prevRAuth&&!rAuthList.some(([v])=>v===prevRAuth))rAuthList.push([prevRAuth,authLabel(prevRAuth)])
  rAuth.replaceChildren(...rAuthList.map(([v,l])=>new Option(l,v)))
  rAuth.value=prevRAuth
  rAuth.dataset.loaded='1'

  const rmInfo=settingsModelsFor(rAuth.value)
  const rmDisabled=!rAuth.value
  const effAuto=resolveRouterDisplay(rAuth.value)
  const autoLabel='Automatisch je Zugang'
  const stdLabel=rmInfo.loading
    ?'Modelle werden geladen …'
    :(effAuto?.model?'Automatisch ('+effAuto.model+')':'Automatisch (kleines Modell)')
  const rmItems=[['',rmDisabled?autoLabel:stdLabel],...rmInfo.list.map(m=>[m,m])]
  if(!rmDisabled&&prevRModel&&!rmItems.some(([v])=>v===prevRModel))rmItems.push([prevRModel,prevRModel])
  rModel.replaceChildren(...rmItems.map(([v,l])=>new Option(l,v)))
  rModel.value=rmDisabled?'':prevRModel
  rModel.disabled=rmDisabled
  rModel.dataset.loaded='1'
  const share=$('shareChatContext')
  if(!share.dataset.loaded)share.checked=cur.shareChatContext===true
  share.dataset.loaded='1'
  share.disabled=rmDisabled
  $('shareChatContextRow').hidden=rmDisabled
  renderRouterAutoSummary(rAuth.value,rModel.disabled?'':rModel.value)
}
async function loadNewChatSettings(){
  const origin=config
  if($('defaultsSettingsError'))$('defaultsSettingsError').hidden=true
  if($('defaultsSettingsStatus'))$('defaultsSettingsStatus').textContent=''
  loadModels()
  for(const a of availableAuths){
    if((a==='google'||a==='gemini-api-key'||a==='mistral'||a==='mistral-api-key')&&typeof loadAntigravityModels==='function')loadAntigravityModels(a)
  }
  try{
    const data=await request('/settings')
    if(config!==origin)return
    if(data?.newChat&&typeof data.newChat==='object')newChatSettings=data.newChat
    if(typeof data?.managedProjects==='boolean')managedProjects=data.managedProjects
    if(data?.resolvedRouter&&typeof data.resolvedRouter==='object')resolvedRouter=data.resolvedRouter
    renderNewChatSettings(true)
  }catch(e){
    if(config===origin&&$('defaultsSettingsError')){
      $('defaultsSettingsError').textContent=e.message
      $('defaultsSettingsError').hidden=false
    }
  }
}
if($('defaultChatAuth'))$('defaultChatAuth').onchange=()=>{
  if($('defaultChatModel'))$('defaultChatModel').value=''
  if($('defaultChatEffort'))$('defaultChatEffort').value=''
  const v=$('defaultChatAuth').value
  if((v==='google'||v==='gemini-api-key'||v==='mistral'||v==='mistral-api-key')&&typeof loadAntigravityModels==='function')loadAntigravityModels(v)
  renderNewChatSettings()
}
if($('defaultChatModel'))$('defaultChatModel').onchange=()=>{
  if($('defaultChatEffort'))$('defaultChatEffort').value=''
  renderNewChatSettings()
}
if($('routerAuth'))$('routerAuth').onchange=()=>{
  if($('routerModel'))$('routerModel').value=''
  $('shareChatContext').checked=false
  const v=$('routerAuth').value
  if((v==='google'||v==='gemini-api-key'||v==='mistral'||v==='mistral-api-key')&&typeof loadAntigravityModels==='function')loadAntigravityModels(v)
  renderNewChatSettings()
}
if($('routerModel'))$('routerModel').onchange=()=>renderNewChatSettings()
if($('newChatSettingsForm'))$('newChatSettingsForm').onsubmit=async e=>{
  e.preventDefault()
  const origin=config
  $('defaultsSettingsError').hidden=true
  $('defaultsSettingsStatus').textContent=''
  $('saveDefaultsBtn').disabled=true
  try{
    const payload={
      newChat:{
        defaultAuth:$('defaultChatAuth').value||null,
        defaultModel:$('defaultChatModel').disabled?null:($('defaultChatModel').value||null),
        defaultEffort:$('defaultChatEffort').disabled?null:($('defaultChatEffort').value||null),
        routerAuth:$('routerAuth').value||null,
        shareChatContext:!$('shareChatContext').disabled&&$('shareChatContext').checked,
        routerModel:$('routerModel').disabled?null:($('routerModel').value||null)
      }
    }
    const res=await request('/settings',payload)
    if(config!==origin)return
    if(res?.newChat)newChatSettings=res.newChat
    if(res?.resolvedRouter&&typeof res.resolvedRouter==='object')resolvedRouter=res.resolvedRouter
    renderNewChatSettings(true)
    $('defaultsSettingsStatus').textContent='Einstellungen gespeichert.'
  }catch(err){
    if(config===origin){
      $('defaultsSettingsError').textContent=err.message
      $('defaultsSettingsError').hidden=false
    }
  }finally{$('saveDefaultsBtn').disabled=false}
}
const sessionFailures=new Map()
function renderSessionRecovery(key){
  const failure=sessionFailures.get(key)
  if(!failure||actions.has(key))return false
  $('sessionRecovery').hidden=false
  $('recoveryReason').textContent=failure.reason
  function resolve(choice){
    if(key!==draftKey()||sessionFailures.get(key)!==failure||actions.has(key))return
    sessionFailures.delete(key)
    if(choice==='edit'){
      render()
      $('prompt').focus()
      return
    }
    const body={...failure.body}
    if(choice==='recover')body.recoverSession=failure.fingerprint
    return action('chat',body,failure.localImages,{retry:true})
  }
  $('retrySession').onclick=()=>resolve('retry')
  $('recoverSession').onclick=()=>resolve('recover')
  $('editRecoveryDraft').onclick=()=>resolve('edit')
  return true
}
async function action(method,body={},localImages=[],{retry=false,quickStart=false,keepDraft=false,targetProjectId=null,targetChatId=null}={}){
  const p=targetProjectId?projects.find(item=>item.id===targetProjectId):project()
  if(!p)return
  const isChat=method==='chat'
  const cid=targetChatId||chatId()
  const key=targetProjectId&&targetChatId?targetProjectId+'/'+targetChatId:draftKey()
  const actionKey=isChat?key:method+':'+p.id
  if(actions.has(actionKey))return
  const task={started:Date.now()/1000,label:{stop:body.discardVm?'VM wird gelöscht …':'Sicherung und Stopp …',start:'VM startet …',chat:''}[method]}
  if(isChat){
    body.supportsQuestions=true
    body.chatId=cid
    if(!keepDraft){
      if(typeof setDraft==='function')setDraft(key,'')
      else drafts.delete(key)
      if(typeof setDraftImages==='function')setDraftImages(key,[])
      if(key===draftKey())$('prompt').value=''
    }
    restored.delete(key)
    if(!retry)body.requestId=crypto.getRandomValues(new Uint32Array(4)).join('-')
    Object.assign(task,body,{previewImages:localImages,quickStart})
    if(key===draftKey()){
      const feed=$('feed')
      feed.querySelector('.empty')?.remove()
      const pending=el('article',body.prompt||'','you pending')
      if(body.prompt)renderMessage(pending)
      if(localImages.length){
        const strip=el('div','','message-images')
        for(const img of localImages){
          const btn=el('button','','chat-image')
          btn.type='button'
          btn.title=img.name||'Bild'
          btn.append(el('span',img.name||'Bild','chat-image-label'))
          if(typeof attachChatImage==='function')attachChatImage(btn,{...img,remote:false})
          strip.append(btn)
        }
        pending.append(strip)
      }
      stamp(pending,task.started)
      feed.append(pending)
      feed.scrollTop=feed.scrollHeight
    }
  }
  actions.set(actionKey,task)
  setTimeout(refresh,350)
  render()
  try{
    if(isChat&&localImages.length&&!retry){
      body.images=await uploadDraftImages(p.id,localImages)
      // The move may have overtaken the upload, before /chat even started.
      if(task.moving&&await task.moving)return
    }
    await request('/'+p.id+'/'+method,body)
    if(isChat){choices.delete(key);modeChoices.delete(key)}
  }
  catch(error){
    if(task.moving&&await task.moving)return
    if(isChat&&/\bHTTP 409\b/.test(error?.message||'')){
      if(typeof googleState!=='undefined'&&googleState==='connected')googleState='unknown'
      if(typeof mistralState!=='undefined'&&mistralState==='connected')mistralState='unknown'
    }
    if(isChat&&!task.accepted){
      const match=/codex · session\/load · ACP-Fehler .+? · Sitzung \(SHA-256\) ([a-f0-9]{12})(?: · ([^\n]+))?/i.exec(error.message)
      if(match&&!draftTextFor(key)&&!hasDraftImagesFor(key)){
        sessionFailures.set(key,{body,localImages,fingerprint:match[1],reason:match[2]||'Die gespeicherte Sitzung ist nicht verfügbar.'})
      }
      let saved=false
      if(body.prompt){
        if(key!==draftKey()&&!drafts.get(key)){
          if(typeof setDraft==='function')setDraft(key,body.prompt)
          else drafts.set(key,body.prompt)
          saved=true
        }
        if(key===draftKey()&&!$('prompt').value){
          $('prompt').value=body.prompt
          if(typeof setDraft==='function')setDraft(key,body.prompt)
          saved=true
        }
      }
      if(localImages.length&&typeof setDraftImages==='function'){
        if(key!==draftKey()&&!draftImages.get(key)?.length){setDraftImages(key,localImages);saved=true}
        if(key===draftKey()&&!currentDraftImages().length){setDraftImages(key,localImages);saved=true}
      }
      if(saved)restored.set(key,{requestId:body.requestId,text:body.prompt||'',hadImages:localImages.length>0})
    }
  }finally{if(isChat)limitsLoadedAt=0;actions.delete(actionKey);render();refresh()}
}
$('toggle').onclick=()=>action(project().status==='off'?'start':'stop')
for(const method of ['steer','queue','interrupt']){
  $(method).onclick=async()=>{
    const key=draftKey(), input=$('prompt'), original=input.value
    const prompt=method==='interrupt'?'':original.trim()
    const attached=method==='interrupt'||typeof currentDraftImages!=='function'?[]:[...currentDraftImages()]
    if(!prompt&&!attached.length&&method!=='interrupt')return input.focus()
    const button=$(method)
    button.disabled=true
    try{
      const payload={chatId:chatId(),prompt}
      if(attached.length)payload.images=await uploadDraftImages(current,attached)
      const res=await request('/'+current+'/'+method,payload)
      const chat=selectedChat()
      if(chat?.progress&&Array.isArray(res?.queued))chat.progress.queued=res.queued
      if(chat?.progress&&Array.isArray(res?.queuedItems))chat.progress.queuedItems=res.queuedItems
      if(prompt&&drafts.get(key)===original){
        if(typeof setDraft==='function')setDraft(key,'')
        else drafts.delete(key)
      }
      if(prompt&&key===draftKey()&&input.value===original){
        input.value=''
        if(typeof setDraft==='function')setDraft(key,'')
      }
      if(attached.length&&typeof setDraftImages==='function')setDraftImages(key,[])
    }catch{}
    finally{button.disabled=false;render();refresh()}
  }
}
$('composer').onsubmit=async e=>{
  e.preventDefault()
  if(window.cancelDictation && !$('speechBar').hidden)return $($('turnActions').hidden?'sendSpeech':'queueSpeech').click()
  const prompt=$('prompt').value.trim()
  const attached=typeof currentDraftImages==='function'?[...currentDraftImages()]:[]
  if((prompt||attached.length)&&!$('turnActions').hidden)return $('queue').click()
  if((prompt||attached.length)&&!$('send').disabled){
    if(composingNewChat)return submitQuickNewChat(prompt,attached)
    const chat=selectedChat(), auth=chat?.auth||project().auth
    if(auth==='google'&&googleState!=='connected'){
      const key=draftKey()
      await googleAccount()
      if(key!==draftKey()||prompt!==$('prompt').value.trim()||$('send').disabled)return
    }
    if(auth==='google'&&googleState!=='connected'){
      $('settings').click()
      $('accountTab').click()
      return
    }
    if(auth==='mistral'&&mistralState!=='connected'){
      const key=draftKey()
      await mistralAccount()
      if(key!==draftKey()||prompt!==$('prompt').value.trim()||$('send').disabled)return
    }
    if(auth==='mistral'&&mistralState!=='connected'){
      $('settings').click()
      $('accountTab').click()
      return
    }
    if(auth==='chatgpt'&&account.state!=='connected')return manageLogin()
    action('chat',{prompt,auth:canEditChatAuth(project(),chat)?auth:undefined,permissionMode:$('permissionMode').hidden?undefined:$('permissionMode').value,model:$('model').value||null,effort:$('effort').value||null},attached)
  }
}
$('prompt').onkeydown=e=>{
  if(e.key!=='Enter'||e.shiftKey||e.isComposing||window.Android)return
  if($('speechBar').hidden&&!$('acceptSuggestion').hidden&&!$('prompt').value){
    e.preventDefault()
    acceptSuggestion()
    return
  }
  if(enterSubmits()){e.preventDefault();$('composer').requestSubmit()}
}
if(window.desktop)$('address').value='http://127.0.0.1:8765'
async function restore(){
  try{
    saved=await transport({vault:'load'})
    if(saved){
      $('forget').hidden=false
      $('address').value=saved.url
      updateTokenField()
      await connect(saved)
    }
  }catch(e){
    $('forget').hidden=false
    $('problem').textContent='Gespeicherte Anmeldung konnte nicht geladen werden.'
    if(typeof recordError==='function')recordError({operation:'Gespeicherte Anmeldung laden',error:e})
  }
  if(!config)$('connection').showModal()
}
restore()
let pollTimer=null
function pollDelay(){
  if(pollErrorStreak>0)return Math.min(15000,2500*Math.pow(2,pollErrorStreak-1))
  return actions.size||projects.some(p=>p.busy)?850:2500
}
function schedulePoll(delay){
  if(pollTimer){clearTimeout(pollTimer);pollTimer=null}
  pollTimer=setTimeout(poll,delay??pollDelay())
}
function poll(){
  pollTimer=null
  if(typeof document!=='undefined'&&document.hidden){
    schedulePoll(5000)
    return
  }
  refresh()
  schedulePoll()
}
schedulePoll(2500)
document.addEventListener?.('visibilitychange',()=>{
  if(!document.hidden&&config){
    pollErrorStreak=0
    refresh()
    schedulePoll()
  }
})

historyCache=typeof createHistoryCache==='function'?createHistoryCache({
  transport,
  getServerUrl:()=>config?.url||''
}):null

notifier=typeof createNotifier==='function'?createNotifier({
  $,transport,request,
  isDesktop:Boolean(window.desktop),
  isAndroid:Boolean(window.Android),
  storage:localStorage,
  getConfig:()=>config,
  onOpenChat:(pid,cid)=>{
    if($('connection').open&&config)$('connection').close()
    select(pid,cid)
  },
  onRefresh:()=>refresh()
}):null
notifier?.bindSettings()
window.openLatestCompletion=()=>{
  notifier?.requestLatestCompletion()
  if(config)refreshList()
}
window.openChat=(pid,cid)=>{
  if(!notifier?.requestOpenChat(pid,cid,projects)&&config&&pid)refreshList()
}
window.refreshNow=()=>{if(config){refreshView();refreshList();refreshAccount(true)}}
window.pushStatusChanged=()=>{
  if($('connection').open&&!$('notificationsSettings').hidden)notifier?.refreshSettings()
}
window.desktop?.onOpenChat?.(target=>window.openChat(target?.projectId,target?.chatId))
window.desktop?.onNotificationAction?.(payload=>notifier?.handleNotificationAction(payload))
window.addEventListener('focus',()=>{
  if(current&&!files&&!secretsTab&&!scriptsTab)notifier?.activeChanged(current,chatId(),true)
})

$('feed').addEventListener('click',async event=>{
  const link=event.target.closest('article a')
  if(!link)return
  event.preventDefault()
  try{await transport({external:link.href})}
  catch(e){recordError({operation:'Link öffnen',error:e,url:link.href})}
})

$('serverSecretModeText').onclick=()=>{
  serverSecretFileMode=false
  $('serverSecretModeText').setAttribute('aria-pressed','true')
  $('serverSecretModeFile').setAttribute('aria-pressed','false')
  $('serverSecretTextWrap').hidden=false
  $('serverSecretFileWrap').hidden=true
}
$('serverSecretModeFile').onclick=()=>{
  serverSecretFileMode=true
  $('serverSecretModeText').setAttribute('aria-pressed','false')
  $('serverSecretModeFile').setAttribute('aria-pressed','true')
  $('serverSecretTextWrap').hidden=true
  $('serverSecretFileWrap').hidden=false
}
$('serverSecretReveal').onclick=()=>{
  const masked=$('serverSecretValue').classList.toggle('secret-masked')
  $('serverSecretReveal').textContent=masked?'Anzeigen':'Verbergen'
}
$('serverSecretFile').onchange=()=>{
  const f=$('serverSecretFile').files?.[0]
  $('serverSecretFileInfo').textContent=f?f.name+' ('+formatBytes(f.size)+')':''
  if(f&&!editingServerSecret&&!$('serverSecretName').value.trim()){
    const clean=f.name.replace(/[^A-Za-z0-9._-]/g,'-').replace(/^[.-]+/,'').slice(0,128)
    if(clean)$('serverSecretName').value=clean
  }
}
$('serverSecretCancel').onclick=resetServerSecretForm
$('serverSecretForm').onsubmit=async e=>{
  e.preventDefault()
  $('serverSecretFormError').hidden=true
  $('serverSecretSubmit').disabled=true
  try{
    const name=$('serverSecretName').value.trim()
    const description=$('serverSecretDesc').value.trim()
    const body={name,description,action:editingServerSecret?'set':'create'}
    if(!editingServerSecret)body.access=readServerSecretAccess()
    if(serverSecretFileMode){
      const file=$('serverSecretFile').files?.[0]
      if(file){
        body.content=await readFileAsBase64(file)
        body.encoding='base64'
      }else if(!editingServerSecret){
        throw Error('Bitte eine Datei auswählen.')
      }
    }else{
      const val=$('serverSecretValue').value
      if(val){
        body.content=val
        body.encoding='utf8'
      }else if(!editingServerSecret){
        throw Error('Bitte einen Wert eingeben.')
      }
    }
    await request('/secrets',body)
    resetServerSecretForm()
    await loadServerSecrets()
    lastView=''
    refresh()
  }catch(err){
    $('serverSecretFormError').textContent=err.message
    $('serverSecretFormError').hidden=false
  }finally{$('serverSecretSubmit').disabled=false}
}

// React to reading gestures only. Rendering a reply can also scroll the feed.
function setupMobileChat(){
  const more=$('moreChat'), panel=$('headerActions'), feed=$('feed')
  const mobile=matchMedia('(max-width:740px)')
  const close=()=>more.setAttribute('aria-expanded','false')
  more.onclick=()=>more.setAttribute('aria-expanded',String(more.getAttribute('aria-expanded')!=='true'))
  document.addEventListener('click',e=>{
    if(!more.contains(e.target))close()
  })
  document.addEventListener('focusin',e=>{
    if(e.target!==more&&!panel.contains(e.target))close()
  })
  const reveal=()=>document.body.classList.remove('reading-chat')
  const reset=()=>{close();reveal()}
  mobile.addEventListener('change',reset)
  $('prompt').addEventListener('focus',reveal)
  // Moving the field on pointerdown can redirect the tap before it receives focus.
  $('prompt').addEventListener('click',reveal)
  $('backToList').addEventListener('click',reset)
  new MutationObserver(reset).observe(feed,{attributes:true,attributeFilter:['data-reading-view']})
  let distance=0, lastY=0
  function move(delta){
    if(!mobile.matches||!feed.dataset.readingView||!delta)return
    if(distance*delta<0)distance=0
    distance+=delta
    if(Math.abs(distance)<14)return
    distance=0
    if(delta<0)reveal()
    else if(feed.scrollHeight>feed.clientHeight){
      close()
      document.body.classList.add('reading-chat')
    }
  }
  feed.addEventListener('touchstart',e=>{lastY=e.touches[0].clientY;distance=0},{passive:true})
  feed.addEventListener('touchmove',e=>{
    if(e.touches.length!==1)return
    const y=e.touches[0].clientY
    move(lastY-y)
    lastY=y
  },{passive:true})
  feed.addEventListener('wheel',e=>{if(!e.ctrlKey)move(e.deltaY)},{passive:true})
}
if($('moreChat'))setupMobileChat()

if(window.Android || window.desktop){
  const mic=$('dictate'), field=$('prompt'), bar=$('speechBar'), status=$('speechStatus')
  const stop=$('stopSpeech'), send=$('sendSpeech'), steer=$('steerSpeech'), queue=$('queueSpeech')
  const controls=[stop,send,steer,queue]
  let active
  mic.hidden=false
  const voiceNew=$('newVoiceChat')
  if(voiceNew){
    voiceNew.hidden=false
    voiceNew.onclick=()=>{if(typeof openQuickNewChat==='function')openQuickNewChat({voice:true})}
  }
  if(window.desktop)mic.title='Diktat · Audio wird nach Stopp oder Senden über den Controller an OpenAI übertragen'
  function syncActions(){
    const running=!$('turnActions').hidden
    bar.hidden=stop.hidden=!active
    send.hidden=!active || running
    steer.hidden=queue.hidden=!active || !running
  }
  window.updateSpeechActions=syncActions
  function setDisabled(disabled){
    for(const button of controls)button.disabled=disabled
  }
  function statusLabel(action,desktop){
    const prefix=desktop?'OpenAI transkribiert':'Transkribiere'
    if(action==='steer')return prefix+(desktop?' und lenkt um …':' und lenke um …')
    if(action==='queue')return prefix+(desktop?' und reiht ein …':' und reihe ein …')
    if(action==='send')return prefix+(desktop?' und sendet …':' und sende …')
    return prefix+' …'
  }
  function reset(){
    clearInterval(active.timer)
    active=null
    field.readOnly=false
    syncActions()
    $('composer').classList.remove('recording')
  }
  function insert(d,words){
    if(d.key!==draftKey() || field.value!==d.preview || !words)return false
    const left=/\S$/.test(d.before.slice(0,d.start))?' ':''
    const right=/^[\p{L}\p{N}]/u.test(d.before.slice(d.end))?' ':''
    field.value=d.before
    field.setRangeText(left+words+right,d.start,d.end,'end')
    d.preview=field.value
    field.dispatchEvent(new Event('input',{bubbles:true}))
    return true
  }
  window.speechProgress=(id,mode,text)=>{
    const d=active
    if(!d || d.id!==id)return
    if(d.key!==draftKey())return window.cancelDictation()
    if(mode==='text')return insert(d,text.trim())
    d.ready=true
    setDisabled(false)
    const started=Date.now()
    const tick=()=>{
      const seconds=Math.floor((Date.now()-started)/1000)
      status.textContent=(mode==='live'?'Live-Diktat':d.desktop?'Aufnahme · OpenAI':'Aufnahme')+' · '+Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0')
    }
    tick()
    d.timer=setInterval(tick,1000)
  }
  window.cancelDictation=$('discardSpeech').onclick=()=>{
    const d=active
    if(!d)return
    if(d.key===draftKey() && field.value===d.preview){
      field.value=d.before
      if(typeof setDraft==='function')setDraft(d.key,d.before)
      if(typeof updateTurnActions==='function')updateTurnActions()
      if(typeof renderTree==='function')renderTree()
    }
    reset()
    if(d.desktop)return d.desktop.stop(true)
    transport({stopSpeech:d.id,cancel:true}).catch(()=>{})
  }
  stop.onclick=send.onclick=steer.onclick=queue.onclick=event=>{
    const d=active
    if(!d?.ready || d.stopping)return
    d.stopping=true
    const button=event.currentTarget
    d.action=button===steer?'steer':button===queue?'queue':button===send?'send':null
    clearInterval(d.timer)
    setDisabled(true)
    status.textContent=statusLabel(d.action,false)
    if(d.desktop)return d.desktop.stop()
    transport({stopSpeech:d.id}).catch(e=>{
      $('speechError').textContent=e.message
      if(typeof recordError==='function')recordError({operation:'Spracheingabe',error:e})
    })
  }
  mic.onclick=async()=>{
    if(active)return
    const d=active={key:draftKey(),before:field.value,preview:field.value,start:field.selectionStart,end:field.selectionEnd}
    field.readOnly=true
    setDisabled(true)
    syncActions()
    $('composer').classList.add('recording')
    $('speechError').textContent=''
    status.textContent=window.desktop?'Mikrofon startet …':'Scrib startet …'
    let action=null
    try{
      if(window.desktop){
        d.id=Symbol()
        d.desktop=desktopDictation(()=>window.speechProgress(d.id,'file',''),audio=>{
          if(active!==d || d.key!==draftKey())throw Error('Diktat abgebrochen.')
          clearInterval(d.timer)
          setDisabled(true)
          status.textContent=statusLabel(d.action,true)
          return request('/transcribe',{audio})
        })
      }
      const result=d.desktop?d.desktop.result:transport({dictate:true})
      if(!d.desktop)d.id=seq
      const words=(await result)?.trim()
      if(active!==d)return
      if(!words && d.key===draftKey() && field.value===d.preview){
        field.value=d.before
        if(typeof setDraft==='function')setDraft(d.key,d.before)
        if(typeof updateTurnActions==='function')updateTurnActions()
        if(typeof renderTree==='function')renderTree()
      }
      if(insert(d,words))action=d.action
    }catch(error){
      if(active===d)$('speechError').textContent=error.message
      if(typeof recordError==='function')recordError({operation:'Spracheingabe',error})
    }finally{
      if(active===d)reset()
    }
    if(action){
      const running=!$('turnActions').hidden
      if(action==='steer' && running)$('steer').click()
      else if(action==='queue' && running)$('queue').click()
      else if(!$('send').disabled || running)$('composer').requestSubmit()
      else $('speechError').textContent='Senden gerade nicht möglich. Der Text bleibt im Entwurf.'
    }
  }
}
