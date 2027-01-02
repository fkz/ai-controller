const test=require('node:test')
const assert=require('node:assert/strict')
const source=require('fs').readFileSync(__dirname+'/ui/app.js','utf8')
const ctx=require('vm').createContext({
  setInterval(){},renderMessage(){},
  el(tag,text,cls){
    return {tag,text,cls,dataset:{},children:[],append(...items){this.children.push(...items)}}
  }
})
require('vm').runInContext(source.slice(source.indexOf('function messageTime'),source.indexOf('function show(data')),ctx)

test('relative times and local calendar days',()=>{
  const now=new Date(2026,11,21,12)
  const ago=minutes=>ctx.messageTime(now/1000-minutes*60,now)
  assert.equal(ago(0),'jetzt')
  assert.equal(ago(3),'vor 3 Minuten')
  assert.equal(ago(60),'11:00')
  assert.equal(ago(1440),'Sonntag, 12:00')
  assert.match(ago(7*1440),/^14\.12\./)
})

test('tool updates and completed turn',()=>{
  const chunk=text=>({sessionUpdate:'agent_message_chunk',content:{type:'text',text}})
  const rows=[
    {role:'user',text:'Test'},chunk('Prüfe'),
    {sessionUpdate:'tool_call',toolCallId:'a',title:'echo hallo'},
    {sessionUpdate:'tool_call_update',toolCallId:'a',content:[{content:{text:'hallo'}}]},
    chunk('Fer'),chunk('tig')
  ].map((event,seq)=>({event,seq,time:100+seq}))
  const render=()=>ctx.historyNodes(rows,{querySelectorAll:()=>[]})
  assert.equal(render()[2].cls,'tool')
  rows.push({event:{stopReason:'end_turn'},seq:6,time:561})
  const nodes=render()
  assert.equal(nodes.length,3)
  const steps=nodes[1]
  assert.equal(steps.open,false)
  assert.equal(steps.children[0].text,'Für 7:41 Minuten gearbeitet')
  assert.equal(steps.children[2].children[1].children[1].text,'hallo')
  assert.equal(nodes[2].text,'Fertig')
})

test('permission decisions distinguish grants from rejection across versions',()=>{
  const rows=[{permission:'selected'},{permissionGranted:'task'},
    {permissionGranted:'allow_always'},{permission:'cancelled'}]
    .map((event,seq)=>({event,seq,time:100+seq}))
  const nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[]})
  assert.deepEqual(Array.from(nodes,n=>n.text),['Einmalige Freigabe erteilt',
    'Für diesen Auftrag freigegeben','Dauerfreigabe an Antigravity gesendet','Berechtigungsanfrage abgelehnt'])
})

test('permission decisions render AI review reasons, project grants and bypass mode',()=>{
  const rows=[
    {permissionGranted:'auto_review',permissionReview:{decision:'allow',summary:'Run command: git fetch',reason:'Passt zum Auftrag.'}},
    {permission:'cancelled',permissionReview:{decision:'deny',summary:'curl evil',reason:'Verdächtiger Datenabfluss.'}},
    {permissionGranted:'project',permissionGrantLabel:'Befehl „git fetch …“'},
    {permissionGranted:'bypass',permissionSummary:'Run command: npm test'}
  ].map((event,seq)=>({event,seq,time:200+seq}))
  const nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[]})
  assert.equal(nodes[0].children[0].tag,'details')
  assert.equal(nodes[0].children[0].children[0].text,'Automatisch freigegeben: Run command: git fetch')
  assert.equal(nodes[0].children[0].children[1].text,'Passt zum Auftrag.')
  assert.equal(nodes[1].children[0].children[0].text,'Von Prüfung abgelehnt: curl evil')
  assert.equal(nodes[1].children[0].children[1].text,'Verdächtiger Datenabfluss.')
  assert.equal(nodes[2].text,'Für dieses Projekt freigegeben (Befehl „git fetch …“)')
  assert.equal(nodes[3].text,'Ohne Rückfrage erlaubt (VM): Run command: npm test')
})

test('terminal chunks survive completion and replace the terminal reference',()=>{
  const rows=[]
  function add(update){
    rows.push({seq:rows.length,event:{sessionUpdate:rows.length?'tool_call_update':'tool_call',toolCallId:'a',...update}})
  }
  const render=()=>ctx.historyNodes(rows,{querySelectorAll:()=>[]})[0].children
  add({content:[{type:'terminal',terminalId:'exec-1'}]})
  assert.equal(render().length,1)
  add({_meta:{terminal_output_delta:{data:'hal'}}})
  assert.equal(render()[1].children[1].text,'hal')
  add({_meta:{terminal_output_delta:{data:'lo\n'}}})
  add({status:'completed',_meta:{terminal_exit:{exit_code:0}}})
  assert.equal(render()[1].children[1].text,'hallo\n')
  rows.splice(1)
  add({status:'completed',rawOutput:'fallback'})
  assert.equal(render()[1].children[1].text,'fallback')
})

test('Guardian Review shares the answer row and keeps its own open state',()=>{
  const rows=[
    {sessionUpdate:'tool_call',toolCallId:'a',title:'echo hallo',status:'completed'},
    {sessionUpdate:'tool_call',toolCallId:'b',title:'Guardian Review',rawInput:'echo hallo'},
    {sessionUpdate:'tool_call_update',toolCallId:'b',rawOutput:'allowed'}
  ].map((event,seq)=>({event,seq}))
  const nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[{dataset:{key:'review1'}}]})
  assert.equal(nodes.length,1)
  const [answer,review]=nodes[0].children[1].children
  assert.equal(answer.children[0].text,'Antwort')
  assert.equal(answer.open,false)
  assert.equal(review.open,true)
  assert.match(review.children[1].text,/echo hallo\nallowed/)
})

test('accepted prompts are not restored into the composer after a failed chat request',async()=>{
  const nodes={}
  const $=id=>nodes[id]??={value:'',children:[],querySelector:()=>null,append(){},replaceChildren(){}}
  let rejectChat, sentBody, currentKey='p/main', reqSeq=0
  const context=require('vm').createContext({
    $,actions:new Map(),drafts:new Map(),restored:new Map(),choices:new Map(),modeChoices:new Map(),
    files:false,usage:false,secretsTab:false,scriptsTab:false,lastView:'',error:'',performance:{now:()=>0},crypto:{getRandomValues:a=>a.fill(++reqSeq)},
    setTimeout(){},render(){},refresh(){},updateTurnActions(){},recordTiming(){},renderMessage(){},
    project:()=>({id:'p',name:'Demo'}),chatId:()=>currentKey.split('/')[1],draftKey:()=>currentKey,
    el:(tag,text,cls)=>({tag,text,cls,dataset:{},append(){}}),stamp(){},historyNodes:()=>[],empty:()=>({}),
    request:(path,body)=>{sentBody=body;return new Promise((_,reject)=>{rejectChat=reject})}
  })
  const part=(from,to)=>source.slice(source.indexOf(from),source.indexOf(to,source.indexOf(from)))
  require('vm').runInContext(
    part('function show(data,p,','const tabName=')+part('function draftTextFor','function setDraft(')+part('const sessionFailures=','$(\'toggle\').onclick'),
    context)

  // Case 1: History confirms requestId before the HTTP call drops -> never restore.
  $('prompt').value='Gesprochener Text'
  const first=context.action('chat',{prompt:'Gesprochener Text'})
  assert.equal($('prompt').value,'')
  context.show([{event:{role:'user',text:'Gesprochener Text',requestId:sentBody.requestId}}],{id:'p',name:'Demo'})
  rejectChat(new Error('Socket closed'))
  await first
  assert.equal($('prompt').value,'')
  assert.equal(context.drafts.size,0)

  // Case 2: HTTP call drops before history arrives, then history confirms delivery -> clear restored text.
  $('prompt').value='Zweiter Text'
  const second=context.action('chat',{prompt:'Zweiter Text'})
  const secondId=sentBody.requestId
  rejectChat(new Error('Socket closed'))
  await second
  assert.equal($('prompt').value,'Zweiter Text')
  context.show([{event:{role:'user',text:'Zweiter Text',requestId:secondId}}],{id:'p',name:'Demo'})
  assert.equal($('prompt').value,'')
  assert.equal(context.restored.size,0)

  // Case 3: Genuine failure where requestId never reaches history -> keep restored draft.
  $('prompt').value='Nicht angekommen'
  const third=context.action('chat',{prompt:'Nicht angekommen'})
  rejectChat(new Error('HTTP 409'))
  await third
  context.show([{event:{role:'user',text:'Zweiter Text',requestId:secondId}}],{id:'p',name:'Demo'})
  assert.equal($('prompt').value,'Nicht angekommen')

  const failure=new Error('HTTP 502 codex · session/load · ACP-Fehler -32603 · Sitzung (SHA-256) 0682c5f2076f · Datei fehlt')
  const calls=[]
  context.request=async(path,body)=>{
    calls.push(body)
    if(!body.recoverSession)throw failure
  }
  $('prompt').focus=()=>{}
  await context.action('chat',{prompt:'Abbruch'})
  assert.equal(calls.length,1)
  assert.equal(context.renderSessionRecovery('p/other'),false)
  assert.equal(context.renderSessionRecovery('p/main'),true)
  assert.equal($('recoveryReason').textContent,'Datei fehlt')
  $('editRecoveryDraft').onclick()
  assert.equal(context.renderSessionRecovery('p/main'),false)
  assert.equal($('prompt').value,'Abbruch')
  await context.action('chat',{prompt:'Weiter'})
  assert.equal(context.renderSessionRecovery('p/main'),true)
  await $('recoverSession').onclick()
  assert.equal(calls.length,3)
  assert.equal(calls[2].recoverSession,'0682c5f2076f')
  assert.equal(calls[2].requestId,calls[1].requestId)
  assert.equal(calls[2].prompt,'Weiter')
})

test('user messages with images render attachment buttons',()=>{
  const rows=[{seq:0,time:100,event:{role:'user',text:'Schau mal',images:[{id:'a'.repeat(32),name:'foto.png',mimeType:'image/png',size:42}]}}]
  const nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[]})
  assert.equal(nodes.length,1)
  assert.equal(nodes[0].cls,'you')
  assert.equal(nodes[0].children[0].cls,'message-images')
  assert.equal(nodes[0].children[0].children[0].cls,'chat-image')
  assert.equal(nodes[0].children[0].children[0].children[0].text,'foto.png')
})

test('completed agent replies render a fork button and forkedFrom renders a clickable divider',()=>{
  const chunk=text=>({sessionUpdate:'agent_message_chunk',content:{type:'text',text}})
  const rows=[
    {seq:1,time:100,event:{role:'user',text:'Hallo'}},
    {seq:2,time:101,event:chunk('Antwort 1')},
    {seq:3,time:105,event:{stopReason:'end_turn'}},
    {seq:4,time:106,event:{forkedFrom:{chatId:'main',chatName:'Hauptchat',afterSeq:3}}},
    {seq:5,time:110,event:{role:'user',text:'Weiter'}},
    {seq:6,time:111,event:chunk('Antwort 2')}
  ]
  const forked=[], opened=[]
  const nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[]},{
    onFork:(afterSeq,btn)=>forked.push({afterSeq,label:btn.children[0].text}),
    onOpenForkSource:cid=>opened.push(cid)
  })
  // Turn 1: user, steps, agent (with footer containing time + Fork button)
  const firstAgent=nodes[2]
  assert.equal(firstAgent.cls,'agent')
  const footer=firstAgent.children.find(c=>c.cls==='message-footer')
  assert.ok(footer)
  const forkBtn=footer.children.find(c=>c.cls==='fork-btn')
  assert.ok(forkBtn)
  assert.equal(forkBtn.dataset.afterSeq,'3')
  forkBtn.onclick()
  assert.deepEqual(forked,[{afterSeq:3,label:'Fork'}])

  // Fork divider links back to source chat
  const divider=nodes[3]
  assert.equal(divider.cls,'fork-divider')
  const sourceBtn=divider.children[0]
  assert.equal(sourceBtn.cls,'fork-source-link')
  assert.equal(sourceBtn.children[0].text,'Geforkt aus „Hauptchat“')
  sourceBtn.onclick()
  assert.deepEqual(opened,['main'])

  // Turn 2 (still streaming, no stopReason yet): NO fork button
  const secondAgent=nodes[5]
  assert.equal(secondAgent.cls,'agent')
  assert.equal(secondAgent.children.find(c=>c.cls==='message-footer'),undefined)
})

test('active turn collapses consecutive tool calls to X Aufrufe with only the latest call below',()=>{
  const chunk=text=>({sessionUpdate:'agent_message_chunk',content:{type:'text',text}})
  const rows=[
    {seq:1,time:100,event:{role:'user',text:'Analysiere alles'}},
    {seq:2,time:101,event:{sessionUpdate:'tool_call',toolCallId:'t1',title:'read a.py',status:'completed'}},
  ]
  // Single tool call stays directly visible without an empty collapse wrapper.
  let nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[]})
  assert.equal(nodes.length,2)
  assert.equal(nodes[1].cls,'tool')

  // Second tool call collapses the first into "1 Aufruf" and shows the latest call below.
  rows.push({seq:3,time:102,event:{sessionUpdate:'tool_call',toolCallId:'t2',title:'read b.py',status:'completed'}})
  nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[]})
  assert.equal(nodes.length,3)
  assert.equal(nodes[1].tag,'details')
  assert.equal(nodes[1].cls,'steps tool-group')
  assert.equal(nodes[1].dataset.key,'calls2')
  assert.equal(nodes[1].open,false)
  assert.equal(nodes[1].children[0].text,'1 Aufruf')
  assert.equal(nodes[1].children.length,2)
  assert.equal(nodes[2].cls,'tool')
  assert.equal(nodes[2].children[0].text,'› read b.py')

  // Additional tool calls keep the same stable key and preserve user-expanded state.
  rows.push(
    {seq:4,time:103,event:{sessionUpdate:'tool_call',toolCallId:'t3',title:'read c.py',status:'completed'}},
    {seq:5,time:104,event:{sessionUpdate:'tool_call',toolCallId:'t4',title:'run pytest'}}
  )
  nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[{dataset:{key:'calls2'}}]})
  assert.equal(nodes.length,3)
  assert.equal(nodes[1].open,true)
  assert.equal(nodes[1].dataset.key,'calls2')
  assert.equal(nodes[1].children[0].text,'3 Aufrufe')
  assert.equal(nodes[1].children.length,4)
  assert.equal(nodes[2].children[0].text,'› run pytest')

  // Once the bot emits text and starts a new batch of tool calls, the earlier batch folds cleanly
  // and the new trailing batch collapses with only its latest call visible below.
  rows.push(
    {seq:6,time:105,event:chunk('Fehler gefunden, passe Code an.')},
    {seq:7,time:106,event:{sessionUpdate:'tool_call',toolCallId:'t5',title:'edit a.py',status:'completed'}},
    {seq:8,time:107,event:{sessionUpdate:'tool_call',toolCallId:'t6',title:'run tests',status:'completed'}},
    {seq:9,time:108,event:{sessionUpdate:'tool_call',toolCallId:'t7',title:'git diff'}}
  )
  nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[]})
  assert.equal(nodes.length,5)
  assert.equal(nodes[1].children[0].text,'4 Aufrufe')
  assert.equal(nodes[1].children.length,5)
  assert.equal(nodes[2].cls,'agent')
  assert.equal(nodes[2].text,'Fehler gefunden, passe Code an.')
  assert.equal(nodes[3].dataset.key,'calls7')
  assert.equal(nodes[3].children[0].text,'2 Aufrufe')
  assert.equal(nodes[4].children[0].text,'› git diff')

  // Completing the turn folds everything cleanly into the standard turn summary without double-nesting.
  rows.push(
    {seq:10,time:115,event:chunk('Fertig!')},
    {seq:11,time:120,event:{stopReason:'end_turn'}}
  )
  nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[]})
  assert.equal(nodes.length,3)
  assert.equal(nodes[1].cls,'steps')
  assert.equal(nodes[1].children[0].text,'Für 0:20 Minuten gearbeitet')
  assert.equal(nodes[1].children.some(c=>c.cls==='steps tool-group'),false)
  assert.equal(nodes[2].text,'Fertig!')
})

test('active turn keeps latest tool call visible together with its trailing permission badge',()=>{
  const rows=[
    {seq:1,time:100,event:{role:'user',text:'Prüfe Status'}},
    {seq:2,time:101,event:{sessionUpdate:'tool_call',toolCallId:'t1',title:'git status',status:'completed'}},
    {seq:3,time:102,event:{permissionGranted:'auto_review',permissionReview:{decision:'allow',summary:'Run command: git status',reason:'OK'}}},
  ]
  // One tool call + its permission decision stays uncollapsed.
  let nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[]})
  assert.equal(nodes.length,3)
  assert.equal(nodes[1].cls,'tool')
  assert.equal(nodes[2].cls,'tool')

  // Second tool call + its permission decision collapses the earlier 2 entries and keeps both latest entries visible.
  rows.push(
    {seq:4,time:103,event:{sessionUpdate:'tool_call',toolCallId:'t2',title:'pytest'}},
    {seq:5,time:104,event:{permissionGranted:'auto_review',permissionReview:{decision:'allow',summary:'Run command: pytest',reason:'OK'}}}
  )
  nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[]})
  assert.equal(nodes.length,4)
  assert.equal(nodes[1].cls,'steps tool-group')
  assert.equal(nodes[1].children[0].text,'2 Aufrufe')
  assert.equal(nodes[2].children[0].text,'› pytest')
  assert.equal(nodes[3].children[0].children[0].text,'Automatisch freigegeben: Run command: pytest')
})

test('update_steps tool calls render human-readable checklist summary instead of raw JSON',()=>{
  const rows=[
    {seq:1,time:100,event:{role:'user',text:'Integriere Schritte'}},
    {
      seq:2,
      time:101,
      event:{
        sessionUpdate:'tool_call',
        toolCallId:'s1',
        title:'update_steps',
        rawInput:{
          steps:[
            {title:'Inspect codebase',status:'done'},
            {title:'Update UI',status:'in_progress'},
            {title:'Run tests',status:'pending'},
          ]
        },
        status:'completed',
        rawOutput:'OK',
      },
    },
  ]
  const nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[]})
  assert.equal(nodes.length,2)
  const toolNode=nodes[1]
  assert.equal(toolNode.cls,'tool')
  // Only the readable checklist fold is shown (no noisy "Antwort: OK" fold).
  assert.equal(toolNode.children.length,1)
  const fold=toolNode.children[0]
  assert.equal(fold.children[0].text,'Schritte (1/3) · Update UI')
  assert.equal(fold.children[1].text,'✓ Inspect codebase\n● Update UI\n○ Run tests')
})

test('agentSwitch renders a divider and per-turn agent labels stay accurate across switches',()=>{
  const chunk=text=>({sessionUpdate:'agent_message_chunk',content:{type:'text',text}})
  const rows=[
    {seq:1,time:100,event:{role:'user',text:'Starte mit Codex',auth:'chatgpt',agent:'codex'}},
    {seq:2,time:101,event:chunk('Codex-Antwort')},
    {seq:3,time:102,event:{stopReason:'end_turn'}},
    {seq:4,time:110,event:{agentSwitch:{fromAgent:'codex',toAgent:'antigravity',fromAuth:'chatgpt',toAuth:'google',resumed:false,handoff:true}}},
    {seq:5,time:111,event:{role:'user',text:'Mach weiter',auth:'google',agent:'antigravity'}},
    {seq:6,time:112,event:chunk('Agy-Antwort')},
    {seq:7,time:113,event:{stopReason:'end_turn'}},
    {seq:8,time:120,event:{agentSwitch:{fromAgent:'antigravity',toAgent:'codex',fromAuth:'google',toAuth:'chatgpt',resumed:true,handoff:true}}},
    {seq:9,time:121,event:{role:'user',text:'Wieder zurück',auth:'chatgpt',agent:'codex'}},
    {seq:10,time:122,event:chunk('Codex wieder da')},
    {seq:11,time:123,event:{stopReason:'end_turn'}}
  ]
  const nodes=ctx.historyNodes(rows,{querySelectorAll:()=>[]})
  const agents=nodes.filter(n=>n.cls==='agent')
  const dividers=nodes.filter(n=>n.cls==='agent-switch-divider')
  assert.equal(agents.length,3)
  assert.deepEqual(Array.from(agents,a=>a.dataset.agent),['codex','antigravity','codex'])
  assert.equal(dividers.length,2)
  assert.equal(dividers[0].children[0].text,'Wechsel zu Antigravity · Kontext übergeben')
  assert.equal(dividers[1].children[0].text,'Wechsel zu Codex · Sitzung fortgesetzt · Kontext übergeben')
})

test('successful session recovery has a timestamped divider',()=>{
  const [bar]=ctx.historyNodes([{event:{sessionRecovered:{agent:'codex'}},time:123,seq:7}],{querySelectorAll:()=>[]})
  assert.equal(bar.cls,'agent-switch-divider')
  assert.match(bar.children[0].text,/wiederhergestellt/)
  assert.equal(bar.children[1].dataset.seconds,123)
})

test('compaction divider updates when the next context sample arrives',()=>{
  const rows=[{event:{contextSample:120000}},{event:{contextCompacted:true}}]
  const render=()=>ctx.historyNodes(rows,{querySelectorAll:()=>[]}).find(n=>n.cls.includes('compaction-divider')).children[0]
  assert.equal(render().text,'↻ Kontext komprimiert')
  assert.equal(render().children.length,0)
  rows.push({event:{contextSample:18000}})
  assert.equal(render().children[0].text,'120.000 → 18.000 Tokens (≈ −85 %)')
  // Still updates when compaction finishes a turn (e.g. /compact) and the next turn brings the first sample.
  rows.splice(2,0,{event:{stopReason:'end_turn'}},{event:{role:'user',text:'weiter'}})
  assert.equal(render().children[0].text,'120.000 → 18.000 Tokens (≈ −85 %)')
  // Does not attach a stale sample after another full turn ends without a context measurement.
  rows.splice(4,0,{event:{stopReason:'end_turn'}})
  assert.equal(render().children.length,0)
})

test('shutdown preview survives a client reload until the matching history entry arrives',()=>{
  let nodes
  const context=require('vm').createContext({
    actions:new Map(),restored:new Map(),files:false,secretsTab:false,scriptsTab:false,lastView:'',
    draftKey:()=>'p/main',chatId:()=>'main',performance:{now:()=>0},recordTiming(){},
    $:()=>({replaceChildren(...items){nodes=items}}),
    el:(tag,text,cls)=>({text,cls}),stamp(){},renderMessage(){},
    historyNodes:data=>data.map(row=>row.event)
  })
  require('vm').runInContext(source.slice(source.indexOf('function show(data,p,'),source.indexOf('const tabName=')),context)
  const pendingMessage={requestId:'r1',prompt:'Hallo'}
  const p={id:'p',chats:[{id:'main',progress:{step:'shutdown',pendingMessage}}]}
  const cached=[]
  context.show(cached,p)
  assert.deepEqual(nodes,[{text:'Hallo',cls:'you pending'}])
  const event={role:'user',text:'Hallo',requestId:'r1'}
  context.show([{event}],p)
  assert.deepEqual(nodes,[event])
})

test('historyNodes tags messages with seq and jumpToChatMessage scrolls and highlights target across chats',()=>{
  const rendered=ctx.historyNodes([
    {seq:5,time:100,event:{role:'user',text:'Erste Nachricht'}},
    {seq:8,time:105,event:{sessionUpdate:'agent_message_chunk',content:{type:'text',text:'Antwort 1'}}},
    {seq:9,time:106,event:{stopReason:'end_turn'}},
    {seq:12,time:200,event:{role:'user',text:'Zweite Nachricht'}}
  ],{querySelectorAll:()=>[]})
  assert.equal(rendered[0].dataset.seq,'5')
  assert.equal(rendered[2].dataset.seq,'8')
  assert.equal(rendered[2].dataset.turnSeq,'5')
  assert.equal(rendered[3].dataset.seq,'12')

  const scrolled=[]
  const addedClasses=[]
  const makeMsg=seq=>({
    tag:'article',tagName:'ARTICLE',dataset:{seq:String(seq)},offsetWidth:10,
    scrollIntoView(opts){scrolled.push({seq,opts})},
    classList:{
      add(c){addedClasses.push({seq,c})},
      remove(){}
    }
  })
  const feed={
    children:[makeMsg(5),makeMsg(12)],
    querySelectorAll:()=>[],
    replaceChildren(...items){this.children=items}
  }
  let closed=false, selected=null
  const sections={open:true,close(){this.open=false;closed=true}}
  const jumpCtx=require('vm').createContext({
    config:{url:'x'},current:'p1',chatId:()=>jumpCtx._cid,_cid:'main',
    tabName:()=>'history',show:{_unread:true},
    $:id=>id==='feed'?feed:id==='sections'?sections:{},
    select:(pid,cid)=>{selected={pid,cid};jumpCtx.current=pid;jumpCtx._cid=cid},
    selectTab(){},setTimeout:()=>1,clearTimeout(){},
    matchMedia:()=>({matches:false})
  })
  require('vm').runInContext(
    source.slice(source.indexOf('let pendingMessageJump=null'),source.indexOf('function show(data,p,')),
    jumpCtx
  )

  // Immediate jump in same chat
  jumpCtx.jumpToChatMessage('p1','main',12)
  assert.equal(closed,true)
  assert.equal(scrolled.length,1)
  assert.equal(scrolled[0].seq,12)
  assert.deepEqual(addedClasses,[{seq:12,c:'message-jump-highlight'}])

  // Cross-chat jump defers until history renders
  sections.open=true
  jumpCtx.jumpToChatMessage('p1','c2',5)
  assert.deepEqual(selected,{pid:'p1',cid:'c2'})
  assert.equal(jumpCtx.applyPendingMessageJump(feed,false),true)
  assert.equal(scrolled.length,2)
  assert.equal(scrolled[1].seq,5)
})
