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
