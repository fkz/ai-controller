const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const source=require('node:fs').readFileSync(__dirname+'/ui/app.js','utf8')
const agentDisplayName=vm.runInNewContext(source.slice(source.indexOf('function agentDisplayName'),source.indexOf('function isDynamicCatalogAuth'))+'agentDisplayName')

test('drafts lead new chats, questions and unread results, active and idle chats',()=>{
  const drafts=new Map()
  const draftImages=new Map()
  const chatRow=vm.runInNewContext(
    source.slice(source.indexOf('function isUnread'),source.indexOf('function chatButton'))+
    'chatRow',{actions:new Map(),drafts,draftImages,steps:{sending:'sending'}})
  const p={id:'one'}, c={id:'main',completedAt:1,lastReplyAt:1,lastSeq:2}
  assert.equal(chatRow(p,{id:'empty',lastSeq:0}).rank,1)
  assert.equal(chatRow(p,{id:'empty',lastSeq:0}).label,'Neu')
  assert.equal(chatRow(p,{...c,progress:{}}).rank,3)
  assert.equal(chatRow(p,{...c,progress:{question:{}}}).rank,2)
  assert.equal(chatRow(p,c).rank,2)
  assert.equal(chatRow(p,c).label,'Ungelesen')
  const quotaErr=chatRow(p,{...c,quotaFailure:true,canQuotaResume:true})
  assert.equal(quotaErr.rank,2)
  assert.equal(quotaErr.label,'Nutzungslimit erreicht')
  assert.equal(quotaErr.attention,true)
  const waiting=chatRow(p,{...c,quotaResume:true,quotaResetAt:Date.now()/1000+3600})
  assert.ok(waiting.rank>3&&waiting.rank<4)
  assert.match(waiting.label,/Wartet auf Kontingent · ca. .* Uhr/)
  assert.equal(waiting.attention,false)
  const later={...c,savedForLater:true}
  assert.equal(chatRow(p,later).rank,4)
  assert.equal(chatRow(p,later).label,'Für später')
  assert.equal(chatRow(p,{...later,progress:{}}).rank,3)
  assert.equal(chatRow(p,{...later,progress:{question:{}}}).rank,2)
  c.readThrough=1
  assert.equal(chatRow(p,c).rank,5)
  assert.equal(chatRow(p,{...c,quotaFailure:true,canQuotaResume:true}).rank,5)
  assert.equal(chatRow(p,{...c,completedAt:2}).rank,2)

  // Whitespace-only draft does not promote a chat
  drafts.set('one/main','   \n  ')
  assert.equal(chatRow(p,c).rank,5)
  assert.equal(chatRow(p,c).draft,false)

  // Non-empty draft text puts any chat at the very top (rank 0)
  drafts.set('one/main','Bitte prüfen')
  assert.equal(chatRow(p,c).rank,0)
  assert.equal(chatRow(p,c).label,'Entwurf')
  assert.equal(chatRow(p,c).draft,true)
  assert.equal(chatRow(p,{...c,completedAt:2}).rank,0)
  assert.equal(chatRow(p,{...c,completedAt:2}).label,'Entwurf · Ungelesen')
  assert.equal(chatRow(p,{...c,completedAt:2}).attention,true)
  assert.equal(chatRow(p,{...c,progress:{question:{}}}).label,'Entwurf · Rückfrage offen')
  assert.equal(chatRow(p,{...c,archived:true}).rank,6)

  // Attached draft images also promote a chat to rank 0
  drafts.clear()
  draftImages.set('one/empty',[{id:'img1'}])
  assert.equal(chatRow(p,{id:'empty',lastSeq:0}).rank,0)
  assert.equal(chatRow(p,{id:'empty',lastSeq:0}).label,'Entwurf')
})

test('drafts first, then newly created chats, then latest replies within each priority',()=>{
  const compare=vm.runInNewContext(
    source.slice(source.indexOf('function compareChats'),source.indexOf('function latestReply'))+'compareChats')
  const rows=[
    {rank:5,c:{id:'old',lastReplyAt:6}},
    {rank:1,c:{id:'new1',lastReplyAt:null,createdAt:100}},
    {rank:2,c:{id:'att2',lastReplyAt:2}},
    {rank:5,c:{id:'idle',lastReplyAt:10}},
    {rank:0,draftAt:50,c:{id:'draft1',lastReplyAt:1}},
    {rank:1,c:{id:'new2',lastReplyAt:null,createdAt:200}},
    {rank:2,c:{id:'att5',lastReplyAt:5}},
    {rank:0,draftAt:80,c:{id:'draft2',lastReplyAt:1}},
    {rank:3,c:{id:'act9',lastReplyAt:9}},
    {rank:3,c:{id:'act8',lastReplyAt:8}}
  ]
  assert.deepEqual(
    rows.sort(compare).map(row=>row.c.id),
    ['draft2','draft1','new2','new1','att5','att2','act9','act8','idle','old']
  )
})

test('renderTree places drafts at the very top and newly started chats at the top in the status overview',()=>{
  const makeEl=(tag,text='',cls='')=>({
    tag,text,cls,hidden:false,disabled:false,dataset:{},attrs:{},children:[],
    append(...items){this.children.push(...items)},
    replaceChildren(...items){this.children=items},
    setAttribute(k,v){this.attrs[k]=v},
    querySelector(){return this.children.find(b=>b.attrs['aria-pressed']==='true')},
    focus(){},scrollIntoView(){}
  })
  const nodes={}
  const $=id=>nodes[id]??=makeEl('div')
  $('chatSearch').value=''
  $('showArchived').checked=false
  $('prompt').value=''
  const drafts=new Map(), draftUpdatedAt=new Map(), localCreatedAt=new Map(), actions=new Map(), expanded=new Set(['p1','p2'])
  const now=Math.floor(Date.now()/1000)
  const projects=[
    {id:'p1',name:'Alpha',status:'running',chats:[
      {id:'c_old',name:'Alt',agent:'codex',lastSeq:4,lastReplyAt:now-400,completedAt:now-400,readThrough:now-400},
      {id:'c_unread',name:'Offen',agent:'codex',lastSeq:2,lastReplyAt:now-300,completedAt:now-300,readThrough:null},
      {id:'c_new',name:'Neuer Chat',agent:'codex',lastSeq:0,lastReplyAt:null,createdAt:now-200},
      {id:'c_draft',name:'Mit Entwurf',agent:'codex',lastSeq:2,lastReplyAt:now-450,completedAt:now-450,readThrough:now-450}
    ]},
    {id:'p2',name:'Beta',status:'off',chats:[
      {id:'b_main',name:'Hauptchat',agent:'antigravity',lastSeq:2,lastReplyAt:now-100,completedAt:now-100,readThrough:now-100}
    ]}
  ]
  drafts.set('p1/c_draft','Fertige Nachricht')
  draftUpdatedAt.set('p1/c_draft',now-150)
  let current='p2', activeCid='b_main'
  const ctx=vm.createContext({
    $,el:makeEl,agentDisplayName,projects,actions,drafts,draftUpdatedAt,localCreatedAt,expanded,
    steps:{sending:'sending'},
    get current(){return current},
    chatId:()=>activeCid,
    select(pid,cid){current=pid;activeCid=cid},
    newChat(){},
    stamp(node,time){node.append(makeEl('time','t:'+time))}
  })
  const slice=source.slice(source.indexOf('let projectFilter=null'),source.indexOf('const DEFAULT_PLACEHOLDER'))
  vm.runInContext(slice,ctx)

  ctx.renderTree()
  const summaryButtons=$('summary').children
  assert.deepEqual(summaryButtons.map(b=>b.text),[
    '1 · Entwürfe','1 · Neu','1 · Aufmerksamkeit'
  ])
  assert.equal(summaryButtons[0].cls,'draft')
  assert.equal(summaryButtons[2].cls,'waiting')
  const sections=$('list').children
  const open=sections[0].children
  assert.equal(open[1].text,'3')
  assert.equal(open[2].children[0].text,'Mit Entwurf')
  assert.equal(open[2].children[1].text,'Alpha · Codex')
  const fresh=open[3]
  assert.equal(fresh.children[0].children[0].text,'Neuer Chat')
  assert.equal(fresh.children[1].text,'Entfernen')
  let archived
  ctx.toggleArchive=(project,chat)=>{archived=[project,chat.id]}
  fresh.children[1].onclick()
  assert.deepEqual(archived,['p1','c_new'])
  assert.equal(open[4].children[0].text,'Offen')
  assert.equal($('allProjects').attrs['aria-pressed'],'true')
  assert.equal($('activeProjects').children.length,1)
  assert.equal($('moreProjects').textContent,'+1')
  const readSection=()=>$('list').children.at(-1).children
  const panel=()=>readSection()[1]
  assert.equal(readSection()[0].text,'Gelesene Chats')
  assert.equal(readSection()[0].children[0].text,'2')
  assert.equal(panel().hidden,true)
  readSection()[0].onclick()
  assert.deepEqual(panel().children.slice(1).map(btn=>btn.children[0].text),['Hauptchat','Alt'])
  panel().children[0].children[1].onclick()
  assert.equal(panel().children[1].children[0].children.at(-1).text,'VM aktiv')
  assert.equal(panel().children[2].children[0].text,'Alt')
  panel().children[1].children[0].onclick()
  assert.equal(panel().children[2].cls,'project-row')

  // Filter changes close the read list. Single-project views don't nest project groups.
  $('activeProjects').children[0].onclick()
  assert.equal($('filterName').textContent,'Alpha')
  assert.equal($('filterMeta').textContent,'4 Chats')
  assert.equal(panel().hidden,true)
  assert.equal(readSection()[0].children[0].text,'1')
  readSection()[0].onclick()
  assert.equal(panel().children[0].children[0].text,'Alt')
  assert.equal(panel().children[0].children[1].text,'Codex')
  const dialog=$('projectInfo')
  dialog.showModal=()=>{dialog.open=true}
  $('projectDetails').onclick()
  assert.equal($('infoName').textContent,'Alpha')
  assert.equal($('infoVm').textContent,'VM aktiv')
  assert.equal($('infoChats').children.length,4)
  dialog.open=false

  $('projectPicker').close=()=>{}
  $('projectOptions').children[1].onclick()
  assert.equal($('filterName').textContent,'Beta')
  assert.equal($('filterStatus').children[1],'VM aus')
  assert.equal($('list').children[0].cls,'project-empty')
  assert.equal(panel().hidden,true)
  $('chatSearch').value='alt'
  ctx.renderTree()
  assert.equal($('list').children[0].text,'Keine Chats gefunden.')
  $('allProjects').onclick()
  assert.equal(panel().hidden,false)
  assert.equal(panel().children[0].children[0].text,'Alt')
  $('chatSearch').value=''
  ctx.renderTree()
  assert.equal(panel().hidden,true)

  assert.deepEqual(summaryButtons.map(b=>b.children[0]?.text),['1 × Alpha','1 × Alpha','1 × Alpha'])
  projects[1].chats.push({id:'question',progress:{question:true}},{id:'reply',completedAt:now})
  ctx.renderTree()
  assert.equal($('summary').children[2].children[0].text,'2 × Beta · 1 × Alpha')
  projects[1].chats.splice(1)

  // When no drafts and no empty chats exist, Entwürfe and Neu sections are omitted.
  drafts.clear()
  projects[0].chats=projects[0].chats.filter(c=>c.id!=='c_new')
  ctx.renderTree()
  assert.deepEqual($('summary').children.map(b=>b.text),[
    '1 · Aufmerksamkeit'
  ])
  const clicks=[]
  for(const id of ['newProject','newVoiceChat']){
    $(id).querySelector=()=>({cloneNode:()=>makeEl('svg')})
    $(id).click=()=>clicks.push(id)
  }
  projects[0].chats=projects[0].chats.filter(c=>c.id!=='c_unread')
  ctx.renderTree()
  assert.equal($('summary').hidden,true)
  const [start,read]=$('list').children
  assert.equal(start.children[1].text,'Alles erledigt')
  for(const button of start.children.at(-1).children)button.onclick()
  assert.deepEqual(clicks,['newVoiceChat','newProject'])
  assert.equal(read.children[0].children[0].text,'3')
  read.children[0].onclick()
  assert.equal(read.children[1].hidden,false)
  $('newVoiceChat').hidden=true
  ctx.renderTree()
  assert.equal($('list').children[0].children.at(-1).children.length,1)
  $('chatSearch').value='alt'
  ctx.renderTree()
  assert.equal($('list').children.some(c=>c.cls==='idle-start'),false)
})

test('chatButton puts agent name and reply time in one muted meta line',()=>{
  const el=(tag,text,cls='')=>({
    tag,text,cls,dataset:{},children:[],attrs:{},
    append(...items){this.children.push(...items)},
    setAttribute(k,v){this.attrs[k]=v}
  })
  const context={
    current:'one',chatId:()=>'main',agentDisplayName,el,select(){},
    stamp(node,time){
      const label=el('time','t:'+time)
      label.dataset.seconds=time
      node.append(label)
    }
  }
  const chatButton=vm.runInNewContext(
    source.slice(source.indexOf('function chatButton'),source.indexOf('function renderTree'))+
    'chatButton',context)

  const withTime=chatButton({p:{id:'one',name:'Proj'},c:{id:'main',name:'Hauptchat',agent:'antigravity',lastReplyAt:123},rank:2,label:'Ungelesen',attention:true})
  assert.equal(withTime.children.length,3)
  const meta=withTime.children[1]
  assert.equal(meta.cls,'meta')
  assert.equal(meta.text,'Antigravity')
  assert.equal(meta.children[0],' · ')
  assert.equal(meta.children[1].tag,'time')
  assert.equal(meta.children[1].dataset.seconds,123)
  assert.equal(withTime.children[2].text,'Ungelesen')
  assert.equal(withTime.children[2].cls,'waiting')

  const withoutTime=chatButton({p:{id:'one',name:'Proj'},c:{id:'other',name:'Neu',agent:'codex',lastReplyAt:null},rank:2,label:''})
  assert.equal(withoutTime.children.length,2)
  assert.equal(withoutTime.children[1].cls,'meta')
  assert.equal(withoutTime.children[1].text,'Codex')
  assert.deepEqual(withoutTime.children[1].children,[])
})

test('search filters chat and project names and respects archive visibility',()=>{
  const visible=vm.runInNewContext(source.slice(source.indexOf('function visibleProjects'),source.indexOf('function renderTree'))+'visibleProjects')
  const projects=[{name:'Berlin',chats:[{name:'Reise'},{name:'Hotel',archived:true}]}]
  assert.equal(visible(projects,'hotel',false).length,0)
  assert.equal(visible(projects,'hotel',true)[0].chats[0].name,'Hotel')
  assert.equal(visible(projects,'berlin',false)[0].chats.length,1)
  assert.equal(visible(projects,'reise',true)[0].chats.length,1)
  assert.equal(visible(projects,'',true)[0].chats.length,2)
})

test('chat actions follow the read button or move next to edit',()=>{
  const header={}
  const bar={append(node){node.parentNode=this}}
  const buttons={parentNode:bar}
  const control=()=>({setAttribute(){},querySelector(){return {}}})
  const nodes={replyStatus:bar,chatActions:buttons,quotaNotice:control(),quotaTitle:control(),quotaForecast:control(),quotaResume:control(),saveLater:control(),archiveChat:control(),
    archiveArrow:control(),editChat:{after(node){node.parentNode=header}}}
  const render=vm.runInNewContext(
    source.slice(source.indexOf('function isUnread'),source.indexOf('function chatRow'))+
    source.slice(source.indexOf('function renderChatActions'),source.indexOf('function render(){'))+
    'renderChatActions',{$:id=>nodes[id]})
  render({completedAt:1,readThrough:1},false)
  assert.equal(bar.hidden,true)
  assert.equal(buttons.parentNode,header)
  render({completedAt:2,readThrough:1},false)
  assert.equal(bar.hidden,false)
  assert.equal(buttons.parentNode,bar)
  render({completedAt:2,savedForLater:true},false)
  assert.equal(nodes.saveLater.title,'Vormerkung aufheben')
  assert.equal(buttons.parentNode,bar)
  render({archived:true},false)
  assert.equal(buttons.parentNode,header)
  assert.equal(nodes.archiveChat.title,'Wiederherstellen')
  assert.equal(nodes.quotaNotice.hidden,true)
  render({lastSeq:3,canQuotaResume:true},false)
  assert.equal(nodes.quotaNotice.hidden,false)
  assert.equal(nodes.quotaResume.textContent,'Automatisch fortsetzen')
  render({lastSeq:3,completedAt:2,canQuotaResume:true,quotaResume:true},false)
  assert.equal(nodes.quotaResume.textContent,'Abbrechen')
  assert.match(nodes.quotaForecast.textContent,/15 Minuten/)
  assert.equal(bar.hidden,true)
  assert.equal(buttons.parentNode,header)
  render({lastSeq:3,canQuotaResume:true,quotaResume:true},false)
  assert.equal(nodes.saveLater.hidden,true)
  render(null,true)
  assert.ok(buttons.hidden&&bar.hidden)
})

test('newChat creates and opens a chat directly without a dialog while rename keeps its dialog',async()=>{
  const html=require('node:fs').readFileSync(__dirname+'/ui/index.html','utf8')
  const ids=[...html.matchAll(/\bid="([^"]+)"/g)].map(m=>m[1])
  assert.equal(new Set(ids).size,ids.length)
  assert.ok(!html.includes('id="newChatDialog"')&&!html.includes('id="chatMethod"'))
  assert.ok(html.includes('id="chatDialog"')&&html.includes('id="cancelChat"'))
  const methodHtml=html.slice(html.indexOf('<select id="method"'),html.indexOf('</select>',html.indexOf('<select id="method"')))
  assert.ok(methodHtml.includes('value="chatgpt"')&&methodHtml.includes('value="google"'))
  assert.ok(!methodHtml.includes('value="api-key"')&&!methodHtml.includes('value="gemini-api-key"'))

  const fields={}
  const $=id=>fields[id]??={
    options:[],replaceChildren(){},select(){},focus(){this.focused=true},
    showModal(){this.open=true},close(){this.open=false}
  }
  const block=source.slice(source.indexOf('let chatProject'),source.indexOf('function select('))
  const calls=[], selected=[]
  const projects=[{id:'p1',auth:'chatgpt',chats:[{id:'main',name:'Hauptchat'}]}]
  const context=vm.createContext({
    $,Option:function(t,v){return {text:t,value:v}},
    projects,current:'p1',chatId:()=>'main',selectedChat:()=>projects[0].chats[0],
    innerWidth:900,
    defaultAuthFor:p=>p.auth,
    request:async(path,body)=>{
      calls.push({path,body})
      return {id:'c2',name:'Neuer Chat',auth:body.auth,agent:'codex',lastSeq:0,canChangeAuth:true}
    },
    select(pid,cid){selected.push([pid,cid])},render(){},alert(){}
  })
  const newChat=vm.runInNewContext(block+'newChat',context)
  await newChat('p1')
  assert.equal(calls.length,1)
  assert.equal(calls[0].path,'/p1/chats')
  assert.equal(calls[0].body.auth,'chatgpt')
  assert.equal(projects[0].chats.length,2)
  assert.deepEqual(selected,[['p1','c2']])
  assert.equal($('prompt').focused,true)

  $('editChat').onclick()
  assert.equal($('chatDialog').open,true)
  $('cancelChat').onclick()
  assert.equal($('chatDialog').open,false)
})

test('available auth methods filter selectors and empty chat picker switches agent before first message',async()=>{
  const makeEl=(tag,text='',cls='')=>{
    const node={
      tag,text,cls,hidden:false,disabled:false,dataset:{},attrs:{},children:[],
      append(...items){this.children.push(...items)},
      replaceChildren(...items){this.children=items},
      setAttribute(k,v){this.attrs[k]=v},
      querySelector(sel){
        const name=sel.startsWith('.')?sel.slice(1):sel
        const walk=n=>{
          for(const c of n.children||[]){
            if(c&&typeof c==='object'){
              if((c.cls||'').split(/\s+/).includes(name))return c
              const found=walk(c)
              if(found)return found
            }
          }
          return null
        }
        return walk(this)
      }
    }
    return node
  }
  const methodSelect={
    value:'',options:[],
    replaceChildren(...items){
      this.options=items
      if(!items.some(o=>o.value===this.value))this.value=items[0]?.value??''
    }
  }
  const fields={method:methodSelect}
  const $=id=>fields[id]??={value:'',options:[],replaceChildren(){},showModal(){},close(){}}
  const projects=[{
    id:'p1',name:'Demo',auth:'chatgpt',agent:'codex',
    chats:[{id:'c1',name:'Neuer Chat',auth:'chatgpt',agent:'codex',lastSeq:0,canChangeAuth:true,models:[],efforts:{}}]
  }]
  const reqs=[], agyLoads=[]
  let renders=0
  const choices=new Map([['p1/c1',{model:'gpt-5.4',effort:'high'}]])
  const modeChoices=new Map([['p1/c1','default']])
  const authSlice=source.slice(source.indexOf('const AUTH_OPTIONS='),source.indexOf('let seq = 0'))
  const chatSlice=source.slice(source.indexOf('let chatProject'),source.indexOf('function select('))
  const pickerSlice=source.slice(source.indexOf('function updateEmptyAuthPicker'),source.indexOf('function empty('))
  const ctx=vm.createContext({
    $,el:makeEl,Option:function(t,v){return {text:t,value:v}},
    projects,actions:new Map(),choices,modeChoices,config:{url:'https://srv'},
    current:'p1',chatId:()=>'c1',draftKey:()=>'p1/c1',
    project:()=>projects[0],selectedChat:()=>projects[0].chats[0],
    loadAntigravityModels:auth=>agyLoads.push(auth),
    request:async(path,body)=>{
      reqs.push({path,body})
      return {id:'c1',name:'Neuer Chat',auth:body.auth,agent:body.auth==='google'?'antigravity':'codex',models:['gemini-4-neon'],efforts:{'gemini-4-neon':['low','high']},lastSeq:0,canChangeAuth:true}
    },
    select(){},render(){renders++},alert(m){throw new Error(m)},refreshList(){}
  })
  vm.runInContext(authSlice+chatSlice+pickerSlice,ctx)

  // Default: only subscriptions are shown in project method select and empty chat picker.
  ctx.syncProjectAuthOptions()
  assert.deepEqual(methodSelect.options.map(o=>o.value),['chatgpt','google','mistral'])

  const emptyNode=makeEl('div','','empty')
  ctx.attachEmptyAuthPicker(emptyNode,projects[0])
  const section=emptyNode.querySelector('.chat-auth-section')
  const picker=emptyNode.querySelector('.chat-auth-picker')
  assert.equal(section.hidden,false)
  assert.deepEqual(picker.children.map(b=>b.children[0].text),['Codex','Antigravity','Mistral Vibe'])
  assert.equal(picker.children[0].attrs['aria-pressed'],'true')
  assert.equal(picker.children[1].attrs['aria-pressed'],'false')
  assert.equal(picker.children[2].attrs['aria-pressed'],'false')

  // Clicking Antigravity switches agent optimistically, clears model/mode choices, loads models, and persists.
  await picker.children[1].onclick()
  assert.equal(reqs.length,1)
  assert.equal(reqs[0].path,'/p1/chats')
  assert.equal(reqs[0].body.chatId,'c1')
  assert.equal(reqs[0].body.auth,'google')
  assert.equal(projects[0].chats[0].auth,'google')
  assert.equal(projects[0].chats[0].agent,'antigravity')
  assert.deepEqual(projects[0].chats[0].models,['gemini-4-neon'])
  assert.equal(choices.size,0)
  assert.equal(modeChoices.size,0)
  assert.deepEqual(agyLoads,['google'])
  assert.ok(renders>=2)

  // Server advertising an API key adds it dynamically to project select, composer select, and empty chat picker.
  const chatAuthSelect={
    value:'',options:[],dataset:{},hidden:false,disabled:false,
    replaceChildren(...items){
      this.options=items
      if(!items.some(o=>o.value===this.value))this.value=items[0]?.value??''
    }
  }
  fields.chatAuth=chatAuthSelect
  ctx.renderChatAuth(projects[0],projects[0].chats[0],false)
  assert.deepEqual(chatAuthSelect.options.map(o=>o.text),['Codex','Antigravity','Mistral Vibe'])
  assert.equal(chatAuthSelect.value,'google')
  assert.equal(chatAuthSelect.disabled,false)

  ctx.setAvailableAuths(['chatgpt','api-key','google'])
  assert.deepEqual(methodSelect.options.map(o=>o.value),['chatgpt','api-key','google'])
  ctx.updateEmptyAuthPicker(emptyNode,projects[0],projects[0].chats[0],false)
  assert.equal(picker.children.length,3)
  assert.equal(picker.children[2].attrs['aria-pressed'],'true')
  ctx.renderChatAuth(projects[0],projects[0].chats[0],false)
  assert.deepEqual(chatAuthSelect.options.map(o=>o.text),['Codex · ChatGPT-Abo','Codex · OpenAI-API-Key','Antigravity'])

  // Started chats can still switch agent in composer when idle, but disable while busy.
  projects[0].chats[0].lastSeq=10
  projects[0].chats[0].canChangeAuth=true
  ctx.renderChatAuth(projects[0],projects[0].chats[0],false)
  assert.equal(chatAuthSelect.disabled,false)
  ctx.renderChatAuth(projects[0],projects[0].chats[0],true)
  assert.equal(chatAuthSelect.disabled,true)
  projects[0].chats[0].canChangeAuth=false
  ctx.updateEmptyAuthPicker(emptyNode,projects[0],projects[0].chats[0],false)
  assert.equal(section.hidden,true)
})

test('overview header houses icon actions and toggles collapsible search panel',()=>{
  const html=require('node:fs').readFileSync(__dirname+'/ui/index.html','utf8')
  const head=html.slice(html.indexOf('<div class="aside-head">'),html.indexOf('<div id="searchPanel"'))
  for(const id of ['newProject','newVoiceChat','toggleSearch','settings']){
    assert.ok(head.includes('id="'+id+'"'),id+' should be in aside-head')
  }
  assert.doesNotMatch(head,/class="brand"|class="logo"|id="limits"|id="cronJobsBtn"/)
  assert.match(head,/>Neuer Chat<\/span>/)
  assert.match(html,/id="cronSettingsTab"/)
  assert.match(html,/<nav id="list"><\/nav>\s*<button id="limits".*aria-controls="limitsDialog"/)
  const panel=html.slice(html.indexOf('<div id="searchPanel" hidden>'),html.indexOf('<div id="summary"'))
  assert.ok(panel.includes('id="chatSearch"')&&panel.includes('id="showOlder"')&&panel.includes('id="showArchived"'))

  let renders=0, focused=null
  const makeNode=id=>{
    const classes=new Set()
    return {
      id,hidden:id==='searchPanel',value:'',checked:false,attrs:{},
      classList:{
        toggle(name,force){if(force)classes.add(name);else classes.delete(name)},
        contains(name){return classes.has(name)}
      },
      setAttribute(k,v){this.attrs[k]=v},
      focus(){focused=id}
    }
  }
  const fields={}
  const $=id=>fields[id]??=makeNode(id)
  const block=source.slice(source.indexOf('let projectFilter=null'),source.indexOf("$('archiveChat').onclick"))
  vm.runInNewContext(block,{$,renderTree(){renders++}})

  assert.equal($('searchPanel').hidden,true)
  $('toggleSearch').onclick()
  assert.equal($('searchPanel').hidden,false)
  assert.equal($('toggleSearch').attrs['aria-expanded'],'true')
  assert.equal(focused,'chatSearch')

  $('chatSearch').value='steer'
  $('chatSearch').oninput()
  assert.equal($('toggleSearch').classList.contains('filtered'),true)
  assert.equal(renders,1)

  // First Escape clears text while keeping panel open
  $('chatSearch').onkeydown({key:'Escape'})
  assert.equal($('chatSearch').value,'')
  assert.equal($('searchPanel').hidden,false)
  assert.equal($('toggleSearch').classList.contains('filtered'),false)
  assert.equal(renders,2)

  // Second Escape collapses search panel and returns focus to toggle button
  $('chatSearch').onkeydown({key:'Escape'})
  assert.equal($('searchPanel').hidden,true)
  assert.equal($('toggleSearch').attrs['aria-expanded'],'false')
  assert.equal(focused,'toggleSearch')

  // Active archived filter keeps indicator visible even when panel is collapsed
  $('toggleSearch').onclick()
  $('showArchived').checked=true
  $('showArchived').onchange()
  assert.equal($('toggleSearch').classList.contains('filtered'),true)
  $('toggleSearch').onclick()
  assert.equal($('searchPanel').hidden,true)
  assert.equal($('toggleSearch').classList.contains('filtered'),true)

  // Active showOlder filter also keeps indicator visible even when panel is collapsed
  $('showArchived').checked=false
  $('showOlder').checked=true
  $('showOlder').onchange()
  assert.equal($('toggleSearch').classList.contains('filtered'),true)
  $('showOlder').checked=false
  $('showOlder').onchange()
  assert.equal($('toggleSearch').classList.contains('filtered'),false)
})

test('read chats older than 1 day are hidden by default, kept when important or searching, and toggleable',()=>{
  const makeEl=(tag,text='',cls='')=>{
    const classes=new Set(cls?cls.split(/\s+/):[])
    return {
      tag,text,cls,hidden:false,disabled:false,checked:false,value:'',dataset:{},attrs:{},children:[],
      classList:{
        toggle(name,force){if(force)classes.add(name);else classes.delete(name)},
        contains(name){return classes.has(name)}
      },
      append(...items){this.children.push(...items)},
      replaceChildren(...items){this.children=items},
      setAttribute(k,v){this.attrs[k]=v}
    }
  }
  const nodes={}
  const $=id=>nodes[id]??=makeEl('div')
  const drafts=new Map(), draftUpdatedAt=new Map(), draftImages=new Map(), localCreatedAt=new Map()
  const actions=new Map(), expanded=new Set(['p1','p2','p3'])
  const now=Math.floor(Date.now()/1000)
  const day=86400
  const projects=[
    {id:'p1',name:'Alpha',status:'running',createdAt:now-10*day,chats:[
      {id:'recent_read',name:'Heute gelesen',agent:'codex',lastSeq:2,lastReplyAt:now-3600,completedAt:now-3600,readThrough:now-3600},
      {id:'old_read_1',name:'Vor 2 Tagen gelesen',agent:'codex',lastSeq:2,lastReplyAt:now-2*day,completedAt:now-2*day,readThrough:now-2*day},
      {id:'old_read_2',name:'Vor 5 Tagen gelesen',agent:'codex',lastSeq:2,lastReplyAt:now-5*day,completedAt:now-5*day,readThrough:now-5*day},
      {id:'old_unread',name:'Alt ungelesen',agent:'codex',lastSeq:2,lastReplyAt:now-3*day,completedAt:now-3*day,readThrough:null},
      {id:'old_later',name:'Alt für später',agent:'codex',lastSeq:2,lastReplyAt:now-4*day,completedAt:now-4*day,readThrough:now-4*day,savedForLater:true},
      {id:'old_draft',name:'Alt mit Entwurf',agent:'codex',lastSeq:2,lastReplyAt:now-4*day,completedAt:now-4*day,readThrough:now-4*day},
      {id:'old_active',name:'Alt aktiv',agent:'codex',lastSeq:2,lastReplyAt:now-4*day,completedAt:now-4*day,readThrough:now-4*day,progress:{step:'thinking'}},
      {id:'old_new',name:'Alt leer',agent:'codex',lastSeq:0,lastReplyAt:null,createdAt:now-4*day},
      {id:'old_archived',name:'Alt archiviert',agent:'codex',lastSeq:2,lastReplyAt:now-4*day,completedAt:now-4*day,readThrough:now-4*day,archived:true}
    ]},
    {id:'p2',name:'Beta',status:'off',createdAt:now-20*day,chats:[
      {id:'b_old',name:'Beta alt',agent:'antigravity',lastSeq:2,lastReplyAt:now-2*day,completedAt:now-2*day,readThrough:now-2*day}
    ]},
    {id:'p3',name:'Gamma',status:'off',createdAt:now-8*day,chats:[
      {id:'g_older',name:'Gamma älter',agent:'antigravity',lastSeq:2,lastReplyAt:now-6*day,completedAt:now-6*day,readThrough:now-6*day}
    ]}
  ]
  drafts.set('p1/old_draft','Noch nicht gesendet')
  draftUpdatedAt.set('p1/old_draft',now-50)

  const ctx=vm.createContext({
    $,el:makeEl,agentDisplayName,projects,actions,drafts,draftUpdatedAt,draftImages,localCreatedAt,expanded,
    steps:{sending:'sending',thinking:'Agent denkt nach'},
    current:null,chatId:()=>'main',select(){},newChat(){},
    stamp(node,time){node.append(makeEl('time','t:'+time))}
  })
  const slice=source.slice(source.indexOf('let projectFilter=null'),source.indexOf('const DEFAULT_PLACEHOLDER'))
  vm.runInContext(slice,ctx)

  // Unit checks on isOldReadChat
  assert.equal(ctx.isOldReadChat(projects[0],projects[0].chats[0],now),false)
  assert.equal(ctx.isOldReadChat(projects[0],projects[0].chats[1],now),true)
  assert.equal(ctx.isOldReadChat(projects[0],projects[0].chats[3],now),false) // unread
  assert.equal(ctx.isOldReadChat(projects[0],projects[0].chats[4],now),false) // savedForLater
  assert.equal(ctx.isOldReadChat(projects[0],projects[0].chats[5],now),false) // draft
  assert.equal(ctx.isOldReadChat(projects[0],projects[0].chats[6],now),false) // active
  assert.equal(ctx.isOldReadChat(projects[0],projects[0].chats[7],now),false) // empty new chat
  assert.equal(ctx.isOldReadChat(projects[0],projects[0].chats[8],now),false) // archived handled separately
  assert.equal(ctx.isOldReadChat(projects[0],{id:'notime',lastSeq:2},now),false) // missing timestamp not hidden

  // Searching finds older non-archived chats even when showOlder is unchecked, while still hiding archived chats.
  const searchOlder=ctx.visibleProjects(projects,'vor 2 tagen',false,null,false,now)
  assert.equal(searchOlder.length,1)
  assert.deepEqual(searchOlder[0].chats.map(c=>c.id),['old_read_1'])
  const searchArchived=ctx.visibleProjects(projects,'alt archiviert',false,null,false,now)
  assert.equal(searchArchived.length,0)

  // The read section stays expanded when older chats are requested.
  vm.runInContext('renderTree()',ctx)
  assert.ok(!$('summary').children.some(b=>b.text.endsWith('Gelesene Chats')))
  const more=()=>$('list').children.at(-1).children
  const [toggle,content]=more()
  assert.equal(toggle.text,'Gelesene Chats')
  assert.equal(toggle.children[0].text,'1')
  assert.equal(toggle.attrs['aria-expanded'],'false')
  assert.equal(content.children.length,0)
  toggle.onclick()
  assert.equal(content.hidden,false)
  const statusToggle=content.children.at(-1)
  assert.equal(statusToggle.text,'4 ältere Chats anzeigen')
  statusToggle.onclick()
  assert.equal(more()[0].children[0].text,'5')
  assert.equal(more()[0].attrs['aria-expanded'],'true')
  const statusHide=more()[1].children.at(-1)
  more()[0].onclick()
  assert.equal(more()[1].hidden,true)
  assert.equal(statusHide.text,'Ältere Chats ausblenden')
})

test('regenerate title icon sits next to editChat, calls /title and updates chat name',async()=>{
  const html=require('node:fs').readFileSync(__dirname+'/ui/index.html','utf8')
  const editIdx=html.indexOf('id="editChat"')
  const regenIdx=html.indexOf('id="regenTitle"')
  assert.ok(editIdx>0&&regenIdx>editIdx,'regenTitle should sit right next to editChat')
  assert.ok(html.slice(regenIdx,regenIdx+240).includes('<svg'))

  // renderChatActions inserts chatActions after regenTitle when present.
  const header={}
  const bar={append(node){node.parentNode=this}}
  const buttons={parentNode:bar}
  const control=()=>({setAttribute(){},querySelector(){return {}}})
  let afterTarget=null
  const nodes={replyStatus:bar,chatActions:buttons,quotaNotice:control(),quotaTitle:control(),quotaForecast:control(),quotaResume:control(),saveLater:control(),archiveChat:control(),
    archiveArrow:control(),
    editChat:{after(node){afterTarget='editChat';node.parentNode=header}},
    regenTitle:{after(node){afterTarget='regenTitle';node.parentNode=header}}}
  const renderActions=vm.runInNewContext(
    source.slice(source.indexOf('function isUnread'),source.indexOf('function chatRow'))+
    source.slice(source.indexOf('function renderChatActions'),source.indexOf('function render(){'))+
    'renderChatActions',{$:id=>nodes[id]})
  renderActions({completedAt:1,readThrough:1},false)
  assert.equal(afterTarget,'regenTitle')

  // Clicking regenTitle sends POST /p1/title, guards duplicate clicks, and updates name.
  const fields={}
  const $=id=>fields[id]??={
    options:[],replaceChildren(){},select(){},
    showModal(){this.open=true},close(){this.open=false}
  }
  const projects=[{id:'p1',auth:'chatgpt',chats:[{id:'c2',name:'Alter Titel'}]}]
  let resolveReq, reqCalls=[], renders=0, alerts=[]
  const block=source.slice(source.indexOf('let chatProject'),source.indexOf('function select('))
  const context=vm.createContext({
    $,Option:function(t,v){return {text:t,value:v}},
    projects,current:'p1',chatId:()=>'c2',selectedChat:()=>projects[0].chats[0],
    config:{url:'https://srv'},
    request:(path,body)=>{
      reqCalls.push({path,body})
      return new Promise(r=>{resolveReq=r})
    },
    select(){},render(){renders++},alert(msg){alerts.push(msg)}
  })
  vm.runInContext(block,context)

  const firstClick=$('regenTitle').onclick()
  // Second click while in-flight is ignored.
  await $('regenTitle').onclick()
  assert.equal(reqCalls.length,1)
  assert.equal(reqCalls[0].path,'/p1/title')
  assert.equal(reqCalls[0].body.chatId,'c2')
  assert.equal(renders,1)

  resolveReq({id:'c2',name:'Neuer generierter Titel'})
  await firstClick
  assert.equal(projects[0].chats[0].name,'Neuer generierter Titel')
  assert.equal(renders,2)
  assert.deepEqual(alerts,[])
})

test('message search matches chat bodies, renders highlighted snippets and handles debounce',async()=>{
  const el=(tag,text,cls='')=>({
    tag,text,cls,dataset:{},children:[],attrs:{},
    append(...items){this.children.push(...items)},
    setAttribute(k,v){this.attrs[k]=v}
  })
  const searchInput={value:''}
  const calls=[]
  let renders=0
  const timers=[]
  const context=vm.createContext({
    $:id=>id==='chatSearch'?searchInput:{},
    current:'p1',chatId:()=>'main',agentDisplayName,el,select(){},
    stamp(node,time){node.append(el('time','t:'+time))},
    config:{url:'https://srv'},
    renderTree(){renders++},
    setTimeout(fn){const id=timers.length+1;timers.push({id,fn,cleared:false});return id},
    clearTimeout(id){const t=timers.find(x=>x.id===id);if(t)t.cleared=true},
    request:async path=>{
      calls.push(path)
      return {
        query:'postgresql',
        matches:[{projectId:'p1',chatId:'c2',count:3,snippet:'…über PostgreSQL-Backups…',role:'agent',time:100}]
      }
    }
  })
  const slice=source.slice(source.indexOf('function chatButton'),source.indexOf('function renderTree'))
  vm.runInContext(slice,context)

  // visibleProjects includes message matches even when title doesn't match, still filtering archived.
  const projects=[
    {id:'p1',name:'Backend',chats:[{id:'main',name:'Hauptchat'},{id:'c2',name:'Wartung'},{id:'c3',name:'Alt',archived:true}]}
  ]
  const matches=new Map([['p1/c2',{snippet:'…PostgreSQL…',count:3}],['p1/c3',{snippet:'…PostgreSQL…',count:1}]])
  const withoutArchived=context.visibleProjects(projects,'postgresql',false,matches)
  assert.deepEqual(withoutArchived[0].chats.map(c=>c.id),['c2'])
  const withArchived=context.visibleProjects(projects,'postgresql',true,matches)
  assert.deepEqual(withArchived[0].chats.map(c=>c.id),['c2','c3'])

  // chatButton renders count badge and <mark> highlight for matched snippet.
  const btn=context.chatButton(
    {p:projects[0],c:projects[0].chats[1],rank:3,label:''},
    {count:3,snippet:'…über PostgreSQL-Backups…'},
    'postgresql'
  )
  const snippetNode=btn.children.find(ch=>ch.cls==='search-snippet')
  assert.ok(snippetNode)
  assert.equal(snippetNode.children[0].cls,'search-count')
  assert.equal(snippetNode.children[0].text,'3×')
  const mark=snippetNode.children.find(ch=>ch&&ch.tag==='mark')
  assert.ok(mark)
  assert.equal(mark.text,'PostgreSQL')

  // scheduleMessageSearch debounces, queries /search?q=..., and populates matches.
  searchInput.value='PostgreSQL'
  context.scheduleMessageSearch()
  assert.equal(calls.length,0)
  assert.equal(timers.length,1)
  await timers[0].fn()
  assert.deepEqual(calls,['/search?q=PostgreSQL'])
  assert.ok(renders>=2)

  // Clearing input resets message search results.
  searchInput.value=''
  context.scheduleMessageSearch()
  assert.equal(calls.length,1)
})

test('setup progress steps expose fine-grained labels for NixOS worker startup',()=>{
  const steps=vm.runInNewContext(
    source.slice(source.indexOf('const steps='),source.indexOf('function tick'))+'steps'
  )
  for(const key of ['restore','start','bootstrap','installer','image','boot','setup','system','snapshot','unpack','secrets','connect']){
    assert.equal(typeof steps[key],'string',key)
    assert.ok(steps[key].length>0,key)
  }
})

test('renderProgressStep appends human-readable progress detail after step label',()=>{
  const el=(tag,text,cls='')=>({tag,text,cls})
  const ctx=vm.createContext({el,setInterval(){}})
  vm.runInContext(
    source.slice(source.indexOf('const steps='),source.indexOf('async function loadModels')),
    ctx
  )
  const makeNode=()=>({
    textContent:'',title:'',children:[],
    replaceChildren(...items){this.children=items;this.textContent=items.map(i=>typeof i==='string'?i:i.text).join('')}
  })
  const node=makeNode()
  ctx.renderProgressStep(node,{step:'thinking',detail:'Inspecting repository structure'})
  assert.equal(node.textContent,'Agent denkt nach · Inspecting repository structure')
  assert.equal(node.title,'Agent denkt nach · Inspecting repository structure')
  assert.equal(node.children.length,2)
  assert.equal(node.children[0],'Agent denkt nach')
  assert.equal(node.children[1].cls,'step-detail')
  assert.equal(node.children[1].text,' · Inspecting repository structure')

  // Without detail, only the base step label is rendered.
  const plain=makeNode()
  ctx.renderProgressStep(plain,{step:'tool'})
  assert.equal(plain.textContent,'Agent führt ein Werkzeug aus')
  assert.equal(plain.title,'Agent führt ein Werkzeug aus')

  // Open questions/permissions suppress stale progress detail.
  const waiting=makeNode()
  ctx.renderProgressStep(waiting,{step:'review',detail:'Run command: git push',question:{permission:true}})
  assert.equal(waiting.textContent,'Freigabe offen')
  assert.equal(waiting.title,'Freigabe offen')
})

test('renderProgressSteps renders live update_steps checklist and preserves collapse state per chat',()=>{
  const makeEl=(tag,text='',cls='')=>({
    tag,text,cls,hidden:false,open:false,title:'',dataset:{},style:{},attrs:{},children:[],
    append(...items){this.children.push(...items)},
    replaceChildren(...items){this.children=items},
    setAttribute(k,v){this.attrs[k]=v}
  })
  const ctx=vm.createContext({el:makeEl,setInterval(){}})
  vm.runInContext(
    source.slice(source.indexOf('const steps='),source.indexOf('async function loadModels')),
    ctx
  )
  const host=makeEl('div')
  host.hidden=true

  // Empty/missing steps hide the checklist container.
  ctx.renderProgressSteps(host,{step:'working'},'p1/main')
  assert.equal(host.hidden,true)
  assert.equal(host.children.length,0)

  // Live steps render an expanded checklist with progress counter, bar and status rows.
  const steps=[
    {title:'Inspect codebase',status:'done'},
    {title:'Integrate update_steps',status:'in_progress'},
    {title:'Run tests',status:'pending'},
    {title:'Skip optional check',status:'skipped'},
  ]
  ctx.renderProgressSteps(host,{step:'tool',detail:'Run pytest',steps},'p1/main')
  assert.equal(host.hidden,false)
  assert.equal(host.children.length,1)
  const details=host.children[0]
  assert.equal(details.tag,'details')
  assert.equal(details.cls,'progress-steps')
  assert.equal(details.open,true)
  const summary=details.children[0]
  assert.equal(summary.children[0].text,'Schritte')
  assert.equal(summary.children[1].text,'1/4')
  assert.equal(summary.children[2].children[0].style.width,'50%')
  assert.equal(summary.children[3].text,' · Integrate update_steps')
  const list=details.children[1]
  assert.equal(list.tag,'ol')
  assert.equal(list.children.length,4)
  assert.equal(list.children[0].cls,'progress-step is-done')
  assert.equal(list.children[0].children[0].text,'✓')
  assert.equal(list.children[1].cls,'progress-step is-active')
  assert.equal(list.children[1].children[0].text,'●')
  assert.equal(list.children[2].cls,'progress-step is-pending')
  assert.equal(list.children[3].cls,'progress-step is-skipped')

  // User collapsing the checklist is preserved across subsequent updates for the same chat.
  details.open=false
  details.ontoggle()
  const updated=[
    {title:'Inspect codebase',status:'done'},
    {title:'Integrate update_steps',status:'done'},
    {title:'Run tests',status:'in_progress'},
    {title:'Skip optional check',status:'skipped'},
  ]
  ctx.renderProgressSteps(host,{step:'working',steps:updated},'p1/main')
  assert.equal(host.children[0].open,false)
  assert.equal(host.children[0].children[0].children[1].text,'2/4')
  assert.equal(host.children[0].children[0].children[3].text,' · Run tests')

  // Open question hides the checklist until answered.
  ctx.renderProgressSteps(host,{step:'review',steps:updated,question:{permission:true}},'p1/main')
  assert.equal(host.hidden,true)
  assert.equal(host.children.length,0)
})

test('shutdown displays server elapsed time and only shows measured verification percentages',()=>{
  let now=1000
  const render=vm.runInNewContext(source.slice(source.indexOf('function shutdownClock'),source.indexOf('function renderTree'))+'renderShutdown',{
    performance:{now:()=>now},
    el:(tag,text)=>({tag,text,dataset:{},setAttribute(){},append(...nodes){this.nodes=nodes}})
  })
  const container={replaceChildren(...nodes){this.nodes=nodes}}
  const p={name:'Server',shutdown:{elapsed:857,step:'upload',percent:null}}
  render(container,[p])
  assert.equal(container.nodes[0].nodes[0].textContent,'14:17')
  assert.equal(container.nodes[0].nodes[3].value,undefined)
  now+=2000
  Object.assign(p.shutdown,{step:'verify',percent:42})
  render(container,[p])
  const [clock,,label,bar]=container.nodes[0].nodes
  assert.equal(clock.textContent,'14:19')
  assert.match(label.text,/geprüft · 42 %/)
  assert.equal(bar.value,42)
  render(container,[])
  assert.equal(container.hidden,true)
})

test('unsent quick new chats appear as Entwurf or Neu in renderTree, filter by project and search, and discard cleanly',()=>{
  const makeEl=(tag,text='',cls='')=>({
    tag,text,cls,hidden:false,disabled:false,dataset:{},attrs:{},children:[],
    append(...items){this.children.push(...items)},
    replaceChildren(...items){this.children=items},
    setAttribute(k,v){this.attrs[k]=v},
    querySelector(){return this.children.find(b=>b.attrs['aria-pressed']==='true')},
    focus(){},scrollIntoView(){}
  })
  const nodes={}
  const $=id=>nodes[id]??=makeEl('div')
  $('chatSearch').value=''
  $('showArchived').checked=false
  $('prompt').value=''
  const now=Math.floor(Date.now()/1000)
  const drafts=new Map([['__new__/draft-1','NixOS Config prüfen']])
  const draftUpdatedAt=new Map([['__new__/draft-1',now-10]])
  const draftImages=new Map([['__new__/draft-1',[{id:'img1'}]]])
  const localCreatedAt=new Map(), actions=new Map(), expanded=new Set()
  const projects=[
    {id:'p1',name:'Web',status:'off',chats:[
      {id:'main',name:'Hauptchat',agent:'codex',lastSeq:2,lastReplyAt:now-200,completedAt:now-200,readThrough:now-200}
    ]},
    {id:'p2',name:'Infra',status:'running',chats:[
      {id:'main',name:'Hauptchat',agent:'antigravity',lastSeq:2,lastReplyAt:now-150,completedAt:now-150,readThrough:now-150}
    ]}
  ]
  const draft1={
    id:'draft-1',key:'__new__/draft-1',projectId:'p2',auth:'google',model:'gemini-4-neon',effort:'high',
    permissionMode:'auto',routing:false,problem:'',createdAt:now-40,
    defaults:{projectId:'auto',auth:'chatgpt',model:'',effort:'',permissionMode:'auto'}
  }
  const draft2={
    id:'draft-2',key:'__new__/draft-2',projectId:'auto',auth:'chatgpt',model:'gpt-5.4',effort:'',
    permissionMode:'auto',routing:false,problem:'',createdAt:now-30,
    defaults:{projectId:'auto',auth:'chatgpt',model:'',effort:'',permissionMode:'auto'}
  }
  const draftEmpty={
    id:'draft-3',key:'__new__/draft-3',projectId:'auto',auth:'chatgpt',model:'',effort:'',
    permissionMode:'auto',routing:false,problem:'',createdAt:now-20,
    defaults:{projectId:'auto',auth:'chatgpt',model:'',effort:'',permissionMode:'auto'}
  }
  const opened=[], discarded=[]
  const ctx=vm.createContext({
    $,el:makeEl,agentDisplayName,projects,actions,drafts,draftUpdatedAt,draftImages,localCreatedAt,expanded,
    AUTH_BY_VALUE:{
      chatgpt:{value:'chatgpt',agent:'codex'},
      google:{value:'google',agent:'antigravity'}
    },
    steps:{sending:'sending'},
    current:null,
    composingNewChat:false,
    quickNewChat:draft1,
    quickNewChats:[draft1,draft2,draftEmpty],
    chatId:()=>'main',
    draftKey:()=>ctx.composingNewChat?(ctx.quickNewChat?.key||'__new__'):ctx.current+'/main',
    select(){},
    newChat(){},
    openQuickNewChat(opts){opened.push(opts)},
    discardQuickNewChat(id){discarded.push(id)},
    stamp(node,time){node.append(makeEl('time','t:'+time))}
  })
  const slice=source.slice(source.indexOf('let projectFilter=null'),source.indexOf('const DEFAULT_PLACEHOLDER'))
  vm.runInContext(slice,ctx)

  // Inactive untouched draft-3 is omitted; draft-1 shows as Entwurf and draft-2 (customized model) as Neu.
  ctx.renderTree()
  const openSection=$('list').children[0]
  assert.equal(openSection.children[0].text,'Offene Chats')
  assert.equal(openSection.children[1].text,'2')
  const row1=openSection.children[2]
  assert.equal(row1.cls,'fresh-chat')
  assert.equal(row1.children[0].children[0].text,'NixOS Config prüfen')
  assert.equal(row1.children[0].children[1].text,'Infra · Antigravity · gemini-4-neon · 1 Bild')
  assert.equal(row1.children[0].children[2].text,'Entwurf')
  assert.equal(row1.children[0].children[2].cls,'draft')
  assert.equal(row1.children[1].text,'Entfernen')

  const row2=openSection.children[3]
  assert.equal(row2.cls,'fresh-chat')
  assert.equal(row2.children[0].children[0].text,'Neuer Chat')
  assert.equal(row2.children[0].children[1].text,'Projekt automatisch · Codex · gpt-5.4')
  assert.equal(row2.children[0].children[2].text,'Neu')

  // Clicking opens the specific draft; Entfernen discards it.
  row1.children[0].onclick()
  row2.children[1].onclick()
  assert.deepEqual(structuredClone(opened),[{draftId:'draft-1'}])
  assert.deepEqual(discarded,['draft-2'])

  // While actively composing untouched draft-3, it appears as selected Neu in the sidebar.
  ctx.composingNewChat=true
  ctx.quickNewChat=draftEmpty
  ctx.renderTree()
  const openWhileComposing=$('list').children[0]
  assert.equal(openWhileComposing.children[1].text,'3')
  const activeEmptyRow=openWhileComposing.children[3]
  assert.equal(activeEmptyRow.children[0].cls,'active')
  assert.equal(activeEmptyRow.children[0].attrs['aria-current'],'true')
  ctx.composingNewChat=false

  // Project filter Infra keeps draft-1 (targets Infra) and hides auto draft-2.
  $('activeProjects').children[0].onclick()
  const filteredOpen=$('list').children[0]
  assert.equal(filteredOpen.children[1].text,'1')
  assert.equal(filteredOpen.children[2].children[0].children[0].text,'NixOS Config prüfen')
  assert.equal(filteredOpen.children[2].children[0].children[1].text,'Antigravity · gemini-4-neon · 1 Bild')

  // Search matches quick draft body text even when no server chat matches.
  $('allProjects').onclick()
  $('chatSearch').value='nixos config'
  ctx.renderTree()
  const searchOpen=$('list').children[0]
  assert.equal(searchOpen.children[1].text,'1')
  assert.equal(searchOpen.children[2].children[0].children[0].text,'NixOS Config prüfen')
})
