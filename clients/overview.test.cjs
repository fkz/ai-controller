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
