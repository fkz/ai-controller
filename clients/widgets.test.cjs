const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const source=require('node:fs').readFileSync(__dirname+'/ui/widgets.js','utf8')

function dashboard(items){
  const nodes={}, saved=new Map(), opened=[]
  function el(tag,text,cls=''){
    const classes=new Set([cls])
    return {tag,text,className:cls,children:[],classList:{add:name=>classes.add(name),remove:name=>classes.delete(name)},
      append(...xs){this.children.push(...xs)},replaceChildren(...xs){this.children=xs},
      setAttribute(k,v){this[k]=v},addEventListener(k,f){this['on'+k]=f},
      showModal(){this.open=true},close(){this.open=false;this.onclose()},focus(){},
      querySelector(){return this.children[0].children[0]}}
  }
  const $=id=>nodes[id]??=el('div','')
  const ctx={el,$,scriptHistoryUI:{widget:()=>el('details','Letzte Ausführungen')},config:{url:'first'},request:async path=>{
    assert.equal(path,'/widgets')
    return items
  },formatRunTimestamp:String,formatRunStatusBadge:()=>({text:'Fehler'}),
  localStorage:{getItem:key=>saved.get(key),setItem:(key,val)=>saved.set(key,val)},
  openTriggeredChat:(...args)=>opened.push(args),setInterval(){},clearInterval(){}}
  vm.runInNewContext(source,ctx)
  async function show(){
    $('widgets').onclick()
    await new Promise(resolve=>setImmediate(resolve))
    assert.ok($('widgetError').hidden)
  }
  return {$,show,ctx,opened}
}

test('widgets render text and safe tags only, links open a controller chat',async()=>{
  const {$,show,opened}=dashboard([{id:'one',title:'Check',stale:true,updatedAt:2,
    content:[['script',['bad']],['img',[]],['p',['<img src=x>', ['mark',['update']]]]],
    chats:[{projectId:'server',chatId:'abc',chatName:'Update'}]}])
  await show()
  const card=$('widgetGrid').children[0]
  assert.ok(card.children.some(c=>c.className==='widget-stale'))
  const content=card.children.find(c=>c.className==='widget-content')
  assert.deepEqual(content.children.map(n=>n.tag),['p'])
  assert.equal(content.children[0].children[0],'<img src=x>')
  assert.equal(content.children[0].children[1].tag,'mark')
  card.children.find(c=>c.className==='widget-chat').onclick()
  assert.deepEqual(opened,[['server','abc']])
  assert.equal($('widgetDialog').open,false)
})

test('layout remembers order, width and hidden cards per controller and adds new sources',async()=>{
  const items=['A','B','C'].map(title=>({title,id:title,content:[title]}))
  const {$,show,ctx}=dashboard(items)
  const grid=()=>$('widgetGrid').children
  const titles=()=>grid().map(c=>c.children.find(n=>n.tag==='h2').text)
  const action=(n,title)=>grid()[n].children[0].children.find(b=>b.title===title).onclick()
  await show()
  assert.deepEqual(titles(),['A','B','C'])
  $('editWidgets').onclick()
  action(0,'Eine Position nach hinten')
  action(0,'Breite ändern')
  action(2,'Ausblenden')
  $('closeWidgets').onclick()
  items.push({id:'D',title:'D',content:[]})
  await show()
  assert.deepEqual(titles(),['B','A','D'])
  $('editWidgets').onclick()
  assert.equal(grid()[0].children[0].children.find(b=>b.title==='Breite ändern').text,'Schmal')
  $('widgetShelf').children[0].onclick()
  assert.deepEqual(titles(),['B','A','D','C'])
  $('closeWidgets').onclick()
  ctx.config={url:'second'}
  await show()
  assert.deepEqual(titles(),['A','B','C','D'])
})

test('one transformed card keeps per-source timestamps and reports renderer errors',async()=>{
  const {$,show}=dashboard([{id:'view:deployment',title:'Deployment',
    sources:['client','server','status'],inputTimes:{client:10,server:12,status:null},
    content:[['p',['Vergleich']]],updatedAt:12,stale:true,lastStatus:'render_error'}])
  await show()
  assert.equal($('widgetGrid').children.length,1)
  const card=$('widgetGrid').children[0]
  assert.equal(card.children.find(c=>c.className==='widget-stale').text,'Darstellung fehlgeschlagen')
  const body=card.children.find(c=>c.className==='widget-content')
  assert.equal(body.children[0].children[0],'Vergleich')
  assert.deepEqual(body.children[1].children.map(c=>c.text),
    ['Datenstände','client · 10','server · 12','status · Noch keine Daten'])
  assert.equal(card.children.at(-2).text,'Letzter gültiger Stand · 12')
  assert.equal(card.children.at(-1).text,'Letzte Ausführungen')
})

test('only packaged client revisions are passed to the shared widget endpoint',async()=>{
  for(const [revision,query] of [['a'.repeat(40),'?clientRevision='+'a'.repeat(40)],['@appRevision@',''],['abc','']]){
    const {$,ctx,show}=dashboard([])
    $('appVersion').dataset={revision}
    let path
    ctx.request=async route=>{path=route;return []}
    await show()
    assert.equal(path,'/widgets'+query)
  }
})

test('deployment pairs show the current device and its own distribution channel',async()=>{
  for(const android of [true,false]){
    const {$,ctx,show}=dashboard([{id:'deployment',title:'Deployment',updatedAt:10,content:[
      ['widget-status',['Server wird gebaut']],
      ['widget-android',['APK']],
      ['widget-desktop',['Desktop-Repo']],
      ['widget-pair',[
        ['p',[['client-version',['202']],['widget-distance',['1']]]],
        ['p',[['widget-distance',['0']],['widget-distance',['–']]]]
      ]]
    ]}])
    ctx.Android=android
    $('appVersion').dataset={version:'0.1.15',build:android?'201':''}
    await show()
    const card=$('widgetGrid').children[0]
    assert.equal(card.children[0].children[1].text,'Server wird gebaut')
    const body=card.children[1]
    assert.equal(body.children[0],android?'APK':'Desktop-Repo')
    const [active,published]=body.children[1].children
    assert.equal(active.children[0],android?'0.1.15 (Build 201)':'0.1.15 (Build 202)')
    assert.equal(active.children[1].text,'1 Commit zurück')
    assert.equal(published.children[0].text,'✓ Aktuell')
    assert.equal(published.children[1].text,'Unbekannt')
  }
})

test('repo actions require explicit confirmation and refresh after a single widget run',async()=>{
  for(const name of ['client','server']){
    const script=name+'-update'
    const items=[{id:'repo',title:'Deployment',updatedAt:2,
      actions:[{alias:name,script,label:'Aktualisieren',confirmation:'Push?',projects:[{id:'app',name:'App'}]}],
      content:[['h3',[name]],['widget-action',[name]],['h3',['Other']],['widget-action',['unconfigured']]]}]
    const {$,ctx,show}=dashboard(items)
    const calls=[]
    let finish,reads=0
    ctx.request=async(path,body)=>{
      if(!body){reads++;return items}
      calls.push([path,{...body}])
      return new Promise(resolve=>{finish=resolve})
    }
    await show()
    const content=()=>$('widgetGrid').children[0].children.find(n=>n.className==='widget-content')
    const start=()=>content().children[0].children[1]
    const controls=()=>content().children[1].children
    assert.equal(content().children[2].tag,'h3')
    start().onclick()
    assert.equal(controls()[0].children[1].text,'Push?')
    controls()[0].children.at(-1).children[0].onclick()
    assert.equal(calls.length,0)
    start().onclick()
    const go=controls()[0].children.at(-1).children[1]
    const done=go.onclick()
    await go.onclick()
    assert.equal(start().disabled,true)
    assert.deepEqual(calls,[['/widgets/run',{widget:'repo',action:name,project:'app'}]])
    finish({exitCode:name==='server'?0:1})
    await done
    assert.equal(reads,2)
    assert.equal(start().disabled,false)
    assert.equal(controls()[0].className,name==='server'?'widget-run-ok':'widget-stale')
    $('editWidgets').onclick()
    assert.equal(start().disabled,true)
  }
})

test('dashboard shows both distribution channels and only one local build',async()=>{
  for(const android of [true,false]){
    const {$,ctx,show}=dashboard([{id:'deployment',updatedAt:3,content:[
      ['widget-pair',[['widget-desktop',['Local']],['p',['Desktop-Repo']]]],
      ['widget-pair',[['widget-android',['Local']],['p',['APK']]]],
      ['h3',['Server']],['widget-action',['server']]
    ],actions:[{alias:'server',script:'server-update',projects:[],label:'Push'}]}])
    ctx.Android=android
    await show()
    const body=$('widgetGrid').children[0].children.find(n=>n.className==='widget-content')
    const [desktop,apk,heading]=body.children
    assert.equal(desktop.children.at(-1).children[0],'Desktop-Repo')
    assert.equal(apk.children.at(-1).children[0],'APK')
    assert.equal((android?apk:desktop).children[0],'Local')
    assert.equal((android?desktop:apk).children.length,1)
    assert.equal(heading.children[1].disabled,true)
  }
})

test('current repository stays disabled even with permission and enables after a new revision',async()=>{
  let current=true
  const {$,ctx,show}=dashboard([])
  const calls=[]
  ctx.request=async(path,body)=>{
    if(body)calls.push(body)
    return [{id:'repo',title:'Deployment',updatedAt:10,
      actions:[{alias:'server',script:'server-update',label:'Update',projects:[{id:'p',name:'P'}]}],
      content:[['h3',['Server']],[current?'widget-action-disabled':'widget-action',['server']]]}]
  }
  await show()
  const body=()=>$('widgetGrid').children[0].children.find(n=>n.className==='widget-content')
  const start=()=>body().children[0].children[1]
  assert.equal(start().disabled,true)
  start().onclick()
  assert.equal(body().children[1].children.length,0)
  current=false
  await $('refreshWidgets').onclick()
  assert.equal(start().disabled,false)
  start().onclick()
  assert.equal(body().children[1].children[0].className,'widget-confirm')
  assert.deepEqual(calls,[])
})

test('explicit projectless widget action confirms without attaching the current project or chat',async()=>{
  const items=[{id:'view:status',title:'Status',updatedAt:2,
    actions:[{alias:'check',script:'probe',label:'Prüfen',confirmation:'Start?',projects:[],projectless:true}],
    content:[['h3',['Status']],['widget-action',['check']]]}]
  const {$,ctx,show}=dashboard(items)
  ctx.current='active'
  const posts=[]
  ctx.request=async(path,body)=>{
    if(!body)return items
    posts.push([path,{...body}])
    return {exitCode:0}
  }
  await show()
  const content=$('widgetGrid').children[0].children.find(n=>n.className==='widget-content')
  content.children[0].children[1].onclick()
  const panel=content.children[1].children[0]
  assert.equal(panel.children[2].text,'Ohne Projekt')
  assert.equal(posts.length,0)
  await panel.children.at(-1).children[1].onclick()
  assert.deepEqual(posts,[['/widgets/run',{widget:'view:status',action:'check',project:null}]])
})
