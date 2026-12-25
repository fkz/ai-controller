const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const source=require('node:fs').readFileSync(__dirname+'/ui/app.js','utf8')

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
  const later={...c,savedForLater:true}
  assert.equal(chatRow(p,later).rank,4)
  assert.equal(chatRow(p,later).label,'Für später')
  assert.equal(chatRow(p,{...later,progress:{}}).rank,3)
  assert.equal(chatRow(p,{...later,progress:{question:{}}}).rank,2)
  c.readThrough=1
  assert.equal(chatRow(p,c).rank,5)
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

test('renderTree places drafts at the very top and newly started chats at the top in project and status views',()=>{
  const makeEl=(tag,text='',cls='')=>({
    tag,text,cls,hidden:false,disabled:false,dataset:{},attrs:{},children:[],
    append(...items){this.children.push(...items)},
    replaceChildren(...items){this.children=items},
    setAttribute(k,v){this.attrs[k]=v}
  })
  const nodes={}
  const $=id=>nodes[id]??=makeEl('div')
  $('chatSearch').value=''
  $('showArchived').checked=false
  $('prompt').value=''
  const drafts=new Map(), draftUpdatedAt=new Map(), localCreatedAt=new Map(), actions=new Map(), expanded=new Set(['p1','p2'])
  const projects=[
    {id:'p1',name:'Alpha',status:'running',chats:[
      {id:'c_old',name:'Alt',agent:'codex',lastSeq:4,lastReplyAt:100,completedAt:100,readThrough:100},
      {id:'c_unread',name:'Offen',agent:'codex',lastSeq:2,lastReplyAt:200,completedAt:200,readThrough:null},
      {id:'c_new',name:'Neuer Chat',agent:'codex',lastSeq:0,lastReplyAt:null,createdAt:300},
      {id:'c_draft',name:'Mit Entwurf',agent:'codex',lastSeq:2,lastReplyAt:50,completedAt:50,readThrough:50}
    ]},
    {id:'p2',name:'Beta',status:'off',chats:[
      {id:'b_main',name:'Hauptchat',agent:'antigravity',lastSeq:2,lastReplyAt:500,completedAt:500,readThrough:500}
    ]}
  ]
  drafts.set('p1/c_draft','Fertige Nachricht')
  draftUpdatedAt.set('p1/c_draft',400)
  let current='p2', activeCid='b_main'
  const ctx=vm.createContext({
    $,el:makeEl,projects,actions,drafts,draftUpdatedAt,localCreatedAt,expanded,
    steps:{sending:'sending'},
    get current(){return current},
    chatId:()=>activeCid,
    select(pid,cid){current=pid;activeCid=cid},
    newChat(){},
    stamp(node,time){node.append(makeEl('time','t:'+time))}
  })
  const slice=source.slice(source.indexOf('let byStatus=false'),source.indexOf('const DEFAULT_PLACEHOLDER'))
  vm.runInContext(slice,ctx)

  // Project view: project with draft leads even if another project has a newer reply.
  ctx.renderTree()
  const projGroups=$('list').children
  assert.equal(projGroups.length,2)
  const firstProjHeader=projGroups[0].children[0].children[0]
  assert.equal(firstProjHeader.children[2].text,'Alpha')
  assert.ok(firstProjHeader.children.some(ch=>ch.text==='1 Entwurf'&&ch.cls==='draft'))
  assert.ok(firstProjHeader.children.some(ch=>ch.text==='1 offen'&&ch.cls==='waiting'))

  const alphaChats=projGroups[0].children[1].children.slice(0,-1).map(btn=>btn.children[0].text)
  assert.deepEqual(alphaChats,['Mit Entwurf','Neuer Chat','Offen','Alt'])

  // Typing live into the currently selected chat promotes it (and its project) immediately.
  $('prompt').value='Direkt getippt'
  draftUpdatedAt.set('p2/b_main',900)
  ctx.renderTree()
  assert.equal($('list').children[0].children[0].children[0].children[2].text,'Beta')

  // Status view: Entwürfe first, then Neu, then Aufmerksamkeit (with .waiting), then Aktiv/Für später/Weitere.
  $('prompt').value=''
  draftUpdatedAt.delete('p2/b_main')
  vm.runInContext('byStatus=true;renderTree()',ctx)
  const summaryButtons=$('summary').children
  assert.deepEqual(summaryButtons.map(b=>b.text),[
    '1 · Entwürfe','1 · Neu','1 · Aufmerksamkeit','0 · Aktiv','0 · Für später','2 · Weitere'
  ])
  assert.equal(summaryButtons[0].cls,'draft')
  assert.equal(summaryButtons[2].cls,'waiting')
  const sections=$('list').children
  assert.equal(sections[0].children[1].children[0].text,'Alpha · Mit Entwurf')
  assert.equal(sections[1].children[1].children[0].text,'Alpha · Neuer Chat')
  assert.equal(sections[2].children[1].children[0].text,'Alpha · Offen')

  // When no drafts and no empty chats exist, Entwürfe and Neu sections are omitted.
  drafts.clear()
  projects[0].chats=projects[0].chats.filter(c=>c.id!=='c_new')
  ctx.renderTree()
  assert.deepEqual($('summary').children.map(b=>b.text),[
    '1 · Aufmerksamkeit','0 · Aktiv','0 · Für später','3 · Weitere'
  ])
})

test('chatButton puts agent name and reply time in one muted meta line',()=>{
  const el=(tag,text,cls='')=>({
    tag,text,cls,dataset:{},children:[],attrs:{},
    append(...items){this.children.push(...items)},
    setAttribute(k,v){this.attrs[k]=v}
  })
  const context={
    current:'one',chatId:()=>'main',byStatus:false,el,select(){},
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
  const nodes={replyStatus:bar,chatActions:buttons,saveLater:control(),archiveChat:control(),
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
  assert.deepEqual(methodSelect.options.map(o=>o.value),['chatgpt','google'])

  const emptyNode=makeEl('div','','empty')
  ctx.attachEmptyAuthPicker(emptyNode,projects[0])
  const section=emptyNode.querySelector('.chat-auth-section')
  const picker=emptyNode.querySelector('.chat-auth-picker')
  assert.equal(section.hidden,false)
  assert.deepEqual(picker.children.map(b=>b.children[0].text),['Codex','Antigravity'])
  assert.equal(picker.children[0].attrs['aria-pressed'],'true')
  assert.equal(picker.children[1].attrs['aria-pressed'],'false')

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

  // Server advertising an API key adds it dynamically to both project select and empty chat picker.
  ctx.setAvailableAuths(['chatgpt','api-key','google'])
  assert.deepEqual(methodSelect.options.map(o=>o.value),['chatgpt','api-key','google'])
  ctx.updateEmptyAuthPicker(emptyNode,projects[0],projects[0].chats[0],false)
  assert.equal(picker.children.length,3)
  assert.equal(picker.children[2].attrs['aria-pressed'],'true')

  // Once the chat has started, the picker is hidden.
  projects[0].chats[0].canChangeAuth=false
  ctx.updateEmptyAuthPicker(emptyNode,projects[0],projects[0].chats[0],false)
  assert.equal(section.hidden,true)
})

test('overview header houses icon actions and toggles collapsible search panel',()=>{
  const html=require('node:fs').readFileSync(__dirname+'/ui/index.html','utf8')
  const head=html.slice(html.indexOf('<div class="aside-head">'),html.indexOf('<div class="views">'))
  for(const id of ['newProject','toggleSearch','limits','settings']){
    assert.ok(head.includes('id="'+id+'"'),id+' should be in aside-head')
  }
  const panel=html.slice(html.indexOf('<div id="searchPanel" hidden>'),html.indexOf('<div id="summary"'))
  assert.ok(panel.includes('id="chatSearch"')&&panel.includes('id="showArchived"'))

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
  const block=source.slice(source.indexOf('let byStatus=false'),source.indexOf("$('archiveChat').onclick"))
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
  const nodes={replyStatus:bar,chatActions:buttons,saveLater:control(),archiveChat:control(),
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
    current:'p1',chatId:()=>'main',byStatus:false,el,select(){},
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
