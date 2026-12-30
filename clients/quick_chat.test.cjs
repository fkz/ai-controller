const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')

const html=fs.readFileSync(__dirname+'/ui/index.html','utf8')
const source=fs.readFileSync(__dirname+'/ui/app.js','utf8')

function makeNode(tag='div',text='',cls=''){
  const classes=new Set(cls?cls.split(/\s+/).filter(Boolean):[])
  return {
    tag,textContent:text,className:cls,hidden:false,disabled:false,open:false,
    value:'',checked:false,dataset:{},attrs:{},children:[],options:[],
    classList:{
      add(...xs){for(const x of xs)classes.add(x)},
      remove(...xs){for(const x of xs)classes.delete(x)},
      toggle(x,force){if(force===undefined){if(classes.has(x))classes.delete(x);else classes.add(x)}else if(force)classes.add(x);else classes.delete(x)},
      contains(x){return classes.has(x)}
    },
    append(...items){
      for(const it of items){
        this.children.push(it)
        if(this.tag==='select'&&it&&'value' in it){
          this.options.push(it)
          if(this.options.length===1&&!this.value)this.value=it.value
        }
      }
    },
    replaceChildren(...items){
      this.children=[]
      this.options=[]
      this.append(...items)
    },
    setAttribute(k,v){this.attrs[k]=v},
    getAttribute(k){return this.attrs[k]},
    querySelector(sel){
      if(sel==='.new-chat-card')return this.children.find(c=>c?.classList?.contains?.('new-chat-card'))||null
      return null
    },
    querySelectorAll(){return []},
    showModal(){this.open=true},
    close(){this.open=false},
    focus(){this._focused=true},
    click(){if(typeof this.onclick==='function')return this.onclick()}
  }
}

test('markup includes voice new-chat button, moveChat button, move dialog and defaults settings panel',()=>{
  const head=html.slice(html.indexOf('<div class="aside-head">'),html.indexOf('<div id="searchPanel"'))
  assert.ok(head.includes('id="newProject"'))
  assert.ok(head.includes('id="newVoiceChat"'))
  assert.ok(html.includes('id="moveChat"'))
  assert.ok(html.includes('id="moveChatDialog"'))
  assert.ok(html.includes('id="moveTargetProject"'))
  assert.ok(html.includes('id="moveRerunPrompt"'))
  assert.ok(html.includes('id="defaultsTab"'))
  assert.ok(html.includes('id="defaultsSettings"'))
  assert.ok(html.includes('id="defaultChatAuth"'))
  assert.ok(html.includes('id="defaultChatModel"'))
  assert.ok(html.includes('id="routerAuth"'))
  assert.ok(html.includes('id="routerModel"'))
  assert.ok(html.includes('id="routerAutoSummary"'))
  assert.ok(html.includes('id="projectDesc"'))
})

test('historyNodes renders projectMove divider cleanly',()=>{
  const ctx={
    el:(tag,text='',cls='')=>makeNode(tag,text,cls),
    document:{createElement:tag=>makeNode(tag)},
    setInterval(){},
    renderMessage(){},
    attachChatImage(){},
    openTool:new Set(),
    toolText:v=>String(v??''),
    forkIcon:()=>null
  }
  vm.runInNewContext(
    source.slice(source.indexOf('function messageTime'),source.indexOf('function show(data')),
    ctx
  )
  const nodes=ctx.historyNodes(
    [
      {seq:1,time:100,event:{role:'user',text:'Hallo'}},
      {seq:2,time:101,event:{projectMove:{fromProjectId:'a',fromProjectName:'Alpha',toProjectId:'b',toProjectName:'Beta'}}}
    ],
    makeNode('div')
  )
  const divider=nodes.find(n=>n.className==='project-move-divider')
  assert.ok(divider,'expected project-move-divider node')
  assert.equal(divider.children[0].textContent,'Verschoben von „Alpha“ nach „Beta“')
})

test('quick new chat routes automatically, starts voice dictation, and respects managedProjects',async()=>{
  const nodes={}
  const $=id=>nodes[id]??=makeNode(
    ['chatAuth','model','effort','permissionMode','method','moveTargetProject','defaultChatAuth','defaultChatModel','defaultChatEffort','routerAuth','routerModel'].includes(id)?'select':'div'
  )
  $('permissionMode').options=[{text:'Auto (mit Prüfung)',value:'auto'}]
  let dictated=0
  $('dictate').onclick=()=>{dictated++}
  const reqs=[], selected=[], sentActions=[]
  const projects=[
    {id:'p1',name:'Web',description:'Frontend',auth:'chatgpt',chats:[{id:'main',name:'Hauptchat'}]},
    {id:'p2',name:'Infra',description:'NixOS Server',auth:'google',chats:[{id:'main',name:'Hauptchat'}]}
  ]
  const block=source.slice(
    source.indexOf("$('newProject').onclick="),
    source.indexOf('async function action(')
  )
  const context=vm.createContext({
    $,
    Option:function(text,value){return {text,value}},
    el:(tag,text='',cls='')=>makeNode(tag,text,cls),
    document:{
      body:{classList:{remove(){},toggle(){}}},
      createTextNode:t=>({textContent:t})
    },
    innerWidth:1024,
    config:{url:'https://srv'},
    projects,actions:new Map(),listRequest:null,
    current:'p1',
    composingNewChat:false,
    managedProjects:true,
    files:false,usage:false,secretsTab:false,scriptsTab:false,
    newChatSettings:{defaultAuth:'chatgpt',defaultModel:'gpt-5.4',defaultEffort:'high',routerAuth:'google',routerModel:'gemini-4-hydrogen'},
    resolvedRouter:null,
    quickNewChat:{projectId:'auto',auth:null,model:'',effort:'',permissionMode:'auto',routing:false,problem:''},
    availableAuths:['chatgpt','google'],
    AUTH_BY_VALUE:{
      chatgpt:{value:'chatgpt',agent:'codex',label:'Codex · ChatGPT-Abo',title:'Codex'},
      google:{value:'google',agent:'antigravity',label:'Antigravity · Google-Abo',title:'Antigravity'}
    },
    authOptionsFor:()=>[
      {value:'chatgpt',agent:'codex',label:'Codex · ChatGPT-Abo',title:'Codex'},
      {value:'google',agent:'antigravity',label:'Antigravity · Google-Abo',title:'Antigravity'}
    ],
    shortAuthLabel:o=>o.title,
    authLabel:v=>v,
    defaultAuthFor:p=>p.auth,
    effortNames:{low:'Niedrig',medium:'Mittel',high:'Hoch'},
    models:['gpt-5.4'],
    catalog:{'gpt-5.4':['low','medium','high']},
    agyCatalogs:{google:{'gemini-4-hydrogen':['low']}},
    agyModelRequests:new Map(),
    account:{state:'connected'},
    googleState:'connected',
    drafts:new Map(),
    draftImages:new Map(),
    localCreatedAt:new Map(),
    choices:new Map(),
    modeChoices:new Map(),
    recentRouteNotices:new Map(),
    historyCache:{reset(){}},
    window:{},
    chatId:()=>'main',
    draftKey:()=>context.composingNewChat?'__new__':context.current+'/main',
    project:()=>projects.find(p=>p.id===context.current),
    selectedChat:()=>projects.find(p=>p.id===context.current)?.chats[0],
    setDraft(k,v){if(v)context.drafts.set(k,v);else context.drafts.delete(k)},
    setDraftImages(k,v){if(v.length)context.draftImages.set(k,v);else context.draftImages.delete(k)},
    renderChatActions(){},
    renderModels(){},
    renderProgressStep(){},
    updateTurnActions(){},
    syncProjectAuthOptions(){},
    loadModels(){},
    loadAntigravityModels(){},
    googleAccount:async()=>{},
    manageLogin(){},
    refreshList(){},
    alert(){},
    select(pid,cid){context.composingNewChat=false;context.current=pid;selected.push([pid,cid])},
    render(){if(context.composingNewChat)context.renderQuickNewChat()},
    action:async(method,body,attached,options)=>{sentActions.push({method,body,attached,options})},
    request:async(path,body)=>{
      reqs.push({path,body})
      if(path==='/route')return {projectId:'p2',projectName:'Infra',auth:'chatgpt',model:'gpt-5.4',effort:'high',reason:'NixOS passt'}
      if(path==='/p2/chats')return {id:'c-new',name:'Neuer Chat',auth:body.auth,model:body.model,effort:body.effort,createdAt:10,lastSeq:0}
      if(path==='/p2/move')return {ok:true,projectId:'p1',chatId:'c-new',chat:{id:'c-new',name:'Neuer Chat',auth:'chatgpt',lastSeq:2},lastUserPrompt:'Deploy aktualisieren'}
      if(path==='/settings')return {
        newChat:body?.newChat||context.newChatSettings,
        managedProjects:true,
        resolvedRouter:{
          auto:{auth:'google',model:'gemini-4-hydrogen',effort:'low'},
          byAuth:{google:{model:'gemini-4-hydrogen',effort:'low'},chatgpt:{model:'gpt-5.4-mini',effort:'low'}}
        }
      }
      return {}
    }
  })
  vm.runInContext(block,context)

  // Opening Quick New Chat with voice starts dictation immediately and hides project creation when managed.
  context.openQuickNewChat({voice:true})
  assert.equal(context.composingNewChat,true)
  assert.equal(dictated,1)
  assert.equal(context.quickNewChat.projectId,'auto')
  assert.equal(context.quickNewChat.auth,'chatgpt')
  assert.equal(context.quickNewChat.model,'gpt-5.4')
  const card=$('feed').children[0]
  assert.ok(!card.children.some(c=>c.className==='new-chat-extra-actions'),'managed projects must not show new-project button')

  // Submitting routes via /route, creates chat in p2, records route notice, selects it, and sends prompt.
  await context.submitQuickNewChat('Deploy aktualisieren',[])
  assert.equal(reqs[0].path,'/route')
  assert.equal(reqs[1].path,'/p2/chats')
  assert.deepEqual(structuredClone(reqs[1].body),{auth:'chatgpt',model:'gpt-5.4',effort:'high'})
  assert.deepEqual(structuredClone(selected),[['p2','c-new']])
  assert.equal(sentActions.length,1)
  assert.equal(sentActions[0].body.prompt,'Deploy aktualisieren')
  assert.equal(sentActions[0].options.quickStart,true)
  assert.equal(context.recentRouteNotices.get('p2/c-new').reason,'NixOS passt')

  // Moving chat to p1 with rerun checked calls /p2/move and re-runs lastUserPrompt.
  context.current='p2'
  context.selectedChat=()=>projects[1].chats.find(c=>c.id==='c-new')
  projects[1].chats.find(c=>c.id==='c-new').lastSeq=2
  context.openMoveChatDialog()
  assert.equal($('moveChatDialog').open,true)
  assert.equal($('moveRerunWrap').hidden,false)
  $('moveTargetProject').value='p1'
  $('moveRerunPrompt').checked=true
  await $('moveChatForm').onsubmit({preventDefault(){}})
  assert.ok(reqs.some(r=>r.path==='/p2/move'&&r.body.targetProjectId==='p1'))
  assert.equal(sentActions.length,2)
  assert.equal(sentActions[1].body.prompt,'Deploy aktualisieren')

  // Settings form loads and saves both default chat model and router model, and shows concrete auto model.
  await context.loadNewChatSettings()
  assert.equal($('defaultChatAuth').value,'chatgpt')
  assert.equal($('defaultChatModel').value,'gpt-5.4')
  assert.equal($('routerAuth').value,'google')
  assert.equal($('routerModel').value,'gemini-4-hydrogen')
  assert.equal($('routerAutoSummary').hidden,true)
  $('routerAuth').value=''
  $('routerAuth').onchange()
  assert.equal($('routerModel').disabled,true)
  assert.equal($('routerModel').options[0].text,'Automatisch je Zugang')
  assert.equal($('shareChatContextRow').hidden,true)
  assert.equal($('routerAutoSummary').hidden,false)
  assert.ok($('routerAutoSummary').textContent.includes('gemini-4-hydrogen'))
  assert.ok($('routerAutoSummary').textContent.includes('Niedrig'))
  $('routerAuth').value='google'
  $('routerAuth').onchange()
  assert.equal($('routerAutoSummary').hidden,false)
  assert.ok($('routerAutoSummary').textContent.includes('gemini-4-hydrogen'))
  $('routerModel').value='gemini-4-hydrogen'
  $('routerModel').onchange()
  assert.equal($('routerAutoSummary').hidden,true)
  assert.equal($('shareChatContextRow').hidden,false)
  assert.equal($('shareChatContext').checked,false)
  $('shareChatContext').checked=true
  $('defaultChatAuth').value='auto'
  $('defaultChatAuth').onchange()
  assert.equal($('defaultChatModel').disabled,true)
  await $('newChatSettingsForm').onsubmit({preventDefault(){}})
  const savedReq=reqs.filter(r=>r.path==='/settings'&&r.body).at(-1)
  assert.equal(savedReq.body.newChat.defaultAuth,'auto')
  assert.equal(savedReq.body.newChat.routerModel,'gemini-4-hydrogen')
  assert.equal(savedReq.body.newChat.shareChatContext,true)
  $('routerAuth').value='chatgpt'
  $('routerAuth').onchange()
  assert.equal($('shareChatContext').checked,false)
  assert.ok($('routerAutoSummary').textContent.includes('gpt-5.4-mini'))

  // An early catalog response must not mask the server's saved choice or sharing state.
  context.loadModels=()=>context.renderNewChatSettings()
  await context.loadNewChatSettings()
  assert.equal($('routerAuth').value,'google')
  assert.equal($('routerModel').value,'gemini-4-hydrogen')
  assert.equal($('shareChatContext').checked,true)
})

for(const phase of ['upload','boot','working','failed move during upload']){
  test('redirect first prompt and images during '+phase,async()=>{
    const uploading=phase.endsWith('upload'), failMove=phase.startsWith('failed')
    const nodes={}, requests=[], uploads=[]
    const $=id=>nodes[id]??=makeNode(id==='moveTargetProject'?'select':'div')
    const projects=[
      {id:'wrong',name:'Signal',chats:[{id:'c',name:'Neuer Chat',lastSeq:phase==='working'?2:0}]},
      {id:'right',name:'Controller',chats:[]}
    ]
    let pid='wrong',cid='c',seq=0,release
    const blocked=new Promise(resolve=>{release=resolve})
    const context=vm.createContext({
      $,projects,config:{},actions:new Map(),drafts:new Map(),draftImages:new Map(),restored:new Map(),
      choices:new Map(),modeChoices:new Map(),recentRouteNotices:new Map(),listRequest:{},historyCache:null,
      Option:function(text,value){return {text,value}},
      el:makeNode,render(){},renderMessage(){},stamp(){},refresh(){},setTimeout(){},
      crypto:{getRandomValues:a=>a.fill(++seq)},
      project:()=>projects.find(p=>p.id===pid),
      selectedChat:()=>context.project().chats.find(c=>c.id===cid),
      chatId:()=>cid,draftKey:()=>pid+'/'+cid,
      select(p,c){pid=p;cid=c;$('prompt').value=context.drafts.get(context.draftKey())||''},
      setDraft(k,v){if(v)context.drafts.set(k,v);else context.drafts.delete(k)},
      setDraftImages(k,v){if(v.length)context.draftImages.set(k,v);else context.draftImages.delete(k)},
      async uploadDraftImages(p,images){
        uploads.push([p,images[0].id])
        if(p==='wrong'&&uploading)await blocked
        return [p+'-image']
      },
      async request(path,body){
        requests.push({path,body})
        if(path==='/wrong/chat')await blocked
        if(path==='/wrong/move'){
          if(failMove)throw Error('Zielprojekt nicht verfügbar')
          return {chatId:'new',chat:{id:'new'},lastUserPrompt:null}
        }
        return {}
      }
    })
    vm.runInContext(source.slice(source.indexOf('let moveSource='),source.indexOf('function settingsModelsFor'))+
      source.slice(source.indexOf('async function action('),source.indexOf("$('toggle').onclick=")),context)
    const prompt=phase==='upload'?'':'Fix'
    const first=context.action('chat',{prompt,model:'model',auth:'google',permissionMode:'auto',effort:'low'},
      [{id:'local'}],{quickStart:true})
    await new Promise(setImmediate)
    const original=context.actions.get('wrong/c')
    if(!uploading)context.selectedChat().progress={step:phase}
    context.setDraft('wrong/c','Entwurf')
    context.openMoveChatDialog()
    assert.match($('moveChatHint').textContent,/gestoppt/)
    assert.equal($('moveRerunWrap').hidden,true)
    await $('moveChatForm').onsubmit({preventDefault(){}})
    release()
    await first
    if(failMove){
      assert.equal($('moveChatDialog').open,true)
      assert.equal($('confirmMoveChat').disabled,false)
      assert.equal($('moveChatError').textContent,'Zielprojekt nicht verfügbar')
      assert.equal(context.draftKey(),'wrong/c')
      assert.deepEqual(requests.map(r=>r.path),['/wrong/move','/wrong/chat'])
      assert.equal(requests[1].body.prompt,prompt)
      assert.equal(requests[1].body.images[0],'wrong-image')
      return
    }
    assert.equal($('moveChatDialog').open,false)
    assert.equal(context.draftKey(),'right/new')
    assert.equal($('prompt').value,'Entwurf')
    assert.equal(requests.find(r=>r.path==='/wrong/move').body.interruptRequestId,original.requestId)
    assert.equal(requests.filter(r=>r.path==='/wrong/chat').length,phase==='upload'?0:1)
    assert.deepEqual(uploads,[['wrong','local'],['right','local']])
    const sent=requests.filter(r=>r.path==='/right/chat')
    assert.equal(sent.length,1)
    assert.notEqual(sent[0].body.requestId,original.requestId)
    assert.deepEqual(structuredClone(sent[0].body),{chatId:'new',prompt,auth:'google',effort:'low',
      permissionMode:'auto',model:'model',supportsQuestions:true,images:['right-image'],requestId:sent[0].body.requestId})
  })
}
