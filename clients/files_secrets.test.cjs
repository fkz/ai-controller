const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')
const source=fs.readFileSync(__dirname+'/ui/app.js','utf8')
const part=(from,to)=>source.slice(source.indexOf(from),source.indexOf(to,source.indexOf(from)))

test('formatBytes and fileBadge format sizes and extensions cleanly',()=>{
  const ctx=vm.createContext({})
  vm.runInContext(part('function formatBytes','let fileBrowser='),ctx)
  assert.equal(ctx.formatBytes(0),'0 B')
  assert.equal(ctx.formatBytes(512),'512 B')
  assert.equal(ctx.formatBytes(1536),'1,5 KB')
  assert.equal(ctx.formatBytes(20480),'20 KB')
  assert.equal(ctx.formatBytes(2.5*1048576),'2,5 MB')
  assert.equal(ctx.fileBadge('docs/README.md'),'MD')
  assert.equal(ctx.fileBadge('img/logo.PNG'),'IMG')
  assert.equal(ctx.fileBadge('src/app.py'),'PY')
  assert.equal(ctx.fileBadge('Makefile'),'FILE')
})

test('buildFileTree groups directories, sorts folders first and filters by query',()=>{
  const ctx=vm.createContext({})
  vm.runInContext(part('function formatBytes','let fileBrowser='),ctx)
  const files={
    'zebra.txt':{size:10},
    'src/z.js':{size:20},
    'src/a.js':{size:30},
    'docs/guide.md':{size:40},
    'alpha.txt':{size:5},
  }
  const tree=ctx.buildFileTree(files,'')
  assert.equal(tree.count,5)
  assert.deepEqual(Array.from(tree.sortedDirs,d=>d.name),['docs','src'])
  assert.deepEqual(Array.from(tree.files,f=>f.name),['alpha.txt','zebra.txt'])
  assert.deepEqual(Array.from(tree.sortedDirs[1].files,f=>f.name),['a.js','z.js'])

  const filtered=ctx.buildFileTree(files,'guide')
  assert.equal(filtered.count,1)
  assert.deepEqual(Array.from(filtered.sortedDirs,d=>d.name),['docs'])
  assert.equal(filtered.files.length,0)
})

test('worktree scope helpers highlight active chat, name other worktrees and strip display prefix',()=>{
  const ctx=vm.createContext({})
  vm.runInContext(part('function formatBytes','let fileBrowser='),ctx)
  const proj={
    id:'p1',
    chats:[
      {id:'main',name:'Hauptchat',lastReplyAt:100},
      {id:'436589ea13ed4105b8979e9a9f276f43',name:'Dateien verbessern',lastReplyAt:300},
      {id:'99887766554433221100aabbccddeeff',name:'Tests schreiben',lastReplyAt:250},
      {id:'11112222333344445555666677778888',name:'Alter Entwurf',archived:true,lastReplyAt:400},
    ],
  }
  const allFiles={
    'README.md':{size:10},
    'worktrees/436589ea13ed4105b8979e9a9f276f43/ai-controller/api.py':{size:200},
    'worktrees/99887766554433221100aabbccddeeff/docs/test.md':{size:50},
    'worktrees/11112222333344445555666677778888/old.txt':{size:12},
    'worktrees/deadbeef12345678/orphan.txt':{size:8},
  }
  const activeId='436589ea13ed4105b8979e9a9f276f43'
  const scopes=ctx.buildWorktreeScopes(proj,activeId,null,allFiles)
  assert.equal(scopes.active.id,activeId)
  assert.equal(scopes.active.label,'Dateien verbessern')
  assert.equal(scopes.active.isActive,true)
  assert.equal(scopes.active.badge,'Aktiver Chat')
  assert.equal(scopes.hasOtherWorktrees,true)
  assert.deepEqual(
    Array.from(scopes.others,s=>[s.id,s.label,s.archived,s.isKnownChat]),
    [
      ['main','Hauptchat',false,true],
      ['99887766554433221100aabbccddeeff','Tests schreiben',false,true],
      ['11112222333344445555666677778888','Alter Entwurf',true,true],
      ['deadbeef12345678','Worktree deadbeef…',false,false],
    ]
  )
  assert.equal(scopes.allScope.id,'all')

  // Scoped display strips worktrees/<cid>/ prefix while preserving realPath
  const scopedActive=ctx.scopeFilesForDisplay(allFiles,activeId)
  assert.deepEqual(Object.keys(scopedActive.displayFiles),['ai-controller/api.py'])
  assert.equal(
    scopedActive.displayFiles['ai-controller/api.py'].realPath,
    'worktrees/436589ea13ed4105b8979e9a9f276f43/ai-controller/api.py'
  )

  const scopedMain=ctx.scopeFilesForDisplay(allFiles,'main')
  assert.deepEqual(Object.keys(scopedMain.displayFiles),['README.md'])

  // All-mode file tree prioritizes active worktree first and filters by chat name
  const dirMeta=dirPath=>ctx.worktreeFolderInfo(dirPath,proj,activeId)
  const treeAll=ctx.buildFileTree(allFiles,'',dirMeta)
  const wtDir=treeAll.sortedDirs.find(d=>d.name==='worktrees')
  assert.equal(wtDir.sortedDirs[0].name,activeId)
  assert.equal(dirMeta('worktrees/'+activeId).label,'Dateien verbessern')
  assert.equal(dirMeta('worktrees/'+activeId).isActive,true)

  const byChatName=ctx.buildFileTree(allFiles,'tests schreiben',dirMeta)
  assert.equal(byChatName.count,1)
  assert.equal(byChatName.sortedDirs[0].sortedDirs[0].name,'99887766554433221100aabbccddeeff')
})

test('historyNodes renders secret grant and denial audit events safely',()=>{
  const el=(tag,text,cls='')=>({tag,text,cls,dataset:{},children:[],append(...xs){this.children.push(...xs)}})
  const ctx=vm.createContext({el,renderMessage(){},setInterval(){},document:{querySelectorAll:()=>[]}})
  vm.runInContext(part('function messageTime','function show(data'),ctx)
  const nodes=ctx.historyNodes([
    {seq:1,time:100,event:{secretDecision:'granted',secretName:'github-token'}},
    {seq:2,time:101,event:{secretDecision:'granted',secretName:'chat-key',secretScope:'chat',secretPath:'/home/runner/.chat-secrets/abc123/chat-key'}},
    {seq:3,time:102,event:{secretDecision:'granted',secretName:'proj-key',secretScope:'project',secretPath:'/home/runner/.secrets/proj-key'}},
    {seq:4,time:103,event:{secretDecision:'denied',secretName:'prod-key'}},
  ],{querySelectorAll:()=>[]})
  assert.equal(nodes.length,4)
  assert.equal(nodes[0].text,'Secret „github-token“ freigegeben (/home/runner/.secrets/github-token)')
  assert.equal(nodes[1].text,'Secret „chat-key“ für diesen Chat freigegeben (/home/runner/.chat-secrets/abc123/chat-key)')
  assert.equal(nodes[2].text,'Secret „proj-key“ für dieses Projekt freigegeben (/home/runner/.secrets/proj-key)')
  assert.equal(nodes[3].text,'Secret-Anfrage für „prod-key“ abgelehnt')
})

test('historyNodes renders script run and denial audit events cleanly',()=>{
  const el=(tag,text,cls='')=>({tag,text,cls,dataset:{},children:[],append(...xs){this.children.push(...xs)}})
  const ctx=vm.createContext({el,renderMessage(){},setInterval(){},document:{querySelectorAll:()=>[]}})
  vm.runInContext(part('function messageTime','function show(data'),ctx)
  const nodes=ctx.historyNodes([
    {seq:1,time:100,event:{scriptDecision:'denied',scriptName:'deploy-prod'}},
    {seq:2,time:101,event:{scriptRun:{name:'deploy-prod',target:'controller',exitCode:0,timedOut:false,durationMs:1460}}},
    {seq:3,time:102,event:{scriptRun:{name:'build-worker',target:'worker',exitCode:null,timedOut:true,durationMs:5000}}},
    {seq:4,time:103,event:{cronTrigger:{job:'disk-watch',script:'check-disk',source:'cron'}}},
    {seq:5,time:104,event:{cronTrigger:{job:null,script:'manual-check',source:'manual'}}},
  ],{querySelectorAll:()=>[]})
  assert.equal(nodes.length,5)
  assert.equal(nodes[0].text,'Skript-Ausführung für „deploy-prod“ abgelehnt')
  assert.equal(nodes[1].text,'Skript „deploy-prod“ (Controller) · Exit 0 · 1,5 s')
  assert.equal(nodes[2].text,'Skript „build-worker“ (Worker-VM) · Zeitüberschreitung · 5,0 s')
  assert.equal(nodes[3].text,'Ausgelöst durch Cron-Job „disk-watch“ (Skript „check-disk“)')
  assert.equal(nodes[4].text,'Ausgelöst durch Skript „manual-check“')
})

test('historyNodes renders collapsible output for scriptRun events and preserves open state',()=>{
  const el=(tag,text,cls='')=>({tag,text,cls,dataset:{},children:[],append(...xs){this.children.push(...xs)}})
  const ctx=vm.createContext({el,renderMessage(){},setInterval(){},document:{querySelectorAll:()=>[]}})
  vm.runInContext(part('function messageTime','function show(data'),ctx)
  const rows=[
    {seq:10,time:200,event:{scriptRun:{name:'nextcloud-status',target:'controller',args:[],exitCode:0,timedOut:false,durationMs:4500,stdout:'status: ok\n',stderr:'',truncated:false}}},
    {seq:11,time:201,event:{scriptRun:{name:'deploy-prod',target:'worker',args:['prod','--dry-run'],exitCode:1,timedOut:false,durationMs:1250,stdout:'step 1',stderr:'boom',truncated:true}}},
    {seq:12,time:202,event:{scriptRun:{name:'silent-check',target:'controller',args:[],exitCode:0,timedOut:false,durationMs:120,stdout:'',stderr:'',truncated:false}}},
  ]
  const nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[{dataset:{key:'script-run-10'}}]})
  assert.equal(nodes.length,3)

  const okBox=nodes[0].children[0]
  assert.equal(okBox.tag,'details')
  assert.equal(okBox.dataset.key,'script-run-10')
  assert.equal(okBox.open,true)
  assert.equal(okBox.children[0].text,'Skript „nextcloud-status“ (Controller) · Exit 0 · 4,5 s')
  assert.equal(okBox.children[1].tag,'pre')
  assert.equal(okBox.children[1].text,'status: ok\n')

  const errBox=nodes[1].children[0]
  assert.equal(errBox.tag,'details')
  assert.equal(errBox.dataset.key,'script-run-11')
  assert.equal(errBox.open,false)
  assert.equal(errBox.children[0].text,'Skript „deploy-prod“ (Worker-VM) · Exit 1 · 1,3 s · gekürzt')
  assert.equal(errBox.children[1].cls,'script-run-args')
  assert.equal(errBox.children[1].text,'Args: prod --dry-run')
  assert.equal(errBox.children[2].tag,'pre')
  assert.equal(errBox.children[2].text,'step 1\n[stderr]\nboom')

  const emptyBox=nodes[2].children[0]
  assert.equal(emptyBox.tag,'details')
  assert.equal(emptyBox.children[0].text,'Skript „silent-check“ (Controller) · Exit 0 · 0,1 s')
  assert.equal(emptyBox.children[1].text,'Keine Ausgabe')
})

test('scriptSecretEnvName and parseScriptArgs format env vars and split quoted args',()=>{
  const ctx=vm.createContext({})
  vm.runInContext(part('function scriptSecretEnvName','function renderScriptCodePreview'),ctx)
  assert.equal(ctx.scriptSecretEnvName('deploy-token'),'AI_SECRET_DEPLOY_TOKEN')
  assert.equal(ctx.scriptSecretEnvName('prod.env'),'AI_SECRET_PROD_ENV')
  assert.equal(ctx.scriptSecretEnvName('123key'),'AI_SECRET_S_123KEY')
  assert.deepEqual(Array.from(ctx.parseScriptArgs('')),[])
  assert.deepEqual(
    Array.from(ctx.parseScriptArgs('staging --tag "v1.2.3 beta" \'no $expand\'')),
    ['staging','--tag','v1.2.3 beta','no $expand']
  )
})

test('formatRunSource and formatRunStatusBadge format cron and script run statuses',()=>{
  const ctx=vm.createContext({})
  vm.runInContext(part('function formatRunTimestamp','function openTriggeredChat'),ctx)
  assert.equal(ctx.formatRunSource('cron','nightly'),'Cron · nightly')
  assert.equal(ctx.formatRunSource('agent',null),'Agent')
  assert.equal(ctx.formatRunSource('manual',null),'Manuell')
  assert.equal(ctx.formatRunSource('manual','nightly'),'Manuell · nightly')
  assert.deepEqual({...ctx.formatRunStatusBadge({status:'completed',exitCode:0})},{text:'Exit 0',cls:'ok'})
  assert.deepEqual({...ctx.formatRunStatusBadge({status:'failed',exitCode:2})},{text:'Exit 2',cls:'err'})
  assert.deepEqual({...ctx.formatRunStatusBadge({status:'timeout',timedOut:true})},{text:'Zeitüberschreitung',cls:'err'})
  assert.deepEqual({...ctx.formatRunStatusBadge({status:'running'})},{text:'Läuft …',cls:'running'})
  assert.deepEqual({...ctx.formatRunStatusBadge({status:'error'})},{text:'Fehler',cls:'err'})
})

test('formatServerSecretMeta and secret views display associated projects and scripts',async()=>{
  const makeEl=(tag,text='',cls='')=>{
    const node={
      tag,
      textContent:text,
      className:cls,
      children:[],
      attrs:{},
      hidden:false,
      append(...xs){for(const x of xs)this.children.push(typeof x==='string'?{textContent:x,children:[]}:x)},
      replaceChildren(...xs){this.children=[];this.append(...xs)},
      setAttribute(k,v){this.attrs[k]=v},
      get lastChild(){return this.children[this.children.length-1]},
    }
    return node
  }
  const collectText=node=>!node?'':[node.textContent||'',...(node.children||[]).map(collectText)].filter(Boolean).join(' ')
  const listNode=makeEl('div')
  const confirmed=[],sent=[]
  const ctx=vm.createContext({
    el:makeEl,
    projects:[{id:'p1',name:'Werkstatt'}],
    $:id=>id==='serverSecretsList'?listNode:makeEl('div'),
    confirm:msg=>{confirmed.push(msg);return false},
    navigator:{},
    request:async(path,body)=>sent.push({path,body}),
    refresh(){},
    openSettings(){},
    loadServerSecrets(){},
    lastView:'',
  })
  vm.runInContext(part('function formatBytes','let fileBrowser='),ctx)
  vm.runInContext(part('function grantDuration','function renderSecretQuestion'),ctx)
  vm.runInContext(part('let serverSecrets=','async function loadServerSecrets'),ctx)

  assert.equal(
    ctx.formatServerSecretMeta({
      size:28,
      projects:[{id:'p1',name:'Werkstatt'}],
      scripts:[{name:'deploy-prod',target:'controller'},{name:'check-issues',target:'controller'}],
    }),
    '28 B · Projekte: Werkstatt'
  )
  assert.equal(
    ctx.formatServerSecretMeta({size:10,projects:[{id:'p1',name:'Blog'}],scripts:[]}),
    '10 B · Projekte: Blog'
  )
  assert.equal(
    ctx.formatServerSecretMeta({size:12,projects:[],chats:[{projectName:'Werkstatt',chatName:'Bugfix'}],scripts:[{name:'nightly',target:'worker'}]}),
    '12 B · Chats: Werkstatt / Bugfix'
  )
  assert.equal(
    ctx.formatServerSecretMeta({size:5,projects:[],chats:[],scripts:[]}),
    '5 B · Noch keinem Projekt, Chat oder Skript zugeordnet'
  )

  ctx._seedSecrets=[
    {name:'deploy-token',size:42,readonly:false,description:'Token',projects:[{id:'p1',name:'Werkstatt'}],scripts:[{name:'deploy-prod',target:'controller'}]},
    {name:'script-only',size:16,access:{mode:'scripts'},grants:[],readonly:false,description:'',projects:[],scripts:[{name:'nightly',target:'worker'}]},
  ]
  vm.runInContext('serverSecrets = _seedSecrets; renderServerSecrets()',ctx)
  const renderedText=collectText(listNode)
  assert.match(renderedText,/42 B · Projekte: Werkstatt.*Gebundene Skripte deploy-prod Controller/)
  assert.match(renderedText,/16 B.*Gebundene Skripte nightly Worker-VM Anfragen · Nur Skripte Keine Chat- oder Projektfreigaben/)

  // Clicking delete on a secret bound to scripts warns about affected scripts
  const delBtn=listNode.children[0].children[1].children[1]
  delBtn.onclick()
  assert.equal(confirmed.length,1)
  assert.match(confirmed[0],/Skripten: deploy-prod/)

  // Project secrets view shows chat-scoped, project-scoped, other-chat, and ungranted secrets
  const feed=makeEl('div')
  ctx.renderProjectSecretsView({
    directory:'/home/runner/.secrets',
    chatId:'c1',
    chatDirectory:'/home/runner/.chat-secrets/c1',
    vmRunning:false,
    granted:['deploy-token'],
    chatGranted:['chat-temp'],
    secretExpiries:{'chat:c1':{'chat-temp':Date.now()/1000+899}},
    chatGrants:{c1:['chat-temp'],c2:['other-chat-sec']},
    chats:[{id:'main',name:'Hauptchat'},{id:'c1',name:'Release'},{id:'c2',name:'Analyse'}],
    available:[
      {name:'deploy-token',size:42,readonly:false,scripts:[{name:'deploy-prod',target:'controller'}]},
      {name:'chat-temp',size:20,readonly:false,scripts:[]},
      {name:'other-chat-sec',size:14,readonly:false,scripts:[]},
      {name:'script-only',size:16,readonly:false,scripts:[{name:'nightly',target:'worker'}]},
    ],
  },{id:'p1',name:'Werkstatt'},feed)
  const projText=collectText(feed)
  assert.match(projText,/Nur für diesen Chat \(„Release“\) \(1\)/)
  assert.match(projText,/\/home\/runner\/\.chat-secrets\/c1\/chat-temp/)
  assert.match(projText,/Für das ganze Projekt freigegeben \(1\)/)
  assert.match(projText,/In anderen Chats freigegeben \(1\)/)
  assert.match(projText,/Chat: Analyse/)
  assert.match(projText,/Für diesen Chat/)
  assert.match(projText,/Ganzes Projekt/)
  assert.match(projText,/Gebundene Skripte deploy-prod Controller/)
  assert.match(projText,/Gebundene Skripte nightly Worker-VM/)
  const [banner,chat,project,others,available]=feed.children[0].children
  assert.doesNotMatch(collectText(banner),/Freigabedauer/)
  assert.match(collectText(chat),/Noch 15 Min./)
  const controls=chat.children[1].children[0].lastChild.lastChild.lastChild
  controls.children[0].lastChild.value='0'
  await controls.lastChild.onclick()
  const grant=available.children[2].lastChild
  grant.children[0].lastChild.value='240'
  assert.equal(available.children[1].lastChild.children[0].lastChild.value,'60')
  await grant.children[1].onclick()
  assert.deepEqual(JSON.parse(JSON.stringify(sent)),[
    {path:'/p1/secrets',body:{action:'set_duration',scope:'chat',chatId:'c1',name:'chat-temp',durationMinutes:0}},
    {path:'/p1/secrets',body:{action:'grant',scope:'chat',chatId:'c1',name:'script-only',durationMinutes:240}},
  ])
})

test('secret access requires a choice and confirms lost grants separately from value edits',async()=>{
  const el=(tag,textContent='',className='')=>({
    tag,textContent,className,children:[],
    append(...nodes){this.children.push(...nodes)},
    get lastChild(){return this.children.at(-1)},
    setAttribute(){}
  })
  const projects=[{id:'p1',name:'Website'},{id:'p2',name:'Server'}]
  const calls=[],warnings=[]
  const ctx=vm.createContext({
    projects,el,request:async(...args)=>calls.push(args),loadServerSecrets(){},refresh(){},lastView:'',
    confirm:msg=>{warnings.push(msg);return warnings.length>1}
  })
  vm.runInContext(part('function grantDuration','function renderProjectSecretsView'),ctx)
  vm.runInContext(part('let serverSecrets=','async function loadServerSecrets'),ctx)
  const form=el('form')
  const read=ctx.secretAccessPicker(form,null,projects[0])
  assert.throws(read,/auswählen/)
  const [label,choices]=form.lastChild.children
  assert.deepEqual(Array.from(label.lastChild.children,option=>option.value),['','selected','all'])
  label.lastChild.value='selected'
  label.lastChild.onchange()
  assert.equal(choices.hidden,false)
  assert.equal(choices.children[0].children[0].disabled,true)
  assert.deepEqual(Array.from(read().projectIds),['p1'])
  const row=el('div')
  ctx.appendSecretAccess(row,{name:'key',readonly:true,access:{mode:'all'},grants:[{projectId:'p1',projectName:'Website'}]})
  const details=row.lastChild
  details.open=true
  details.ontoggle()
  const [picker,boxes]=details.children[1].children
  picker.lastChild.value='selected'
  await details.lastChild.onclick()
  assert.match(details.children[2].textContent,/mindestens ein Projekt/)
  boxes.children[1].children[0].checked=true
  await details.lastChild.onclick()
  assert.match(warnings[0],/Website/)
  assert.equal(calls.length,0)
  await details.lastChild.onclick()
  assert.deepEqual(JSON.parse(JSON.stringify(calls)),[
    ['/secrets',{action:'set_access',name:'key',access:{mode:'selected',projectIds:['p2']}}]
  ])
})

test('renderSecretQuestion defaults to chat scope and toggles between chat and project scope',async()=>{
  const makeEl=(tag,text='',cls='')=>{
    const node={
      tag,
      textContent:text,
      className:cls,
      children:[],
      attrs:{},
      hidden:false,
      disabled:false,
      append(...xs){for(const x of xs)this.children.push(typeof x==='string'?{textContent:x,children:[]}:x)},
      replaceChildren(...xs){this.children=[];this.append(...xs)},
      setAttribute(k,v){this.attrs[k]=v},
      get lastChild(){return this.children[this.children.length-1]},
    }
    return node
  }
  const collectText=node=>!node?'':[node.textContent||'',...(node.children||[]).map(collectText)].filter(Boolean).join(' ')
  const findButtons=(node,out=[])=>{
    if(!node)return out
    if(node.tag==='button')out.push(node)
    for(const c of node.children||[])findButtons(c,out)
    return out
  }
  const sent=[]
  const ctx=vm.createContext({
    el:makeEl,
    Option:class{constructor(t,v){this.textContent=t;this.value=v}},
    request:async(path,body)=>{sent.push({path,body});return {}},
    refresh(){},
  })
  vm.runInContext(part('function grantDuration','function scriptSecretEnvName'),ctx)

  const form=makeEl('form')
  ctx.renderSecretQuestion(
    form,
    {id:'p1'},
    {
      id:'q1',
      chatId:'c9',
      secretRequest:{
        name:'api-key',
        reason:'API-Abfrage',
        exists:true,
        description:'Test key',
        defaultScope:'chat',
        chatTargetPath:'/home/runner/.chat-secrets/c9/api-key',
        projectTargetPath:'/home/runner/.secrets/api-key',
      },
    },
    'Codex'
  )

  // Default scope is chat
  assert.match(collectText(form),/\/home\/runner\/\.chat-secrets\/c9\/api-key/)
  const buttons=findButtons(form)
  const chatBtn=buttons.find(b=>b.textContent==='Nur für diesen Chat')
  const projBtn=buttons.find(b=>b.textContent==='Ganzes Projekt')
  const submitBtn=buttons.find(b=>b.className==='primary')
  assert.equal(chatBtn.attrs['aria-pressed'],'true')
  assert.equal(projBtn.attrs['aria-pressed'],'false')
  assert.equal(submitBtn.textContent,'Für diesen Chat freigeben')

  // Switching to project updates target path & submit label
  projBtn.onclick()
  assert.equal(projBtn.attrs['aria-pressed'],'true')
  assert.equal(submitBtn.textContent,'Für dieses Projekt freigeben')
  assert.match(collectText(form),/\/home\/runner\/\.secrets\/api-key/)

  const duration=form.children.find(c=>c.textContent==='Freigabedauer ').lastChild
  assert.match(collectText(duration),/1 Stunde/)
  assert.equal(duration.value,'60')
  assert.doesNotMatch(collectText(form),/dauerhaft/)
  assert.match(collectText(form),/bleibt auf dem Server/)
  await form.onsubmit({preventDefault(){}})
  assert.deepEqual(JSON.parse(JSON.stringify(sent)),[{
    path:'/p1/answer',
    body:{
      id:'q1',
      chatId:'c9',
      action:'accept',
      content:{mode:'grant_existing',name:'api-key',scope:'project',durationMinutes:60},
    },
  }])
})

test('renderScriptQuestion supports once, chat, and project approval scopes and renderProjectScriptsView toggles chat approval',async()=>{
  const makeEl=(tag,text='',cls='')=>{
    const node={
      tag,
      textContent:text,
      className:cls,
      children:[],
      attrs:{},
      hidden:false,
      disabled:false,
      append(...xs){for(const x of xs)this.children.push(typeof x==='string'?{textContent:x,children:[]}:x)},
      replaceChildren(...xs){this.children=[];this.append(...xs)},
      setAttribute(k,v){this.attrs[k]=v},
      get lastChild(){return this.children[this.children.length-1]},
    }
    return node
  }
  const collectText=node=>!node?'':[node.textContent||'',...(node.children||[]).map(collectText)].filter(Boolean).join(' ')
  const findButtons=(node,out=[])=>{
    if(!node)return out
    if(node.tag==='button')out.push(node)
    for(const c of node.children||[])findButtons(c,out)
    return out
  }
  const sent=[]
  const ctx=vm.createContext({
    el:makeEl,
    Option:class{constructor(t,v){this.textContent=t;this.value=v}},
    request:async(path,body)=>{sent.push({path,body});return {}},
    refresh(){},
    refreshList(){},
    openSettings(){},
    loadServerScripts(){},
    loadServerCron(){},
    chatId:()=>'c1',
    lastView:'',
  })
  vm.runInContext(part('function scriptSecretEnvName','function renderPermissionQuestion'),ctx)
  vm.runInContext(part('function grantDuration','function renderSecretQuestion'),ctx)
  vm.runInContext(part('function renderScriptQuestion','let serverSecrets='),ctx)

  // 1) Interactive script question defaults to once and supports chat scope
  const form=makeEl('form')
  ctx.renderScriptQuestion(
    form,
    {id:'p1'},
    {
      id:'sq1',
      chatId:'c1',
      scriptRequest:{supportsDuration:true,name:'deploy-site',description:'Deploy',reason:'Push build',target:'controller',secrets:[],supportsExact:true,args:['read','file']},
    },
    'Antigravity'
  )
  const qBtns=findButtons(form)
  const onceBtn=qBtns.find(b=>b.textContent==='Einmalig')
  const chatBtn=qBtns.find(b=>b.textContent==='Für diesen Chat')
  const projBtn=qBtns.find(b=>b.textContent==='Ganzes Projekt')
  const submitBtn=qBtns.find(b=>b.className==='primary')
  assert.equal(onceBtn.attrs['aria-pressed'],'true')
  assert.equal(submitBtn.textContent,'Ausführen')

  const picker=form.children.find(c=>c.children.some(x=>x.className==='grant-duration'))
  assert.ok(picker.hidden)
  chatBtn.onclick()
  assert.equal(picker.hidden,false)
  const duration=picker.lastChild.lastChild
  assert.equal(duration.value,'60')
  duration.value='15'
  assert.equal(chatBtn.attrs['aria-pressed'],'true')
  assert.equal(projBtn.attrs['aria-pressed'],'false')
  assert.equal(submitBtn.textContent,'Ausführen & für Chat erlauben')

  assert.equal(qBtns.find(b=>b.textContent==='Nur dieser Aufruf').attrs['aria-pressed'],'true')
  const first=qBtns.find(b=>b.textContent==='"read"')
  first.onclick()
  assert.equal(first.attrs['aria-pressed'],'true')
  assert.equal(qBtns.find(b=>b.textContent==='"file"').attrs['aria-pressed'],'false')
  await form.onsubmit({preventDefault(){}})
  assert.deepEqual(JSON.parse(JSON.stringify(sent)),[{
    path:'/p1/answer',
    body:{
      id:'sq1',
      chatId:'c1',
      action:'accept',
      content:{autoApprove:true,scope:'chat',prefixLength:1,durationMinutes:15},
    },
  }])

  const once=makeEl('form')
  ctx.renderScriptQuestion(once,{id:'p1'},{id:'sq0',chatId:'c1',
    scriptRequest:{name:'status',supportsExact:true,supportsDuration:true,args:[]}},'Codex')
  await once.onsubmit({preventDefault(){}})
  assert.deepEqual(JSON.parse(JSON.stringify(sent.at(-1).body.content)),{autoApprove:false,scope:'once'})

  const empty=makeEl('form')
  ctx.renderScriptQuestion(empty,{id:'p1'},{id:'sq2',chatId:'c1',
    scriptRequest:{name:'status',supportsExact:true,args:[]}},'Codex')
  findButtons(empty).find(b=>b.textContent==='Ganzes Projekt').onclick()
  assert.match(collectText(empty),/Nur ohne Argumente/)
  await empty.onsubmit({preventDefault(){}})
  assert.deepEqual(JSON.parse(JSON.stringify(sent.at(-1).body.content)),
    {autoApprove:true,scope:'project',exact:true})

  // 2) Group rules by scope, keeping mixed rules together and chat exceptions explicit.
  sent.length=0
  const feed=makeEl('div')
  ctx.renderProjectScriptsView({
    chatId:'c1',
    vmRunning:false,
    chats:[{id:'main',name:'Hauptchat'},{id:'c1',name:'Release'},{id:'c2',name:'Analyse'}],
    enabled:[
      {name:'deploy-site',autoApprove:false,chatAutoApprove:null,effectiveAutoApprove:false,
        prefixes:[['list','--open']],exactArgs:[['status']]},
      {name:'check-logs',autoApprove:true,chatAutoApprove:false,effectiveAutoApprove:false},
    ],
    prefixesByChat:{main:{'deploy-site':[['preview']]},c1:{'deploy-site':[['run','release candidate']]}},
    exactArgsByChat:{c1:{'deploy-site':[[]]},main:{'deploy-site':[['test','--quiet']]}},
    chatOverrides:{c2:{'deploy-site':true},c1:{'check-logs':false}},
    available:[
      {name:'deploy-site',description:'Deploy',target:'controller',timeout:60,secrets:[],sandbox:true,network:true},
      {name:'check-logs',description:'Logs',target:'controller',timeout:30,secrets:[],sandbox:true,network:true},
    ],
    cronJobs:[],
    runs:[],
  },{id:'p1',name:'Werkstatt'},feed)

  const sections=feed.children[0].children.filter(n=>n.tag==='section')
  const [current,project,enabled]=sections
  const others=sections.at(-1)
  assert.equal(enabled.children[0].textContent,'Für dieses Projekt aktiviert (2)')
  assert.equal(current.children[0].textContent,'Nur für diesen Chat „Release“ (2)')
  assert.match(collectText(current.children[1]),/deploy-site Nur dieser Chat Präfix "run" "release candidate" Entziehen Ohne Argumente/)
  assert.match(collectText(current.children[2]),/check-logs Nur dieser Chat Mit Rückfrage/)
  assert.equal(project.children[0].textContent,'Projektweite Freigaben (2)')
  assert.match(collectText(project.children[1]),/deploy-site Projektstandard Präfix "list" "--open" Entziehen Exakt "status"/)
  assert.match(collectText(project.children[2]),/check-logs Projektstandard Alle Aufrufe ohne Rückfrage Entziehen Gilt nicht in „Release“/)
  assert.equal(others.children[0].textContent,'Regeln in anderen Chats (2)')
  assert.match(collectText(others.children[1]),/deploy-site Chat „Hauptchat“ Präfix "preview" Entziehen Exakt "test" "--quiet"/)
  assert.match(collectText(others.children[2]),/deploy-site Chat „Analyse“ Alle Aufrufe ohne Rückfrage Entziehen/)
  assert.doesNotMatch(collectText(enabled),/preview|Analyse|release candidate/)

  for(const section of [current,project,others]){
    for(const card of section.children.slice(1)){
      assert.equal(findButtons(card.children[0]).length,0)
      for(const line of card.children.slice(1).filter(node=>findButtons(node).length)){
        assert.match(line.className,/\bscript-grant-rule\b/)
        assert.match(line.className,/\bsecret-actions\b/)
        assert.equal(line.lastChild.textContent,'Entziehen')
      }
    }
    for(const button of findButtons(section))await button.onclick()
  }
  assert.deepEqual(JSON.parse(JSON.stringify(sent)),[
    {path:'/p1/scripts',body:{action:'remove_prefix',name:'deploy-site',prefix:['run','release candidate'],chatId:'c1'}},
    {path:'/p1/scripts',body:{action:'remove_exact',name:'deploy-site',prefix:[],chatId:'c1'}},
    {path:'/p1/scripts',body:{action:'remove_prefix',name:'deploy-site',prefix:['list','--open']}},
    {path:'/p1/scripts',body:{action:'remove_exact',name:'deploy-site',prefix:['status']}},
    {path:'/p1/scripts',body:{action:'enable',name:'check-logs',autoApprove:false}},
    {path:'/p1/scripts',body:{action:'remove_prefix',name:'deploy-site',prefix:['preview'],chatId:'main'}},
    {path:'/p1/scripts',body:{action:'remove_exact',name:'deploy-site',prefix:['test','--quiet'],chatId:'main'}},
    {path:'/p1/scripts',body:{action:'chat_approval',name:'deploy-site',chatId:'c2',autoApprove:null}},
  ])
  sent.length=0
  const vBtns=findButtons(feed)
  const allowChatBtn=vBtns.find(b=>b.textContent==='Für Chat ohne Rückfrage')
  const resetChatBtn=vBtns.find(b=>b.textContent==='Projekt-Standard nutzen')
  assert.ok(allowChatBtn)
  assert.ok(resetChatBtn)

  await allowChatBtn.onclick()
  await resetChatBtn.onclick()
  assert.deepEqual(JSON.parse(JSON.stringify(sent)),[
    {path:'/p1/scripts',body:{action:'chat_approval',chatId:'c1',name:'deploy-site',autoApprove:true}},
    {path:'/p1/scripts',body:{action:'chat_approval',chatId:'c1',name:'check-logs',autoApprove:null}},
  ])

  sent.length=0
  ctx.renderProjectScriptsView({
    supportsDuration:true,chatId:'c1',chats:[{id:'c1',name:'Release'}],
    enabled:[{name:'status',autoApprove:false,timedGrants:[
      {kind:'exact',args:[],chatId:'c1',expiresAt:Date.now()/1000+899}
    ]}],
    exactArgsByChat:{c1:{status:[[]]}},
    available:[{name:'status',target:'controller',timeout:30,secrets:[]}]
  },{id:'p1'},feed)
  assert.match(collectText(feed),/Ohne Argumente Noch 15 Min./)
  const action=label=>findButtons(feed).find(b=>b.textContent===label).onclick()
  await action('Übernehmen')
  await action('Entziehen')
  await action('Projektweit ohne Rückfrage')
  assert.deepEqual(JSON.parse(JSON.stringify(sent)),[
    {path:'/p1/scripts',body:{action:'set_duration',name:'status',kind:'exact',args:[],chatId:'c1',durationMinutes:60}},
    {path:'/p1/scripts',body:{action:'revoke_grant',name:'status',kind:'exact',args:[],chatId:'c1'}},
    {path:'/p1/scripts',body:{action:'enable',name:'status',autoApprove:true,durationMinutes:60}}
  ])
})

test('formatScriptPolicyParts summarizes sandbox mode, opt-ins, and cgroup resource limits',()=>{
  const ctx=vm.createContext({})
  vm.runInContext(part('function scriptSecretEnvName','function renderScriptCodePreview'),ctx)
  assert.deepEqual(
    Array.from(ctx.formatScriptPolicyParts({
      target:'controller',
      sandbox:true,
      network:false,
      nixDaemon:false,
      storePathCount:18,
      readPaths:['/run/ai-controller-deploy/status'],
      writePaths:[],
      memoryMax:'256M',
      cpuQuota:'50%',
      tasksMax:32,
    })),
    ['Sandbox (18 Store-Pfade)','Offline','Lesen: /run/ai-controller-deploy/status','RAM ≤ 256M','CPU ≤ 50%','Tasks ≤ 32']
  )
  assert.deepEqual(
    Array.from(ctx.formatScriptPolicyParts({
      target:'controller',
      sandbox:true,
      network:true,
      nixDaemon:true,
      writePaths:['/var/lib/ai-controller'],
      memoryMax:'2G',
    })),
    ['Sandbox (Nix-Daemon)','Schreiben: /var/lib/ai-controller','RAM ≤ 2G']
  )
  assert.deepEqual(
    Array.from(ctx.formatScriptPolicyParts({target:'controller',sandbox:false})),
    ['Ohne Sandbox']
  )
  assert.deepEqual(
    Array.from(ctx.formatScriptPolicyParts({target:'worker',memoryMax:'1G',cpuQuota:'100%',tasksMax:64})),
    ['RAM ≤ 1G','CPU ≤ 100%','Tasks ≤ 64']
  )
})

test('server settings edit and revoke individual grants in the owning project and reload the list',async()=>{
  const el=(tag,textContent='',className='')=>({
    tag,textContent,className,children:[],
    append(...nodes){this.children.push(...nodes)},
    replaceChildren(...nodes){this.children=nodes},
    setAttribute(){}
  })
  const find=(node,match)=>match(node)?node:node.children.map(n=>find(n,match)).find(Boolean)
  const lists={serverSecretsList:el('div'),serverScriptsList:el('div')}
  const sent=[]
  const ctx=vm.createContext({
    el,projects:[],$:id=>lists[id]||el('div'),config:{},lastView:'',refresh(){},formatBytes:()=>'',formatScriptPolicyParts:()=>[],
    request:async(path,body)=>{sent.push(body?[path,body]:[path]);return []},
  })
  vm.runInContext(part('function grantDuration','function renderProjectSecretsView'),ctx)
  vm.runInContext(part('let serverSecrets=','let serverCronData='),ctx)
  vm.runInContext(`
    serverSecrets=[{name:'token',readonly:true,grants:[{projectId:'web',projectName:'Website',chatId:'abc',chatName:'Release'}]}]
    serverScripts=[{name:'deploy',grants:[{projectId:'stage',projectName:'Staging',kind:'prefix',args:['preview']}]}]
    renderServerSecrets()
    renderServerScripts()
  `,ctx)
  for(const list of Object.values(lists)){
    const row=find(list,n=>n.className==='server-grant')
    find(row,n=>n.tag==='select').value='15'
    await find(row,n=>n.textContent==='Übernehmen').onclick()
    assert.equal(list.children[0].tag,'p')
    await find(row,n=>n.textContent==='Entziehen').onclick()
  }
  const secret={name:'token',chatId:'abc',scope:'chat'},script={name:'deploy',kind:'prefix',args:['preview']}
  assert.deepEqual(JSON.parse(JSON.stringify(sent)),[
    ['/web/secrets',{...secret,action:'set_duration',durationMinutes:15}],['/secrets'],
    ['/web/secrets',{...secret,action:'revoke'}],['/secrets'],
    ['/stage/scripts',{...script,action:'set_duration',durationMinutes:15}],['/scripts'],
    ['/stage/scripts',{...script,action:'revoke_grant'}],['/scripts'],
  ])
})
