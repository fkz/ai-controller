const test=require('node:test')
const assert=require('node:assert/strict')
const http=require('node:http')
const fs=require('node:fs')
const os=require('node:os')
const path=require('node:path')
const vm=require('node:vm')

const PNG=Buffer.from(
  '89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de' +
  '0000000c49444154789c63f8cfc000000301010018dd8db00000000049454e44ae426082',
  'hex'
)

test('desktop image store import, list, upload, binaryDataUrl and delete',async t=>{
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'ai-img-'))
  t.after(()=>fs.rmSync(tmp,{recursive:true,force:true}))
  const app={whenReady:()=>({then(){}}),on(){},getPath:()=>tmp}
  const mod=vm.runInNewContext(
    fs.readFileSync(require.resolve('./desktop/main.cjs'),'utf8')+';\n({manageImages,request})',
    {URL,process,require:name=>name==='electron'?{app}:require(name)}
  )

  const added=await mod.manageImages(null,{images:'import',name:'dir/shot 1.png',data:PNG.toString('base64')})
  const preview=await mod.manageImages(null,{images:'preview',id:added.id})
  assert.equal(preview.src,'data:image/png;base64,'+PNG.toString('base64'))
  await assert.rejects(mod.manageImages(null,{images:'preview',id:'../bad'}))
  assert.equal(added.name,'shot 1.png')
  assert.equal(added.mimeType,'image/png')
  assert.match(added.thumb,/^data:image\/png;base64,/)
  assert.equal((await mod.manageImages(null,{images:'list'})).length,1)
  await assert.rejects(
    mod.manageImages(null,{images:'import',name:'bad.txt',data:Buffer.from('hello').toString('base64')}),
    /Ungültiges Bildformat/
  )

  let uploadedHeaders,uploadedBytes
  const server=http.createServer((req,res)=>{
    if(req.method==='POST'&&req.url==='/projects/p1/images'){
      uploadedHeaders=req.headers
      const chunks=[]
      req.on('data',c=>chunks.push(c))
      req.on('end',()=>{
        uploadedBytes=Buffer.concat(chunks)
        res.writeHead(201,{'Content-Type':'application/json'}).end(JSON.stringify({id:'a'.repeat(32),name:'shot 1.png',mimeType:'image/png',size:uploadedBytes.length}))
      })
      return
    }
    if(req.method==='GET'&&req.url==='/projects/p1/images/'+'a'.repeat(32)){
      res.writeHead(200,{'Content-Type':'image/png'}).end(PNG)
      return
    }
    res.writeHead(404).end('{}')
  })
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  t.after(()=>server.close())
  const url='http://127.0.0.1:'+server.address().port

  const up=await mod.request({url,token:'tok',path:'/projects/p1/images',uploadImage:added.id})
  assert.equal(up.id,'a'.repeat(32))
  assert.equal(uploadedHeaders['content-type'],'image/png')
  assert.equal(uploadedHeaders['x-image-name'],'shot%201.png')
  assert.deepEqual(uploadedBytes,PNG)

  const fetched=await mod.request({url,token:'tok',path:'/projects/p1/images/'+'a'.repeat(32),binaryDataUrl:true})
  assert.equal(fetched.dataUrl,'data:image/png;base64,'+PNG.toString('base64'))

  await mod.manageImages(null,{images:'delete',id:added.id})
  assert.equal((await mod.manageImages(null,{images:'list'})).length,0)
})

async function imageUI(){
  const nodes={}
  function makeNode(tag,text='',cls=''){
    return {
      style:{setProperty(k,v){this[k]=v}},classList:{toggle(){}},tag,textContent:text,className:cls,children:[],attrs:{},dataset:{},hidden:false,open:false,value:'',
      listeners:{},
      append(...items){this.children.push(...items)},
      replaceChildren(...items){this.children=[...items]},
      setAttribute(k,v){this.attrs[k]=v},
      addEventListener(type,fn){this.listeners[type]=fn},
      showModal(){this.open=true},
      close(){this.open=false;this.onclose?.()},
      focus(){this.focused=true}
    }
  }
  const $=id=>nodes[id]??=makeNode('div')
  const stored=[
    {id:'1'.repeat(32),name:'eins.png',mimeType:'image/png',size:1234,thumb:'data:image/png;base64,AA=='},
    {id:'2'.repeat(32),name:'zwei.jpg',mimeType:'image/jpeg',size:2048,thumb:'data:image/jpeg;base64,BB=='},
  ]
  let pendingShared=[stored[1]]
  let selectedCalls=[]
  let turnUpdates=0
  const ctx=vm.createContext({
    window:{Android:{}},
    document:{createElement:tag=>makeNode(tag)},
    $,el:makeNode,
    config:null,
    current:'p1',
    projects:[{id:'p1',name:'Alpha',auth:'chatgpt',chats:[{id:'main',name:'Hauptchat',agent:'codex',lastReplyAt:10},{id:'read',name:'Alt'}]}],
    actions:new Map(),
    quickNewChat:{routing:false},
    openQuickNewChat(){ctx.current=null;ctx.composingNewChat=true},
    draftKey:()=>ctx.current?ctx.current+'/'+ctx.cid:'__new__',
    cid:'main',
    select(pid,cid){selectedCalls.push([pid,cid]);ctx.current=pid;ctx.cid=cid},
    updateTurnActions(){turnUpdates++},
    render(){},
    visibleProjects:(ps,q)=>ps.filter(p=>p.name.toLowerCase().includes(q)),
    latestReply:p=>p.chats[0]?.lastReplyAt||0,
    chatRow:(p,c)=>({p,c,attention:c.id==='main',label:'Ungelesen'}),
    compareChats:()=>0,
    transport:async input=>{
      if(input.images==='pendingShared'){const out=pendingShared;pendingShared=[];return out}
      if(input.images==='preview')return {src:stored.find(i=>i.id===input.id).thumb}
      if(input.images==='import'){
        assert.equal(input.data,'AA==')
        return {id:'copy',name:input.name}
      }
      if(input.images==='list')return [...stored]
      if(input.images==='delete'){const idx=stored.findIndex(i=>i.id===input.id);if(idx>=0)stored.splice(idx,1);return {ok:true}}
      return []
    },
    request:async()=>({id:'c2',name:'Neuer Chat',agent:'codex'}),
    btoa
  })
  vm.runInContext(fs.readFileSync(__dirname+'/ui/images.js','utf8'),ctx)
  await new Promise(r=>setImmediate(r))

  // Draft editing uses full image coordinates and replaces only the attachment.
  ctx.Image=class {naturalWidth=400; naturalHeight=200; async decode(){} removeAttribute(){}}
  ctx.ResizeObserver=class {observe(){} disconnect(){}}
  const canvas=$('editCanvas')
  let strokes=0
  const paint=new Proxy({stroke(){strokes++}},{get:(t,k)=>t[k]||(()=>{})})
  Object.assign(canvas,{
    getContext:()=>paint,style:{},clientWidth:200,setPointerCapture(){},
    getBoundingClientRect:()=>({left:0,top:0,width:200,height:100}),
    toDataURL:()=>'data:image/png;base64,AA=='
  })
  function drag(){
    canvas.onpointerdown({button:0,pointerId:1,clientX:150,clientY:75})
    canvas.onpointerup({pointerId:1,clientX:50,clientY:25})
  }
  const stage=$('editStage')
  stage.getBoundingClientRect=canvas.getBoundingClientRect
  function swipe(dx,dy=0){
    stage.ontouchstart({touches:[{clientX:100,clientY:50}]})
    return stage.ontouchend({touches:[],changedTouches:[{clientX:100+dx,clientY:50+dy}]})
  }
  return {ctx,$,stored,selectedCalls,canvas,drag,swipe,strokes:()=>strokes,
    share:item=>{pendingShared=[item]},updates:()=>turnUpdates}
}

test('UI image picker (+) and shared image chat selection flow',async()=>{
  const {ctx,$,stored,selectedCalls,share,updates,canvas,drag,strokes}=await imageUI()
  // Shared image arrived before connect -> waits until config is set
  assert.equal($('shareTarget').open,false)
  ctx.config={url:'https://example.org',token:'t'}
  await ctx.window.checkSharedImages()
  assert.equal($('shareTarget').open,true)
  assert.match($('shareTargetHint').textContent,/1 Bild wurde im App-Bereich gespeichert/)

  // Click the chat in shareTarget -> selects chat & attaches shared image
  assert.equal($('shareList').children.length,1)
  const shareChatBtn=$('shareList').children[0]
  shareChatBtn.onclick()
  assert.equal($('shareTarget').open,false)
  assert.deepEqual(selectedCalls,[['p1','main']])
  assert.deepEqual(Array.from(ctx.currentDraftImages(),i=>i.id),['2'.repeat(32)])
  assert.equal($('attachments').hidden,false)

  // Open + picker -> existing attachment preselected, add first image too
  await $('attach').onclick()
  assert.equal($('imagePicker').open,true)
  const firstCard=$('imageGrid').children[0]
  firstCard.children[0].onclick() // select eins.png
  $('applyImagePicker').onclick()
  assert.equal($('imagePicker').open,false)
  assert.deepEqual(Array.from(ctx.currentDraftImages(),i=>i.id),['2'.repeat(32),'1'.repeat(32)])

  // Delete image from App-Bereich removes it from drafts as well
  await $('attach').onclick()
  await $('imageGrid').children[0].children[1].onclick({stopPropagation(){}})
  assert.deepEqual(Array.from(ctx.currentDraftImages(),i=>i.id),['2'.repeat(32)])
  assert.ok(updates()>0)
  share(stored[0])
  await ctx.window.checkSharedImages()
  $('shareNew').onclick()
  assert.equal($('shareTarget').open,false)
  assert.equal(ctx.draftKey(),'__new__')
  assert.equal(ctx.currentDraftImages()[0].id,stored[0].id)

  ctx.renderAttachments()
  await $('attachments').children[0].children[0].onclick()
  $('editCrop').onclick()
  drag()
  assert.deepEqual([canvas.width,canvas.height],[200,100])
  $('editUndo').onclick()
  assert.equal(canvas.width,400)
  $('editPen').onclick()
  assert.equal($('editPalette').hidden,false)
  assert.equal($('editHint').hidden,true)
  $('editPalette').children[4].onclick()
  assert.equal($('editColor').value,'#257aff')
  assert.equal($('editPalette').hidden,true)
  assert.equal($('editHint').hidden,false)
  assert.equal($('editPalette').children[4].attrs['aria-pressed'],'true')
  drag()
  assert.ok(strokes()>0)
  await $('editSave').onclick()
  assert.equal(ctx.currentDraftImages()[0].id,'copy')
  assert.equal(stored[0].id,'2'.repeat(32))
})

test('Full-screen selection adds the viewed original and keeps previously selected images',async()=>{
  const {ctx,$,stored,swipe}=await imageUI()
  await $('attach').onclick()
  $('imageGrid').children[0].children[0].onclick()
  await $('imageGrid').children[0].children[2].onclick()
  assert.equal($('editPrev').disabled,true)
  assert.equal($('editSave').disabled,false)
  assert.equal($('editSaveText').textContent,'Übernehmen')
  await swipe(-20)
  await swipe(-80,90)
  $('editZoom').onclick()
  await swipe(-80)
  assert.equal($('editName').textContent,stored[0].name)
  $('editZoom').onclick()
  await swipe(-80)
  assert.equal($('editNext').disabled,true)
  assert.equal($('editPosition').textContent,'2 von 2')
  await swipe(80)
  assert.equal($('editName').textContent,stored[0].name)
  await $('editNext').onclick()
  assert.equal($('editSaveText').textContent,'Übernehmen (2)')
  await $('editSave').onclick()
  assert.equal($('localEditor').open,false)
  assert.equal($('imagePicker').open,false)
  assert.deepEqual(Array.from(ctx.currentDraftImages()),stored)

  await $('attachments').children[1].children[0].onclick()
  await $('localEditor').onkeydown({key:'ArrowLeft',preventDefault(){}})
  assert.equal($('editName').textContent,stored[0].name)
  assert.equal($('editSaveText').textContent,'Fertig')
  await $('editSave').onclick()
  assert.deepEqual(Array.from(ctx.currentDraftImages()),stored)
})

test('Navigating preserves edits on cancel and applying a copy closes both dialogs',async()=>{
  const {ctx,$,stored,drag,swipe}=await imageUI()
  ctx.setDraftImages(ctx.draftKey(),stored)
  await $('attach').onclick()
  await $('imageGrid').children[0].children[2].onclick()
  $('editPen').onclick()
  drag()
  await swipe(-80)
  let prompted=false
  ctx.confirm=()=>{prompted=true;return false}
  await $('editNext').onclick()
  assert.equal(prompted,true)
  assert.equal($('editName').textContent,stored[0].name)
  assert.equal($('editSaveText').textContent,'Kopie übernehmen')
  await $('editSave').onclick()
  assert.equal($('imagePicker').open,false)
  assert.equal($('localEditor').open,false)
  assert.deepEqual(Array.from(ctx.currentDraftImages(),i=>i.id),['copy',stored[1].id])
})

test('Direct apply respects the attachment limit without duplicating selected originals',async()=>{
  const {ctx,$,stored}=await imageUI()
  for(let i=2;i<=10;i++)stored.push({...stored[0],id:String(i)})
  ctx.setDraftImages(ctx.draftKey(),stored.slice(0,10))
  await $('attach').onclick()
  await $('imageGrid').children[10].children[2].onclick()
  await $('editSave').onclick()
  assert.equal($('localEditor').open,true)
  assert.match($('editHint').textContent,/Auswahl voll/)
  await $('editPrev').onclick()
  await $('editSave').onclick()
  assert.equal($('localEditor').open,false)
  assert.deepEqual(Array.from(ctx.currentDraftImages()),stored.slice(0,10))
})

test('A failed gallery preview cannot apply a stale image and navigation still works',async()=>{
  const {ctx,$,stored}=await imageUI()
  await $('attach').onclick()
  await $('imageGrid').children[0].children[2].onclick()
  const transport=ctx.transport
  ctx.transport=async()=>{throw Error('Fehlendes Bild')}
  await $('editNext').onclick()
  assert.equal($('editCanvas').hidden,true)
  assert.equal($('editSave').disabled,true)
  assert.equal($('editPrev').disabled,false)
  assert.match($('editHint').textContent,/Fehlendes Bild/)
  ctx.transport=transport
  await $('editPrev').onclick()
  await $('editSave').onclick()
  assert.deepEqual(Array.from(ctx.currentDraftImages()),[stored[0]])
})
