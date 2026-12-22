'use strict'
const $ = id => document.getElementById(id)
const pending = new Map(), actions = new Map(), drafts = new Map(), restored = new Map()
const choices=new Map(),modeChoices=new Map()
$('permissionMode').onchange=()=>{
  modeChoices.set(draftKey(),$('permissionMode').value)
  render()
}
let models=[], catalog={}
const steps={
  sending:'Nachricht wird gesendet',auth:'Anmeldung wird geprüft',restore:'Sicherung wird geladen',
  start:'VM startet',setup:'Arbeitsumgebung wird eingerichtet',connect:'Agent verbindet sich',
  session:'Sitzung wird geöffnet',working:'Agent arbeitet',thinking:'Agent denkt nach',
  tool:'Agent führt ein Werkzeug aus',answer:'Agent antwortet'
}
function tick(){
  const start=selectedChat()?.progress?.started||actions.get(draftKey())?.started
  if(!start)return
  const seconds=Math.max(0,Math.floor(Date.now()/1000-start))
  $('elapsed').textContent=Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0')
}
setInterval(tick,1000)
async function loadModels(){
  const origin=config
  try{
    const options=await request('/model-options').catch(async()=>
      Object.fromEntries((await request('/models')).map(id=>[id,[]])))
    const list=Object.keys(options)
    if(config===origin){catalog=options;models=list;render()}
  }catch{ /* The next session also returns the worker's model list. */ }
}
$('model').onchange=()=>{
  choices.set(draftKey(),{model:$('model').value,effort:''})
  renderModels({...project(),...selectedChat()},false)
}
$('effort').onchange=()=>choices.set(draftKey(),{model:$('model').value,effort:$('effort').value})
const effortNames={none:'Keine',minimal:'Minimal',low:'Niedrig',medium:'Mittel',high:'Hoch',xhigh:'Sehr hoch',extra:'Extra',max:'Maximal'}
function renderModels(p,busy){
  const available=p.models?.length?p.models:p.agent==='antigravity'?[]:models
  const menu=$('model')
  const signature=JSON.stringify(available)
  if(menu.dataset.list!==signature){
    menu.dataset.list=signature
    menu.replaceChildren(new Option('Standard',''),...available.map(m=>new Option(m,m)))
  }
  const value=choices.get(draftKey())?.model??p.model
  menu.value=available.includes(value)?value:''
  menu.disabled=busy||!available.length
  const level=$('effort')
  const levels=p.efforts?.[menu.value]??(p.agent==='antigravity'?[]:catalog[menu.value]??[])
  const active=menu.value===p.model?p.sessionEffort:null
  const label=active?'Denken: Sitzung ('+(effortNames[active]||active)+')':'Denken: Sitzung'
  const key=JSON.stringify([menu.value,levels,label])
  if(level.dataset.list!==key){
    level.dataset.list=key
    level.replaceChildren(new Option(menu.value?label:'Modell wählen',''),
      ...levels.map(v=>new Option('Denken: '+(effortNames[v]||v),v)))
  }
  const effort=choices.get(draftKey())?.effort??p.effort
  level.value=levels.includes(effort)?effort:''
  level.disabled=busy||!levels.length
}
let account={state:'disconnected'}
let seq = 0, config, projects = [], current, files = false, usage=false, lastView = '', error = '', notifier = null
let listRequest, accountRequest, viewRequests=new Map(), loadedView='', viewFailed=false
const slowLimit=1000, runningRequests=new Set()
let timings=[]
try{timings=JSON.parse(localStorage.getItem('slowRequests')||'[]').slice(0,100)}catch{}
const duration=ms=>ms<1000?Math.round(ms)+' ms':(ms/1000).toFixed(1)+' s'
function recordTiming(entry){
  if(entry.ms<slowLimit)return
  timings.unshift(entry)
  timings=timings.slice(0,100)
  try{localStorage.setItem('slowRequests',JSON.stringify(timings))}catch{}
  console.info('Langsame Anfrage',entry.operation,duration(entry.ms),entry.result)
  showDiagnostics()
}
function showDiagnostics(){
  if(!$('connection').open||$('diagnostics').hidden)return
  const rows=[...Array.from(runningRequests,r=>({...r,ms:performance.now()-r.started,result:'Läuft'})),...timings]
  $('timings').replaceChildren(...rows.map(r=>{
    const row=el('div','','timing')
    row.append(el('strong',r.operation),el('b',duration(r.ms)),el('time',new Date(r.time).toLocaleString('de-DE')+' · '+r.result))
    return row
  }))
  $('noTimings').hidden=rows.length>0
}
$('clearTimings').onclick=()=>{timings=[];try{localStorage.removeItem('slowRequests')}catch{};showDiagnostics()}
setInterval(()=>{updateLoading();showDiagnostics()},250)
window.receive = (id, result, failure) => {
  const callback = pending.get(id)
  pending.delete(id)
  if (callback) failure ? callback.reject(new Error(failure)) : callback.resolve(result)
}
function transport(input) {
  if (window.desktop) return window.desktop.request(input)
  return new Promise((resolve,reject) => {
    pending.set(++seq,{resolve,reject})
    window.Android.request(seq,JSON.stringify(input))
  })
}
async function request(path='',body=null,download='',credentials=config) {
  const route=path.split('?')[0].split('/').filter(Boolean)
  const operation=(body?'POST ':'GET ')+({history:'Chatverlauf',usage:'Verbrauch',limits:'Kontingente',files:'Dateien',account:'Kontostatus',models:'Modelle','model-options':'Modelloptionen',chats:'Chats',answer:'Rückfrage beantworten',chat:'Chat-Auftrag',start:'VM starten',stop:'VM stoppen',download:'Download',push:'Benachrichtigungen'}[route.at(-1)]||'Projekte')
  const entry={operation,time:Date.now(),started:performance.now()}
  if(!download)runningRequests.add(entry)
  let result='OK'
  try{return await transport({...credentials,path:'/projects'+path,body,download})}
  catch(e){result='Fehler';throw e}
  finally{
    runningRequests.delete(entry)
    if(!download)recordTiming({operation,time:entry.time,ms:performance.now()-entry.started,result})
    showDiagnostics()
  }
}
if(window.Android){
  $('updates').hidden=false
  $('versionsTab').textContent='Versionen & Updates'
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
    }catch(e){$('updateStatus').textContent=e.message}
    finally{$('checkUpdate').disabled=false}
  }
  $('installUpdate').onclick=async()=>{
    $('checkUpdate').disabled=$('installUpdate').disabled=true
    $('updateStatus').textContent='Update wird vorbereitet …'
    try{
      await transport({installUpdate:available})
      $('updateStatus').textContent='Bestätige die Installation in Android.'
    }catch(e){$('updateStatus').textContent=e.message}
    finally{$('checkUpdate').disabled=$('installUpdate').disabled=false}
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
$('menu').onclick=()=>select()
$('byProject').onclick=()=>{byStatus=false;renderTree()}
$('byStatus').onclick=()=>{byStatus=true;renderTree()}
const selectedChats=new Map()
const chatId=()=>selectedChats.get(current)||'main'
const draftKey=()=>current+'/'+chatId()
const expanded=new Set()
const selectedChat=()=>project()?.chats?.find(c=>c.id===chatId())
let chatProject, editingChat
let newChatProject
function newChat(id){
  newChatProject=id
  $('chatMethod').replaceChildren(...Array.from($('method').options,o=>new Option(o.text,o.value)))
  $('chatMethod').value=projects.find(p=>p.id===id).auth
  $('newChatDialog').showModal()
}
$('cancelNewChat').onclick=()=>$('newChatDialog').close()
$('newChatForm').onsubmit=async e=>{
  e.preventDefault()
  const id=newChatProject,button=$('createChat')
  button.disabled=true
  try{
    const chat=await request('/'+id+'/chats',{auth:$('chatMethod').value})
    $('newChatDialog').close()
    const target=projects.find(item=>item.id===id)
    if(!target.chats.some(c=>c.id===chat.id))target.chats.push(chat)
    select(id,chat.id)
  }catch(e){alert(e.message)}
  finally{button.disabled=false}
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
function select(id,cid) {
  window.cancelDictation?.()
  if(current) drafts.set(draftKey(),$('prompt').value)
  current=id
  if(id)expanded.add(id)
  if(cid)selectedChats.set(id,cid)
  $('prompt').value=drafts.get(draftKey())||''
  error=''
  files=false
  usage=false
  resetView()
  $('login').hidden=true
  if(typeof notifier!=='undefined'&&notifier)notifier.activeChanged(id,id?chatId():null,Boolean(id))
  render()
  refresh()
}
function renderQuestion(p){
  const form=$('questionForm'), q=selectedChat()?.progress?.question
  form.hidden=!q||q.chatId!==chatId()||files||usage
  if(!q){
    form.replaceChildren()
    delete form.dataset.id
    return
  }
  if(form.hidden||form.dataset.id===q.id)return
  form.dataset.id=q.id
  const agent=selectedChat()?.agent==='antigravity'?'Antigravity':'Codex'
  form.replaceChildren(el('strong',q.permission?agent+' bittet um Freigabe':'Rückfrage von '+agent))
  const entries=Object.entries(q.fields)
  const controls=new Map()
  for(const [key,field] of entries){
    if(field._meta.codex.role==='user_note')continue
    const group=el('fieldset','')
    group.append(el('legend',field.title||key))
    const note=entries.find(([,f])=>f._meta.codex.questionId===key)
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

let byStatus=false
$('chatSearch').oninput=renderTree
$('showArchived').onchange=renderTree
$('archiveChat').onclick=async()=>{
  const chat=selectedChat(), id=current, origin=config
  if(!chat)return
  const archived=!chat.archived
  $('archiveChat').disabled=true
  try{
    await request('/'+id+'/archive',{chatId:chat.id,archived})
    if(config!==origin)return
    const target=projects.find(p=>p.id===id)?.chats?.find(c=>c.id===chat.id)
    if(target)target.archived=archived
    if(archived&&current===id&&chatId()===chat.id)select()
    else render()
  }catch(e){error=e.message;render()}
  finally{$('archiveChat').disabled=false;refreshList()}
}
$('markRead').onclick=()=>setReplyStatus('read')
$('saveLater').onclick=()=>setReplyStatus('later')
async function setReplyStatus(action){
  const chat=selectedChat()
  if(!chat?.completedAt)return
  const body={chatId:chat.id,completedAt:chat.completedAt}
  if(action==='later')body.savedForLater=!chat.savedForLater
  $('markRead').disabled=$('saveLater').disabled=true
  try{
    await request('/'+current+'/'+action,body)
    error=''
  }catch(e){error=e.message;render()}
  finally{
    await refreshList()
    $('markRead').disabled=$('saveLater').disabled=false
  }
}
function isUnread(c){
  return !!c?.completedAt&&c.readThrough!==c.completedAt
}
function chatRow(p,c){
  if(c.archived)return {p,c,rank:4,label:'Archiviert'}
  const progress=c.progress, active=progress||actions.has(p.id+'/'+c.id)
  const unread=!active&&!c.savedForLater&&isUnread(c)
  const rank=progress?.question||unread?0:active?1:c.savedForLater?2:3
  const label=progress?.question?'Rückfrage offen':unread?'Ungelesen':active?steps[progress?.step]||steps.sending:c.savedForLater?'Für später':''
  return {p,c,rank,label}
}
function compareChats(a,b){
  return a.rank-b.rank || (b.c.lastReplyAt??0)-(a.c.lastReplyAt??0)
}
function latestReply(project){
  return (project.chats||[]).reduce((latest,c)=>Math.max(latest,c.lastReplyAt||0),0)
}
function chatButton({p,c,rank,label}){
  const selected=p.id===current&&c.id===chatId()
  const button=el('button','',selected?'active':'')
  if(selected)button.setAttribute('aria-current','true')
  button.append(el('span',byStatus?p.name+' · '+c.name:c.name))
  const meta=el('span',c.agent==='antigravity'?'Antigravity':'Codex','meta')
  if(Number.isFinite(c.lastReplyAt)){
    meta.append(' · ')
    stamp(meta,c.lastReplyAt)
  }
  button.append(meta)
  if(label)button.append(el('time',label,rank===0?'waiting':''))
  button.onclick=()=>select(p.id,c.id)
  return button
}
function visibleProjects(projects,query,showArchived){
  return projects.map(p=>{
    const chats=(p.chats||[{id:'main',name:'Hauptchat'}]).filter(c=>
      (showArchived||!c.archived)&&(p.name+' '+c.name).toLowerCase().includes(query))
    return {...p,chats}
  }).filter(p=>!query||p.chats.length)
}
function renderTree(){
  const list=$('list'), summary=$('summary')
  const query=$('chatSearch').value.trim().toLowerCase(), showArchived=$('showArchived').checked
  const ordered=visibleProjects(projects,query,showArchived)
  if(!byStatus)ordered.sort((a,b)=>latestReply(b)-latestReply(a))
  const groups=ordered.map(p=>p.chats
    .map(c=>chatRow(p,c)).sort(compareChats))
  const signature=JSON.stringify([byStatus,query,showArchived,current,chatId(),[...expanded],[...actions.keys()],
    ordered.map((p,i)=>[p.id,p.name,p.status,p.exclusive,groups[i].map(({c,label})=>[c.id,c.name,c.agent,c.lastReplyAt,label])])])
  if(list.dataset.signature===signature)return
  list.dataset.signature=signature
  $('byProject').setAttribute('aria-pressed',String(!byStatus))
  $('byStatus').setAttribute('aria-pressed',String(byStatus))
  summary.hidden=!byStatus
  summary.replaceChildren()
  if(query&&!ordered.length){
    list.replaceChildren(el('p','Keine Chats gefunden.'))
    return
  }
  if(byStatus){
    const rows=groups.flat().sort(compareChats)
    const titles=['Aufmerksamkeit','Aktiv','Für später','Weitere']
    if(showArchived)titles.push('Archiviert')
    const sections=titles.map((title,rank)=>{
      const matches=rows.filter(row=>row.rank===rank)
      const counts=new Map()
      for(const {p} of matches)counts.set(p,(counts.get(p)||0)+1)
      const heading=matches.length+' · '+title
      const jump=el('button',heading)
      const section=el('div','','children')
      const detail=Array.from(counts,([p,n])=>n+' × '+p.name).join(' · ')
      if(detail)jump.append(el('span',detail))
      jump.title=detail
      jump.onclick=()=>section.scrollIntoView({block:'start'})
      summary.append(jump)
      section.append(el('h3',heading),...matches.map(chatButton))
      return section
    })
    list.replaceChildren(...sections)
    return
  }
  const nodes=ordered.map((item,i)=>{
    const group=el('div','')
    const open=!!query||expanded.has(item.id)
    const b=el('button','','project')
    const rows=groups[i]
    const attention=rows.filter(r=>r.rank===0).length
    const running=rows.filter(r=>r.rank===1).length
    b.setAttribute('aria-expanded',String(open))
    b.append(el('b','❯'),el('i','',item.status),el('span',item.name))
    if(attention)b.append(el('time',attention+' offen','waiting'))
    if(running)b.append(el('time',running+' aktiv'))
    b.disabled=!!query
    b.onclick=()=>{
      if(open)expanded.delete(item.id)
      else expanded.add(item.id)
      renderTree()
    }
    const header=el('div','','project-row')
    const plus=el('button','＋','add')
    plus.title='Neuer Chat in „'+item.name+'“'
    plus.setAttribute('aria-label',plus.title)
    plus.disabled=!!(item.exclusive||actions.has(item.id))
    plus.onclick=()=>newChat(item.id)
    header.append(b,plus)
    group.append(header)
    if(!open)return group
    const children=el('div','','children')
    children.append(...rows.map(chatButton))
    const add=el('button','＋ Neuer Chat','add')
    add.disabled=plus.disabled
    add.onclick=plus.onclick
    children.append(add)
    group.append(children)
    return group
  })
  list.replaceChildren(...nodes)
}

function updateTurnActions(){
  const hasText=!!$('prompt').value.trim()
  $('interrupt').hidden=hasText
  $('queue').hidden=$('steer').hidden=!hasText
}
$('prompt').oninput=updateTurnActions

function renderChatActions(chat,hidden){
  const bar=$('replyStatus'), buttons=$('chatActions')
  const below=!hidden&&(isUnread(chat)||chat.savedForLater)
  bar.hidden=!below
  buttons.hidden=hidden
  if(hidden)return
  if(below&&buttons.parentNode!==bar)bar.append(buttons)
  if(!below&&buttons.parentNode===bar)$('editChat').after(buttons)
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
  document.body.classList.toggle('overview',!p)
  const anchor=p?$('feed'):$('list')
  for(const id of ['warning','login']){
    if($(id).parentNode!==anchor.parentNode)anchor.before($(id))
  }
  renderTree()
  renderChatActions(chat,files||usage||!chat||!!progress||actions.has(draftKey()))
  $('editChat').hidden=!chat||files||usage
  $('title').textContent=p&&!files&&!usage&&chat?chat.name+' · '+p.name:p?.name||'Projekte'
  $('tabs').hidden=$('toggle').hidden=!p
  $('feed').dataset.agent=chat?.agent||p?.agent||'codex'
  renderQuestion(p)
  $('composer').hidden=!p||files||usage||!$('questionForm').hidden
  $('status').textContent=p?({off:'Aus',running:'Aktiv',starting:'Startet',deleting:'Löscht'})[p.status]:''
  $('warning').textContent=error||(p?.idle_error?'Automatischer Stopp fehlgeschlagen. Die VM kann weiter Kosten verursachen. Erneuter Versuch folgt.':'')
  $('warning').hidden=!$('warning').textContent
  $('account').textContent=account.state==='connected'?'ChatGPT abmelden':account.state==='pending'?'Anmeldung läuft …':account.state==='checking'?'Kontostatus wird geprüft …':'ChatGPT anmelden'
  $('account').disabled=account.state==='pending'||account.state==='checking'||!!accountRequest?.manual
  $('accountStatus').textContent=({connected:'Angemeldet',pending:'Anmeldung läuft …',checking:'Kontostatus wird geprüft …',error:'Anmeldung fehlgeschlagen',disconnected:'Nicht angemeldet'})[account.state]||''
  $('login').hidden=!account.code
  $('code').textContent=account.code||''
  if(account.state==='error'&&!error){
    $('warning').textContent='ChatGPT-Anmeldung prüfen und erneut verbinden.'
    $('warning').hidden=false
  }
  if(!p){
    $('feed').replaceChildren(empty('Dein erstes Projekt','Lege ein Projekt an, um mit dem Agenten zu arbeiten.',true))
    return
  }
  const auth=chat?.auth||p.auth
  $('auth').textContent=Array.from($('method').options).find(o=>o.value===auth)?.text||auth
  $('usageTab').classList.toggle('selected',usage)
  $('chatTab').classList.toggle('selected',!files&&!usage)
  $('filesTab').classList.toggle('selected',files)
  const task=actions.get(draftKey())||actions.get(current)
  const busy=!!(progress||task||(p.exclusive??p.busy))
  $('toggle').textContent=p.status==='off'?'VM starten':p.status==='running'?'Sichern & stoppen':'Stoppen'
  $('turnActions').hidden=!progress?.controllable||progress.interrupt==='stop'
  $('waiting').textContent=(progress?.queued||[]).map((text,i)=>(i+1)+'. '+text).join('\n')
  $('send').hidden=!$('turnActions').hidden
  updateTurnActions()
  window.updateSpeechActions?.()
  $('send').disabled=busy||p.status==='deleting'||(auth==='chatgpt'&&account.state==='checking')
  $('toggle').disabled=p.busy||actions.has(current)||p.chats?.some(c=>actions.has(current+'/'+c.id))
  renderModels({...p,...(chatId()==='main'?{}:chat)},busy)
  $('progress').hidden=!(progress||task?.prompt)
  $('step').textContent=progress?.question?'Rückfrage offen':steps[progress?.step]||steps.sending
  tick()
  $('hint').textContent=busy?(task?.label||(progress?'':'Auftrag läuft …')):
    p.status==='off'?'Senden startet eine kostenpflichtige VM.':
    'Automatischer Stopp nach '+(p.idle_minutes||30)+' Min. ohne Aktivität.'
  const mode=$('permissionMode')
  mode.hidden=auth!=='google'&&auth!=='gemini-api-key'
  mode.disabled=busy
  if(!mode.hidden){
    mode.value=modeChoices.get(draftKey())||chat?.permissionMode||'auto'
    const applied=chat?.activeMode
    mode.options[0].text=mode.value==='auto'&&chat?.permissionMode==='auto'&&applied&&applied!=='auto'
      ?'Auto → '+(applied==='accept-edits'?'Änderungen erlauben':'Nachfragen'):'Auto'
  }
  if(!busy && auth==='chatgpt' && account.state!=='connected'){
    $('hint').textContent='Vor dem ersten Auftrag ChatGPT anmelden. Die Nachricht bleibt als Entwurf erhalten.'
  }
}
function empty(title,description,create=false){
  const n=el('div','','empty')
  n.append(el('b','›_','logo'),el('h1',title),el('p',description))
  if(create) {
    const b=el('button','Projekt anlegen','primary')
    b.onclick=()=>$('newProject').click()
    n.append(b)
  }
  return n
}
function messageTime(seconds,now=new Date()){
  const date=new Date(seconds*1000)
  const minutes=Math.floor((now-date)/60000)
  if(minutes<1)return 'jetzt'
  if(minutes<60)return minutes===1?'vor 1 Minute':'vor '+minutes+' Minuten'
  const day=d=>Date.UTC(d.getFullYear(),d.getMonth(),d.getDate())
  const days=(day(now)-day(date))/86400000
  const clock=date.toLocaleTimeString('de-DE',{hour:'2-digit',minute:'2-digit'})
  if(!days)return clock
  return date.toLocaleDateString('de-DE',days<7?{weekday:'long'}:{dateStyle:'short'})+', '+clock
}

function stamp(node,time){
  if(!Number.isFinite(time))return
  const label=el('time',messageTime(time))
  label.dataset.seconds=time
  label.dateTime=new Date(time*1000).toISOString()
  label.title=new Date(time*1000).toLocaleString('de-DE')
  node.append(label)
}
setInterval(()=>{
  for(const label of document.querySelectorAll('time[data-seconds]')){
    const value=messageTime(Number(label.dataset.seconds))
    if(label.textContent!==value)label.textContent=value
  }
},10000)

function toolText(value){
  if(typeof value==='string')return value
  if(value==null)return ''
  return JSON.stringify(value,null,2)
}

function historyNodes(data,feed){
  const nodes=[], tools=[], calls=new Map()
  const opened=new Set([...feed.querySelectorAll('details[open]')].map(n=>n.dataset.key))
  function fold(key,title,cls){
    const box=el('details','',cls)
    box.dataset.key=key
    box.open=opened.has(key)
    box.append(el('summary',title))
    return box
  }
  function message(text,cls,time){
    const node=el('article',text,cls)
    renderMessage(node)
    stamp(node,time)
    nodes.push(node)
  }
  function mergeTool(call,event){
    Object.assign(call.info,event)
    const output=event._meta?.terminal_output_delta??event._meta?.terminal_output
    if(typeof output?.data==='string')call.terminal+=output.data
  }
  function isReview(call){
    return /^guardian[ _-]+review\b/i.test(call.info.title||call.info.kind||'')
  }
  function toolOutput({info,terminal}){
    return info.content?.map(item=>item.type==='terminal'?terminal:item.content?.text??toolText(item))
      .filter(Boolean).join('\n')||terminal||toolText(info.rawOutput)
  }
  let start,first,answer,chunk,previousTool
  function flush(){
    if(!chunk)return
    message(chunk.text,'agent',chunk.time)
    answer=nodes.length-1
    chunk=null
  }
  for(const {event:e,time,seq} of data){
    if(e.sessionUpdate==='agent_message_chunk'&&e.content?.type==='text'){
      chunk??={text:'',time}
      chunk.text+=e.content.text
      continue
    }
    if(e.sessionUpdate==='tool_call_update'&&calls.has(e.toolCallId)){
      mergeTool(calls.get(e.toolCallId),e)
      continue
    }
    if(e.role==='user'){
      flush()
      message(e.text,'you',time)
      start=time
      first=nodes.length
      answer=undefined
      calls.clear()
    }else if(e.questionAnswers){
      flush()
      for(const row of e.questionAnswers){
        message(row.title,'agent',time)
        message(row.value,'you',time)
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
      nodes.push(node)
    }else if(e.permissionGranted||e.permission){
      flush()
      const scope=e.permissionGranted||(e.permission==='selected'?'allow_once':'cancelled')
      const label={allow_once:'Einmalige Freigabe erteilt',task:'Für diesen Auftrag freigegeben',
        allow_always:'Dauerfreigabe an Antigravity gesendet',cancelled:'Berechtigungsanfrage abgelehnt'}
      nodes.push(el('div',label[scope]||'Freigabe gesendet','tool'))
    }else if(e.stopReason){
      previousTool=null
      flush()
      if(e.stopReason!=='end_turn')nodes.push(el('div',e.stopReason,'tool'))
      else if(start!=null&&answer===nodes.length-1){
        const seconds=Math.max(0,Math.round(time-start))
        const title='Für '+Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0')+' Minuten gearbeitet'
        const steps=nodes.splice(first,answer-first)
        const header=steps.length?fold('turn'+seq,title,'steps'):el('div',title,'steps')
        header.append(...steps)
        nodes.splice(first,0,header)
      }
      start=undefined
    }
  }
  flush()
  for(const call of tools){
    const {info,node,seq,reviews}=call
    const actions=reviews.length?el('div','','tool-actions'):node
    if(isReview(call))reviews.unshift(call)
    else {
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

function show(data,p) {
  const started=performance.now()
  const key=draftKey(), task=actions.get(key)
  if(!files&&!usage&&Array.isArray(data)){
    if(task?.requestId&&data.some(row=>row.event.requestId===task.requestId))task.accepted=true
    const entry=restored.get(key)
    if(entry&&data.some(row=>row.event.requestId===entry.requestId)){
      restored.delete(key)
      if(drafts.get(key)===entry.text)drafts.delete(key)
      if($('prompt').value===entry.text){$('prompt').value='';updateTurnActions()}
    }
  }
  const limitsSnap=usage&&limitsOrigin===config?[limitsData,limitsLoading,limitsError]:null
  const signature=JSON.stringify([key,files,usage,data,task?.requestId,limitsSnap])
  if(signature===lastView)return
  const feed=$('feed')
  const scroll=!lastView||feed.scrollHeight-feed.scrollTop-feed.clientHeight<80
  lastView=signature
  if(usage)lastUsageData=data
  const nodes=[]
  if(usage) {
    nodes.push(...limitsNodes(()=>loadLimits(true),true))
    const fmt=n=>n==null?'–':n.toLocaleString('de-DE')
    const row=(label,n)=>{
      const line=el('div','','file metric')
      line.append(el('span',label),el('b',n))
      nodes.push(line)
    }
    nodes.push(el('small','PROJEKT GESAMT'))
    row('Gemessene Token',fmt(data.totals.totalTokens))
    row('Prompts mit Messwert',data.measured+' / '+data.prompts.length)
    row('Eingabe ohne Cache',fmt(data.totals.inputTokens))
    row('Cache gelesen',fmt(data.totals.cachedReadTokens))
    row('Cache geschrieben',fmt(data.totals.cachedWriteTokens))
    row('Ausgabe',fmt(data.totals.outputTokens))
    row('Reasoning',fmt(data.totals.thoughtTokens))
    nodes.push(el('time','Reasoning kann in der Ausgabe enthalten sein. Fehlende Werte sind mit – markiert. Token entsprechen keinem festen Anteil am Abo.'))
    row('VM-Laufzeit',fmt(Math.round(data.vmSeconds/60))+' min')
    row('Angefangene VM-Stunden',fmt(data.vmHours))
    nodes.push(el('small','EINZELNE AUFTRÄGE'))
    for(const entry of [...data.prompts].reverse()){
      row(new Date(entry.time*1000).toLocaleString('de-DE')+' · '+(entry.model||'Standardmodell'),entry.usage?fmt(entry.usage.totalTokens)+' Token':'Keine Messung')
    }
  } else if(files) {
    for(const [path,item] of Object.entries(data)){
      const b=el('button','','file')
      b.append(el('span',path),el('time',item.size.toLocaleString('de-DE')+' B'),el('b','↓'))
      b.onclick=async()=>{
        b.disabled=true
        try{await request('/'+p.id+'/download?path='+encodeURIComponent(path),null,path.split('/').pop())}
        catch(e){error=e.message;render()}finally{b.disabled=false}
      }
      nodes.push(b)
    }
    if(!nodes.length)nodes.push(empty('Keine gesicherten Dateien','Beim Stoppen wird der Arbeitsordner gesichert.'))
    else nodes.unshift(el('small','LETZTE SICHERUNG'))
  } else {
    nodes.push(...historyNodes(data,feed))
    if(task?.prompt&&!data.some(row=>row.event.requestId===task.requestId)){
      const pending=el('article',task.prompt,'you pending')
      renderMessage(pending)
      stamp(pending,task.started)
      nodes.push(pending)
    }
    if(!nodes.length)nodes.push(empty('Woran arbeiten wir?','Sende die erste Aufgabe für „'+p.name+'“.'))
  }
  feed.replaceChildren(...nodes)
  if(scroll)feed.scrollTop=(files||usage)?0:feed.scrollHeight
  recordTiming({operation:'Ansicht darstellen',time:Date.now(),ms:performance.now()-started,result:'OK'})
}
const tabName=()=>usage?'usage':files?'files':'history'
const viewKey=()=>current?current+'/'+tabName()+(tabName()==='history'&&chatId()!=='main'?'?chatId='+encodeURIComponent(chatId()):''):''
function resetView(){
  lastView=''
  loadedView=''
  lastUsageData=null
  viewFailed=false
  $('feed').replaceChildren()
  updateLoading()
}
function updateLoading(){
  const key=viewKey(), task=viewRequests.get(key)
  const loading=!!key&&loadedView!==key&&!viewFailed
  $('loading').hidden=!loading
  $('feed').setAttribute('aria-busy',String(loading))
  if(loading){
    $('loadingText').textContent=({history:'Chatverlauf',usage:'Verbrauch',files:'Dateien'})[tabName()]+' wird geladen …'
    $('loadingElapsed').textContent=task?duration(performance.now()-task.started):''
  }
}
async function refreshList(){
  if(!config||listRequest)return
  const origin=config, task={}
  listRequest=task
  try{
    const list=await request()
    if(config===origin&&listRequest===task){
      projects=list
      if(typeof notifier!=='undefined'&&notifier)notifier.sync(projects,{current,chatId:current?chatId():null,viewingChat:Boolean(current&&!files&&!usage),actions})
      render()
    }
  }catch(e){if(config===origin){error=e.message;render()}}
  finally{if(listRequest===task)listRequest=null}
}
async function refreshAccount(){
  if(!config||accountRequest)return
  const origin=config, task={}
  accountRequest=task
  try{
    const info=await request('/account')
    if(config!==origin||accountRequest!==task)return
    if(account.state==='checking'||(info.state==='connected'&&account.state!=='connected'))loadModels()
    account=info
    $('serverVersion').textContent=account.serverVersion||'unbekannt'
    render()
  }catch(e){if(config===origin&&accountRequest===task){if(account.state==='checking')account={state:'error'};error=e.message;render()}}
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
    const data=await request('/'+key)
    if(config===origin&&viewRequests===requests&&viewKey()===key){
      show(data,project()||p)
      loadedView=key
      viewFailed=false
    }
  }catch(e){if(config===origin&&viewRequests===requests&&viewKey()===key){viewFailed=true;error=e.message;render()}}
  finally{requests.delete(key);updateLoading()}
}
function refresh(){
  refreshView()
  refreshList()
  refreshAccount()
}
let limitsData=null, limitsError='', limitsLoading=false, limitsOrigin=null, limitsLoadedAt=0, limitsRequest=null, lastUsageData=null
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
    if(showGroupTitles&&group.name)box.append(el('div',group.name,'quota-group-title'))
    if(group.description)box.append(el('p',group.description,'quota-note'))
    for(const win of group.windows||[]){
      const item=el('div','','quota-window')
      const row=el('div','','quota-row')
      row.append(el('span',win.label||'Kontingent'))
      const pct=Number.isFinite(win.usedPercent)?Math.max(0,Math.min(100,Math.round(win.usedPercent))):null
      const level=pct==null?'':pct>=90?'high':pct>=70?'warn':''
      const value=win.disabled?'Deaktiviert':pct!=null?pct+' % verbraucht':win.remainingAmount!=null?win.remainingAmount.toLocaleString('de-DE')+' übrig':'–'
      row.append(el('b',value,level))
      item.append(row)
      if(pct!=null&&!win.disabled){
        const bar=el('div','','quota-bar')
        const fill=el('div','','quota-fill'+(level?' '+level:''))
        fill.style.width=pct+'%'
        bar.append(fill)
        item.append(bar)
      }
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
  section.append(
    providerCard('ChatGPT (Codex)',currentData.chatgpt,now),
    providerCard('Antigravity (Google)',currentData.antigravity,now)
  )
  if(Number.isFinite(currentData.fetchedAt)){
    section.append(el('time','Stand: '+new Date(currentData.fetchedAt*1000).toLocaleTimeString('de-DE')))
  }
  return [section]
}
function renderLimitsDialog(){
  const dialog=$('limitsDialog')
  if(!dialog)return
  if($('refreshLimits')){
    $('refreshLimits').disabled=limitsLoading
    $('refreshLimits').textContent=limitsLoading?'Wird geladen …':'Aktualisieren'
  }
  if(dialog.open)$('limitsContent').replaceChildren(...limitsNodes(()=>loadLimits(true),false))
}
function resetLimitsCache(){
  limitsLoadedAt=0
  limitsData=null
  limitsError=''
}
async function loadLimits(force=false){
  if(!config)return
  if(limitsOrigin!==config){
    limitsOrigin=config
    resetLimitsCache()
    limitsRequest=null
  }
  if(limitsRequest&&!force)return
  if(!force&&limitsData&&Date.now()-limitsLoadedAt<60000){
    renderLimitsDialog()
    return
  }
  const origin=config, task={}
  limitsRequest=task
  limitsLoading=true
  limitsError=''
  renderLimitsDialog()
  if(usage&&current&&lastUsageData)show(lastUsageData,project())
  try{
    const data=await request('/limits'+(force?'?refresh=1':''))
    if(config!==origin||limitsRequest!==task)return
    limitsData=data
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
      if(usage&&current&&lastUsageData)show(lastUsageData,project())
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
  error=''
  $('accountProblem').hidden=true
  try{
    const info=await request('/account',{action:logout?'logout':'login'})
    resetLimitsCache()
    if(config===origin){
      account=info
      if(!logout&&info.state==='pending')$('connection').close()
    }
  }catch(e){if(config===origin){error=e.message;$('accountProblem').textContent=e.message;$('accountProblem').hidden=false}}
  finally{if(accountRequest===task)accountRequest=null;render()}
}
$('account').onclick=manageLogin
$('verify').onclick=()=>transport({login:true})
function selectTab(tab){
  if(tab===tabName())return
  usage=tab==='usage';files=tab==='files'
  if(typeof notifier!=='undefined'&&notifier)notifier.activeChanged(current,current?chatId():null,Boolean(current&&!files&&!usage))
  resetView();render();refreshView()
  if(usage)loadLimits(false)
}
$('usageTab').onclick=()=>selectTab('usage')
$('chatTab').onclick=()=>selectTab('history')
$('filesTab').onclick=()=>selectTab('files')
const wideSettings=matchMedia('(min-width: 760px)')
let settingsSection
$('connection').oncancel=e=>{
  if(!config)e.preventDefault()
  else if(!wideSettings.matches&&settingsSection){
    e.preventDefault()
    selectSettings(null)
  }
}
function selectSettings(section){
  if(wideSettings.matches&&!section)section='connect'
  settingsSection=section
  $('settingsTabs').hidden=!wideSettings.matches&&!!section
  $('settingsBack').hidden=wideSettings.matches||!section
  $('settingsDetail').hidden=!section
  for(const [tab,panel] of [['connectionTab','connect'],['accountTab','accountSettings'],['notificationsTab','notificationsSettings'],['diagnosticsTab','diagnostics'],['versionsTab','versions']]){
    const active=panel===section
    $(tab).setAttribute('aria-pressed',String(active))
    $(panel).hidden=!active
  }
  $('join').hidden=section!=='connect'
  $('connection').scrollTop=0
  showDiagnostics()
}
function openSettings(section){
  if(!config)return
  $('connectionBrand').hidden=true
  $('connectionHeading').hidden=false
  $('settingsTitle').textContent='Einstellungen'
  $('connection').classList.add('settings-view')
  $('cancel').hidden=false
  selectSettings(section)
  $('connection').showModal()
}
wideSettings.addEventListener('change',()=>{
  if(config&&$('connection').open)selectSettings(settingsSection)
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
    $('googleForm').hidden=googleState!=='pending'
    $('googleStatus').textContent={connected:'Angemeldet',pending:'Anmeldung läuft …',disconnected:'Nicht angemeldet'}[googleState]
    $('googleAccount').textContent={connected:'Google abmelden',pending:'Anmeldung abbrechen',disconnected:'Google anmelden'}[googleState]
    if(action==='login'&&googleUrl)await transport({external:googleUrl})
  }catch(e){
    $('googleStatus').textContent=e.message
    googleState='unknown'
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
$('accountTab').onclick=()=>{selectSettings('accountSettings');googleAccount()}
$('notificationsTab').onclick=()=>{selectSettings('notificationsSettings');if(typeof notifier!=='undefined'&&notifier)notifier.refreshSettings()}
$('diagnosticsTab').onclick=()=>selectSettings('diagnostics')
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
    await transport({vault:'forget'})
    location.reload()
  }catch(e){$('problem').textContent=e.message}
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
    drafts.clear()
    restored.clear()
    expanded.clear()
    $('chatSearch').value=''
    $('showArchived').checked=false
    selectedChats.clear()
    choices.clear();modeChoices.clear()
    catalog={}
    models=[]
    select()
    if(typeof notifier!=='undefined'&&notifier)notifier.sync(projects,{seed:true,current,chatId:current?chatId():null,viewingChat:false,actions})
  }catch(e){$('problem').textContent=e.message}
  finally{$('join').disabled=$('forget').disabled=false;$('join').textContent='Verbinden →'}
}
$('newProject').onclick=()=>{$('create').showModal();$('name').focus()}
$('back').onclick=()=>$('create').close()
$('projectForm').onsubmit=async e=>{
  e.preventDefault()
  const name=$('name').value.trim()
  if(!name)return
  $('create').close()
  try{
    const p=await request('',{name,auth:$('method').value})
    $('name').value=''
    projects.push(p)
    select(p.id)
  }catch(e){error=e.message;render()}
}
async function action(method,body={}){
  const p=project()
  if(!p)return
  const actionKey=body.prompt?draftKey():p.id
  if(actions.has(actionKey))return
  error=''
  const task={started:Date.now()/1000,label:{stop:'Sicherung und Stopp …',start:'VM startet …',chat:''}[method]}
  const key=draftKey()
  if(body.prompt){
    body.supportsQuestions=true
    body.chatId=chatId()
    drafts.delete(key)
    restored.delete(key)
    body.requestId=crypto.getRandomValues(new Uint32Array(4)).join('-')
    Object.assign(task,body)
    $('prompt').value=''
    const feed=$('feed')
    feed.querySelector('.empty')?.remove()
    const pending=el('article',body.prompt,'you pending')
    stamp(pending,task.started)
    feed.append(pending)
    feed.scrollTop=feed.scrollHeight
  }
  actions.set(actionKey,task)
  setTimeout(refresh,350)
  render()
  try{
    await request('/'+p.id+'/'+method,body)
    if(body.prompt){choices.delete(key);modeChoices.delete(key)}
  }
  catch(e){
    const message=e.message.replace(/^Error invoking remote method .*?Error: /,'')
    if(body.prompt&&!task.accepted){
      let saved=false
      if(key!==draftKey()&&!drafts.get(key)){drafts.set(key,body.prompt);saved=true}
      if(key===draftKey()&&!$('prompt').value){$('prompt').value=body.prompt;saved=true}
      if(saved)restored.set(key,{requestId:body.requestId,text:body.prompt})
    }
    if(key===draftKey())error=message
  }finally{if(body.prompt)limitsLoadedAt=0;actions.delete(actionKey);render();refresh()}
}
$('toggle').onclick=()=>action(project().status==='off'?'start':'stop')
for(const method of ['steer','queue','interrupt']){
  $(method).onclick=async()=>{
    const key=draftKey(), input=$('prompt'), original=input.value
    const prompt=method==='interrupt'?'':original.trim()
    if(!prompt&&method!=='interrupt')return input.focus()
    const button=$(method)
    button.disabled=true
    error=''
    try{
      await request('/'+current+'/'+method,{chatId:chatId(),prompt})
      if(prompt&&drafts.get(key)===original)drafts.delete(key)
      if(prompt&&key===draftKey()&&input.value===original)input.value=''
    }catch(e){if(key===draftKey())error=e.message}
    finally{button.disabled=false;render();refresh()}
  }
}
$('composer').onsubmit=async e=>{
  e.preventDefault()
  if(window.cancelDictation && !$('speechBar').hidden)return $($('turnActions').hidden?'sendSpeech':'queueSpeech').click()
  const prompt=$('prompt').value.trim()
  if(prompt&&!$('turnActions').hidden)return $('queue').click()
  if(prompt&&!$('send').disabled){
    const auth=selectedChat()?.auth||project().auth
    if(auth==='google'){
      const key=draftKey()
      await googleAccount()
      if(key!==draftKey()||prompt!==$('prompt').value.trim()||$('send').disabled)return
    }
    if(auth==='google'&&googleState!=='connected'){
      $('settings').click()
      $('accountTab').click()
      return
    }
    if(auth==='chatgpt'&&account.state!=='connected')return manageLogin()
    action('chat',{prompt,permissionMode:$('permissionMode').hidden?undefined:$('permissionMode').value,model:$('model').value||null,effort:$('effort').value||null})
  }
}
$('prompt').onkeydown=e=>{
  if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&innerWidth>740){e.preventDefault();$('composer').requestSubmit()}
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
  }catch{
    $('forget').hidden=false
    $('problem').textContent='Gespeicherte Anmeldung konnte nicht geladen werden.'
  }
  if(!config)$('connection').showModal()
}
restore()
function poll(){
  refresh()
  setTimeout(poll,actions.size||projects.some(p=>p.busy)?850:2500)
}
setTimeout(poll,2500)

notifier=typeof createNotifier==='function'?createNotifier({
  $,transport,request,
  isDesktop:Boolean(window.desktop),
  isAndroid:Boolean(window.Android),
  storage:localStorage,
  getConfig:()=>config,
  onOpenChat:(pid,cid)=>{
    if($('connection').open&&config)$('connection').close()
    select(pid,cid)
  }
}):null
notifier?.bindSettings()
window.openChat=(pid,cid)=>{
  notifier?.requestOpenChat(pid,cid,projects)
  if(config&&!projects.some(p=>p.id===pid))refreshList()
}
window.pushStatusChanged=()=>{
  if($('connection').open&&!$('notificationsSettings').hidden)notifier?.refreshSettings()
}
window.desktop?.onOpenChat?.(target=>window.openChat(target?.projectId,target?.chatId))
window.addEventListener('focus',()=>{
  if(current&&!files&&!usage)notifier?.activeChanged(current,chatId(),true)
})

$('feed').addEventListener('click',async event=>{
  const link=event.target.closest('article a')
  if(!link)return
  event.preventDefault()
  try{await transport({external:link.href})}
  catch(e){error=e.message;render()}
})

if(window.Android || window.desktop){
  const mic=$('dictate'), field=$('prompt'), bar=$('speechBar'), status=$('speechStatus')
  const stop=$('stopSpeech'), send=$('sendSpeech'), steer=$('steerSpeech'), queue=$('queueSpeech')
  const controls=[stop,send,steer,queue]
  let active
  mic.hidden=false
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
    if(d.key===draftKey() && field.value===d.preview)field.value=d.before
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
    transport({stopSpeech:d.id}).catch(e=>{ $('speechError').textContent=e.message })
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
      if(!words && d.key===draftKey() && field.value===d.preview)field.value=d.before
      if(insert(d,words))action=d.action
    }catch(error){
      if(active===d)$('speechError').textContent=error.message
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
