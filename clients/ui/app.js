'use strict'
const $ = id => document.getElementById(id)
const pending = new Map(), actions = new Map(), drafts = new Map()
let seq = 0, config, projects = [], current, files = false, polling = false, lastView = '', error = ''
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
function request(path='',body=null,download='',credentials=config) {
  return transport({...credentials,path:'/projects'+path,body,download})
}
function el(tag,text,cls='') {
  const n=document.createElement(tag)
  n.textContent=text
  n.className=cls
  return n
}
const project=()=>projects.find(p=>p.id===current)
const drawer=open=>document.body.classList.toggle('drawer',open)
$('menu').onclick=()=>drawer(true)
document.querySelector('main').addEventListener('click',e=>{
  if(e.target!==$('menu') && document.body.classList.contains('drawer')) {
    e.stopPropagation()
    e.preventDefault()
    drawer(false)
  }
},true)
function select(id) {
  if(current) drafts.set(current,$('prompt').value)
  current=id
  $('prompt').value=drafts.get(id)||''
  error=''
  files=false
  lastView=''
  $('feed').replaceChildren()
  $('login').hidden=true
  drawer(false)
  render()
  refresh()
}
function render(){
  const p=project()
  $('list').replaceChildren(...projects.map(item=>{
    const b=el('button','',item.id===current?'active':'')
    b.append(el('i','',item.status),el('span',item.name))
    b.onclick=()=>select(item.id)
    return b
  }))
  $('title').textContent=p?.name||'Projekte'
  $('tabs').hidden=$('toggle').hidden=!p
  $('composer').hidden=!p||files
  $('status').textContent=p?({off:'Aus',running:'Aktiv',starting:'Startet',deleting:'Löscht'})[p.status]:''
  $('warning').textContent=error||(p?.idle_error?'Automatischer Stopp fehlgeschlagen. Die VM kann weiter Kosten verursachen. Erneuter Versuch folgt.':'')
  $('warning').hidden=!$('warning').textContent
  if(!p){
    $('feed').replaceChildren(empty('Dein erstes Projekt','Lege ein Projekt an, um mit Codex zu arbeiten.',true))
    return
  }
  $('auth').textContent=p.auth==='chatgpt'?'ChatGPT-Abo':'API-Key'
  $('chatTab').classList.toggle('selected',!files)
  $('filesTab').classList.toggle('selected',files)
  const busy=p.busy||actions.has(current)
  $('toggle').textContent=p.status==='off'?'VM starten':p.status==='running'?'Sichern & stoppen':'Stoppen'
  $('send').disabled=busy||p.status==='deleting'
  $('toggle').disabled=busy
  $('hint').textContent=busy?(actions.get(current)||'Auftrag läuft …'):
    p.status==='off'?'Senden startet eine kostenpflichtige VM.':
    'Automatischer Stopp nach '+(p.idle_minutes||30)+' Min. ohne Aktivität.'
  if(!p.login_required){$('login').hidden=true;$('code').textContent=''}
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
function show(data,p) {
  const signature=JSON.stringify([p.id,files,data])
  if(signature===lastView)return
  const feed=$('feed')
  const scroll=!lastView||feed.scrollHeight-feed.scrollTop-feed.clientHeight<80
  lastView=signature
  const nodes=[]
  if(files) {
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
    for(const {event:e} of data) {
      if(e.role==='user')nodes.push(el('article',e.text,'you'))
      else if(e.sessionUpdate==='agent_message_chunk' && e.content?.type==='text'){
        if(!nodes.at(-1)?.classList.contains('agent'))nodes.push(el('article','','agent'))
        nodes.at(-1).append(e.content.text)
      } else if(e.sessionUpdate==='tool_call') nodes.push(el('div','› '+e.title,'tool'))
      else if(e.permission)nodes.push(el('div','Berechtigungsanfrage abgelehnt','tool'))
      else if(e.stopReason&&e.stopReason!=='end_turn')nodes.push(el('div',e.stopReason,'tool'))
    }
    if(!nodes.length)nodes.push(empty('Woran arbeiten wir?','Sende Codex die erste Aufgabe für „'+p.name+'“.'))
  }
  feed.replaceChildren(...nodes)
  if(scroll)feed.scrollTop=files?0:feed.scrollHeight
}
async function refresh(){
  if(!config||polling)return
  polling=true
  const origin=config
  try{
    const list=await request()
    if(config!==origin)return
    projects=list
    render()
    const p=project(), tab=files
    if(!p)return
    if(p.login_required){
      const challenge=await request('/'+p.id+'/login')
      if(current===p.id&&challenge.code){
        $('login').hidden=false
        $('code').textContent=challenge.code
      }
    }
    const data=await request('/'+p.id+(tab?'/files':'/history'))
    if(current===p.id&&files===tab&&config===origin)show(data,p)
  }catch(e){$('warning').hidden=false;$('warning').textContent=e.message}
  finally{polling=false}
}
$('verify').onclick=()=>transport({login:true})
$('chatTab').onclick=()=>{files=false;render();refresh()}
$('filesTab').onclick=()=>{files=true;render();refresh()}
$('connection').oncancel=e=>{if(!config)e.preventDefault()}
$('settings').onclick=()=>{drawer(false);$('cancel').hidden=false;$('connection').showModal()}
$('cancel').onclick=()=>$('connection').close()
$('connect').onsubmit=async e=>{
  e.preventDefault()
  const credentials={url:$('address').value.trim().replace(/\/+$/,''),token:$('token').value.trim()}
  $('join').disabled=true
  try {
    const list=await request('',null,'',credentials)
    if(!Array.isArray(list))throw Error('Unerwartete Antwort des Controllers')
    projects=list
    config=credentials
    $('token').value=''
    $('problem').textContent=''
    $('connection').close()
    current=null
    drafts.clear()
    select(projects[0]?.id)
  }catch(e){$('problem').textContent=e.message}
  finally{$('join').disabled=false}
}
$('newProject').onclick=()=>{drawer(false);$('create').showModal();$('name').focus()}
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
  if(!p||actions.has(p.id))return
  error=''
  actions.set(p.id,{stop:'Sicherung und Stopp …',start:'VM startet …',chat:'Codex arbeitet …'}[method])
  if(body.prompt)$('prompt').value=''
  render()
  try{await request('/'+p.id+'/'+method,body)}
  catch(e){
    if(p.id===current){
      error=e.message+' Prüfe den VM-Status.'
      if(body.prompt&&!$('prompt').value)$('prompt').value=body.prompt
    }
  }finally{actions.delete(p.id);render();refresh()}
}
$('toggle').onclick=()=>action(project().status==='off'?'start':'stop')
$('composer').onsubmit=e=>{
  e.preventDefault()
  const prompt=$('prompt').value.trim()
  if(prompt&&!$('send').disabled)action('chat',{prompt})
}
$('prompt').onkeydown=e=>{
  if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&innerWidth>740){e.preventDefault();$('composer').requestSubmit()}
}
if(window.desktop)$('address').value='http://127.0.0.1:8765'
$('connection').showModal()
setInterval(refresh,2500)
