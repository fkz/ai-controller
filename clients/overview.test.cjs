const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const source=require('node:fs').readFileSync(__dirname+'/ui/app.js','utf8')

test('questions and unread results lead active and idle chats',()=>{
  const storage=new Map()
  const context={
    config:{url:'controller'},actions:new Map(),steps:{sending:'sending'},
    document:{hidden:true},files:false,usage:false,renderTree(){},
    localStorage:{getItem:key=>storage.get(key),setItem:(key,value)=>storage.set(key,value)}
  }
  const {chatRow,markRead}=vm.runInNewContext(
    source.slice(source.indexOf('const seen='),source.indexOf('function chatButton'))+
    '({chatRow,markRead})',context)
  const p={id:'one'}, c={id:'main',completedAt:1}
  assert.equal(chatRow(p,{id:'empty'}).rank,2)
  assert.equal(chatRow(p,{...c,progress:{}}).rank,1)
  assert.equal(chatRow(p,{...c,progress:{question:{}}}).rank,0)
  markRead(p,c)
  assert.equal(chatRow(p,c).rank,0)
  context.document.hidden=false
  markRead(p,c)
  assert.equal(chatRow(p,c).rank,2)
  assert.equal(chatRow({id:'two'},c).rank,0)
  assert.equal(chatRow(p,{...c,completedAt:2}).rank,0)
})

test('latest replies first within each priority, empty chats last',()=>{
  const compare=vm.runInNewContext(
    source.slice(source.indexOf('function compareChats'),source.indexOf('function latestReply'))+'compareChats')
  const rows=[[2,null],[1,8],[0,2],[2,10],[0,5],[1,9],[2,6]]
    .map(([rank,lastReplyAt])=>({rank,c:{lastReplyAt}}))
  assert.deepEqual(rows.sort(compare).map(row=>row.c.lastReplyAt),[5,2,9,8,10,6,null])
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

  const withTime=chatButton({p:{id:'one',name:'Proj'},c:{id:'main',name:'Hauptchat',agent:'antigravity',lastReplyAt:123},rank:0,label:'Ungelesen'})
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
