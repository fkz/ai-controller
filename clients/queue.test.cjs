const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')

const source=fs.readFileSync(__dirname+'/ui/app.js','utf8')
const css=fs.readFileSync(__dirname+'/ui/style.css','utf8')

function makeElement(tag,text='',cls=''){
  const classes=new Set(cls?cls.split(/\s+/).filter(Boolean):[])
  const attrs={}
  const node={
    tag,textContent:text,value:'',rows:2,disabled:false,type:'',title:'',
    dataset:{},children:[],attrs,focused:false,selection:null,
    classList:{
      add(c){classes.add(c)},
      remove(c){classes.delete(c)},
      contains(c){return classes.has(c)},
      toggle(c,force){if(force)classes.add(c);else classes.delete(c)}
    },
    get className(){return [...classes].join(' ')},
    set className(v){classes.clear();for(const c of String(v||'').split(/\s+/).filter(Boolean))classes.add(c)},
    setAttribute(k,v){attrs[k]=String(v)},
    getAttribute(k){return attrs[k]},
    append(...items){for(const item of items)this.children.push(item)},
    replaceChildren(...items){this.children=[...items]},
    focus(){this.focused=true},
    setSelectionRange(a,b){this.selection=[a,b]}
  }
  return node
}

function findAll(node,pred,out=[]){
  if(!node||typeof node!=='object')return out
  if(pred(node))out.push(node)
  for(const child of node.children||[])findAll(child,pred,out)
  return out
}

function setup({queuedItems,queued,controllable=true,interrupt=null,innerWidth=1024,requestImpl}={}){
  const waiting=makeElement('div')
  const requests=[]
  let renders=0, refreshes=0
  const chat={
    id:'main',
    progress:{
      controllable,
      interrupt,
      queued:queued||(queuedItems||[]).map(it=>it.label),
      ...(queuedItems!==undefined?{queuedItems}:{})
    }
  }
  const proj={id:'p1',chats:[chat]}
  const document={
    activeElement:null,
    createElement:tag=>makeElement(tag),
    createElementNS:(ns,tag)=>makeElement(tag)
  }
  const ctx=vm.createContext({
    document,
    innerWidth,window:{desktop:{}},
    current:'p1',
    projects:[proj],
    $:id=>id==='waiting'?waiting:null,
    el:(tag,text,cls='')=>makeElement(tag,text,cls),
    chatId:()=>chat.id,
    draftKey:()=>proj.id+'/'+chat.id,
    selectedChat:()=>chat,
    render(){renders++;ctx.renderWaiting(chat.progress)},
    refresh(){refreshes++},
    async request(path,body){
      requests.push({path,body:JSON.parse(JSON.stringify(body))})
      if(requestImpl)return await requestImpl(path,body)
      return {ok:true}
    }
  })
  const slice=source.slice(
    source.indexOf('let editingQueued=null'),
    source.indexOf('function updateEmptyAuthPicker')
  )
  vm.runInContext(slice,ctx)
  ctx.renderWaiting(chat.progress)
  return {ctx,waiting,chat,requests,counts:()=>({renders,refreshes})}
}

test('queued items render with steer, edit and delete buttons of type button',()=>{
  const {waiting}=setup({
    queuedItems:[
      {id:'q1',text:'Erste Nachricht',label:'Erste Nachricht',images:[]},
      {id:'q2',text:'Mit Bild',label:'Mit Bild [1 Bild]',images:[{id:'img1',name:'a.png'}]}
    ]
  })
  assert.equal(waiting.children.length,2)
  const [row1,row2]=waiting.children
  assert.equal(findAll(row1,n=>n.classList.contains('queued-text'))[0].textContent,'Erste Nachricht')
  assert.equal(findAll(row2,n=>n.classList.contains('queued-text'))[0].textContent,'Mit Bild [1 Bild]')
  const btns=findAll(row1,n=>n.tag==='button')
  assert.equal(btns.length,3)
  assert.deepEqual(btns.map(b=>b.type),['button','button','button'])
  assert.deepEqual(btns.map(b=>b.getAttribute('aria-label')),[
    'Direkt abschicken (Steer)',
    'Editieren',
    'Löschen'
  ])
  assert.match(css,/\.queued-item\{/)
  assert.match(css,/\.queued-btn\{/)
})

test('clicking steer and delete sends queue mutation requests and updates progress immediately',async()=>{
  const items=[
    {id:'q1',text:'Eins',label:'Eins',images:[]},
    {id:'q2',text:'Zwei',label:'Zwei',images:[]}
  ]
  const {waiting,chat,requests,counts}=setup({
    queuedItems:items,
    requestImpl:async(path,body)=>{
      if(body.action==='delete')return {ok:true,queued:['Eins'],queuedItems:[items[0]]}
      if(body.action==='steer')return {ok:true,queued:[],queuedItems:[]}
      return {ok:true}
    }
  })
  const delBtn=findAll(waiting.children[1],n=>n.classList.contains('queued-delete'))[0]
  await delBtn.onclick()
  assert.deepEqual(requests[0],{path:'/p1/queue',body:{chatId:'main',action:'delete',id:'q2'}})
  assert.equal(waiting.children.length,1)
  assert.deepEqual(chat.progress.queued,['Eins'])

  const steerBtn=findAll(waiting.children[0],n=>n.classList.contains('queued-steer'))[0]
  await steerBtn.onclick()
  assert.deepEqual(requests[1],{path:'/p1/queue',body:{chatId:'main',action:'steer',id:'q1'}})
  assert.equal(waiting.children.length,0)
  assert.equal(chat.progress.interrupt,'steer')
  assert.equal(counts().refreshes,2)
})

test('inline edit preserves draft across polls, supports escape cancel, enter save and image-only items',async()=>{
  const items=[
    {id:'q1',text:'Alt',label:'Alt [1 Bild]',images:[{id:'img1',name:'pic.png'}]}
  ]
  const {ctx,waiting,chat,requests}=setup({
    queuedItems:items,innerWidth:500,
    requestImpl:async(path,body)=>({
      ok:true,
      queued:[body.prompt?body.prompt+' [1 Bild]':'[1 Bild]'],
      queuedItems:[{...items[0],text:body.prompt,label:body.prompt?body.prompt+' [1 Bild]':'[1 Bild]'}]
    })
  })
  const editBtn=findAll(waiting.children[0],n=>n.classList.contains('queued-edit-btn'))[0]
  editBtn.onclick()
  const textarea=findAll(waiting,n=>n.tag==='textarea')[0]
  assert.equal(textarea.value,'Alt')
  assert.equal(textarea.focused,true)
  assert.deepEqual(textarea.selection,[3,3])
  assert.equal(findAll(waiting,n=>n.classList.contains('queued-edit-note'))[0].textContent,'1 Bild bleibt angehängt')

  // Simulate user typing and an unrelated poll re-rendering the same queue state
  textarea.value='Neu bearbeitet'
  textarea.oninput()
  const rowRef=waiting.children[0]
  ctx.renderWaiting(chat.progress)
  assert.equal(waiting.children[0],rowRef)

  // Saving via Enter on desktop sends edit request
  let prevented=false
  textarea.onkeydown({key:'Enter',shiftKey:false,isComposing:false,preventDefault(){prevented=true}})
  assert.equal(prevented,true)
  await new Promise(r=>setImmediate(r))
  assert.deepEqual(requests[0],{path:'/p1/queue',body:{chatId:'main',action:'edit',id:'q1',prompt:'Neu bearbeitet'}})
  assert.equal(findAll(waiting,n=>n.tag==='textarea').length,0)
  assert.equal(findAll(waiting,n=>n.classList.contains('queued-text'))[0].textContent,'Neu bearbeitet [1 Bild]')

  // Re-open edit and verify Escape cancels without sending a request
  findAll(waiting.children[0],n=>n.classList.contains('queued-edit-btn'))[0].onclick()
  const textarea2=findAll(waiting,n=>n.tag==='textarea')[0]
  textarea2.onkeydown({key:'Escape',preventDefault(){}})
  assert.equal(findAll(waiting,n=>n.tag==='textarea').length,0)
  assert.equal(requests.length,1)
})

test('edit disables save for blank text-only message and clears edit when item disappears',()=>{
  const {ctx,waiting,chat}=setup({
    queuedItems:[{id:'q1',text:'Hallo',label:'Hallo',images:[]}]
  })
  findAll(waiting.children[0],n=>n.classList.contains('queued-edit-btn'))[0].onclick()
  const textarea=findAll(waiting,n=>n.tag==='textarea')[0]
  const saveBtn=findAll(waiting,n=>n.classList.contains('queued-save'))[0]
  assert.equal(saveBtn.disabled,false)
  textarea.value='   '
  textarea.oninput()
  assert.equal(saveBtn.disabled,true)

  // Item gets dequeued by server
  chat.progress.queued=[]
  chat.progress.queuedItems=[]
  ctx.renderWaiting(chat.progress)
  assert.equal(waiting.children.length,0)
})

test('fallback to legacy queued strings renders read-only without action buttons',()=>{
  const {waiting}=setup({queued:['Legacy item'],queuedItems:undefined})
  assert.equal(waiting.children.length,1)
  assert.equal(findAll(waiting,n=>n.tag==='button').length,0)
  assert.equal(findAll(waiting,n=>n.classList.contains('queued-text'))[0].textContent,'Legacy item')
})
