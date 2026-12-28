const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')

const html=fs.readFileSync(__dirname+'/ui/index.html','utf8')
const css=fs.readFileSync(__dirname+'/ui/style.css','utf8')
const source=fs.readFileSync(__dirname+'/ui/app.js','utf8')

function setup({suggestion='',busy=false,running=false,status='running',images=[],innerWidth=1024,recording=false,window={}}={}){
  const nodes={}
  const makeNode=id=>{
    const classes=new Set()
    return {
      id,hidden:id==='turnActions'?!running:id==='speechBar'?!recording:id==='acceptSuggestion'||id==='send',
      value:'',placeholder:'Aufgabe eingeben …',rows:2,clientWidth:300,title:'',
      focused:false,selection:null,
      classList:{
        toggle(name,force){if(force)classes.add(name);else classes.delete(name)},
        contains(name){return classes.has(name)}
      },
      focus(){this.focused=true},
      setSelectionRange(a,b){this.selection=[a,b]}
    }
  }
  const $=id=>nodes[id]??=makeNode(id)
  let submits=0
  $('composer').requestSubmit=()=>{submits++}
  const state={
    current:'p1',
    chat:{id:'main',suggestion,progress:running?{controllable:true}:busy?{step:'working'}:null},
    proj:{id:'p1',status,busy},
    images
  }
  const drafts=new Map()
  const context=vm.createContext({
    $,drafts,actions:new Map(),innerWidth,window,
    get current(){return state.current},
    draftKey:()=>state.current+'/'+state.chat.id,
    project:()=>state.proj,
    selectedChat:()=>state.chat,
    currentDraftImages:()=>state.images
  })
  const block=source.slice(
    source.indexOf("const DEFAULT_PLACEHOLDER='Aufgabe eingeben …'"),
    source.indexOf('function renderChatActions')
  )
  const helper=source.indexOf('function enterSubmits()')
  const keydown=source.slice(helper,source.indexOf('\n}',helper)+2)+ '\n'+source.slice(
    source.indexOf("$('prompt').onkeydown="),
    source.indexOf("if(window.desktop)$('address')")
  )
  vm.runInContext(block+'\n'+keydown,context)
  context.updateTurnActions()
  return {$,context,drafts,state,getSubmits:()=>submits}
}

test('composer markup places acceptSuggestion button before hidden send button and hides it while recording',()=>{
  const acceptIdx=html.indexOf('id="acceptSuggestion"')
  const sendIdx=html.indexOf('id="send"')
  assert.ok(acceptIdx>0&&sendIdx>acceptIdx)
  assert.match(html,/<button hidden class="primary" id="send"/)
  assert.match(css,/#composer\.recording :is\([^)]*#acceptSuggestion[^)]*\)\{display:none\}/)
})

test('empty input without suggestion hides both send and acceptSuggestion',()=>{
  const {$,state}=setup({suggestion:''})
  assert.equal($('prompt').placeholder,'Aufgabe eingeben …')
  assert.equal($('prompt').classList.contains('has-suggestion'),false)
  assert.equal($('acceptSuggestion').hidden,true)
  assert.equal($('send').hidden,true)
  assert.equal(state.chat.suggestion,'')
})

test('suggestion appears grayed out in placeholder with accept button that turns into send button',()=>{
  const text='Ja, bitte führe jetzt die Tests aus.'
  const {$,drafts}=setup({suggestion:text})
  assert.equal($('prompt').value,'')
  assert.equal($('prompt').placeholder,text)
  assert.equal($('prompt').classList.contains('has-suggestion'),true)
  assert.equal($('acceptSuggestion').hidden,false)
  assert.equal($('send').hidden,true)

  // Clicking accept copies suggestion into the edit box and swaps to Send button.
  $('acceptSuggestion').onclick()
  assert.equal($('prompt').value,text)
  assert.equal(drafts.get('p1/main'),text)
  assert.equal($('prompt').focused,true)
  assert.deepEqual($('prompt').selection,[text.length,text.length])
  assert.equal($('acceptSuggestion').hidden,true)
  assert.equal($('send').hidden,false)
  assert.equal($('prompt').classList.contains('has-suggestion'),false)
})

test('typing manually hides acceptSuggestion and clearing text restores it',()=>{
  const text='Ergänze noch einen Testfall.'
  const {$}=setup({suggestion:text})
  assert.equal($('acceptSuggestion').hidden,false)
  assert.equal($('send').hidden,true)

  $('prompt').value='Eigene Nachricht'
  $('prompt').oninput()
  assert.equal($('acceptSuggestion').hidden,true)
  assert.equal($('send').hidden,false)
  assert.equal($('prompt').placeholder,'Aufgabe eingeben …')

  $('prompt').value=''
  $('prompt').oninput()
  assert.equal($('acceptSuggestion').hidden,false)
  assert.equal($('send').hidden,true)
  assert.equal($('prompt').placeholder,text)
})

test('attached images, busy chats and active turns suppress the suggestion',()=>{
  const text='Weiter machen'
  const withImg=setup({suggestion:text,images:[{id:'1',name:'a.png'}]})
  assert.equal(withImg.$('acceptSuggestion').hidden,true)
  assert.equal(withImg.$('send').hidden,false)
  assert.equal(withImg.$('prompt').placeholder,'Aufgabe eingeben …')

  const busy=setup({suggestion:text,busy:true})
  assert.equal(busy.$('acceptSuggestion').hidden,true)
  assert.equal(busy.$('send').hidden,true)
  assert.equal(busy.$('prompt').placeholder,'Aufgabe eingeben …')

  const running=setup({suggestion:text,running:true})
  assert.equal(running.$('acceptSuggestion').hidden,true)
  assert.equal(running.$('send').hidden,true)
  assert.equal(running.$('interrupt').hidden,false)
  assert.equal(running.$('prompt').placeholder,'Aufgabe eingeben …')
})

test('pressing Enter on empty input adopts suggestion first, then submits on desktop',()=>{
  const text='Ja, bitte führe jetzt die Tests aus.'
  const press=(node,opts={})=>{
    let prevented=false
    node.onkeydown({key:'Enter',shiftKey:false,isComposing:false,...opts,preventDefault(){prevented=true}})
    return prevented
  }

  // Desktop: first Enter adopts suggestion without submitting, second Enter submits.
  const desktop=setup({suggestion:text,innerWidth:500,window:{desktop:{}}})
  assert.equal(press(desktop.$('prompt')),true)
  assert.equal(desktop.$('prompt').value,text)
  assert.equal(desktop.drafts.get('p1/main'),text)
  assert.equal(desktop.$('acceptSuggestion').hidden,true)
  assert.equal(desktop.$('send').hidden,false)
  assert.equal(desktop.getSubmits(),0)

  assert.equal(press(desktop.$('prompt')),true)
  assert.equal(desktop.getSubmits(),1)

  assert.equal(press(desktop.$('prompt'),{shiftKey:true}),false)
  assert.equal(desktop.getSubmits(),1)

  const android=setup({suggestion:text,innerWidth:1200,window:{Android:{}}})
  assert.equal(press(android.$('prompt')),false)
  android.$('prompt').value='Hallo'
  assert.equal(press(android.$('prompt')),false)
  assert.equal(android.getSubmits(),0)

  // Mobile/narrow width: Enter on empty input also adopts suggestion; second Enter leaves newline alone.
  const mobile=setup({suggestion:text,innerWidth:390})
  assert.equal(press(mobile.$('prompt')),true)
  assert.equal(mobile.$('prompt').value,text)
  assert.equal(mobile.getSubmits(),0)
  assert.equal(press(mobile.$('prompt')),false)
  assert.equal(mobile.getSubmits(),0)

  // Shift+Enter and IME composition do not adopt.
  const mod=setup({suggestion:text,innerWidth:1024})
  assert.equal(press(mod.$('prompt'),{shiftKey:true}),false)
  assert.equal(press(mod.$('prompt'),{isComposing:true}),false)
  assert.equal(mod.$('prompt').value,'')

  // Recording: Enter does not adopt suggestion; on desktop it submits to finish speech.
  const rec=setup({suggestion:text,innerWidth:1024,recording:true})
  assert.equal(press(rec.$('prompt')),true)
  assert.equal(rec.$('prompt').value,'')
  assert.equal(rec.getSubmits(),1)
})
