const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')
const source=fs.readFileSync(__dirname+'/ui/app.js','utf8')

function makeNode(tag,text='',cls=''){
  const node={
    tag,text,textContent:text,cls,className:cls,dataset:{},attrs:{},children:[],
    checked:false,disabled:false,required:false,type:'',name:'',value:'',
    append(...items){
      for(const it of items)this.children.push(typeof it==='string'?{tag:'#text',text:it,children:[]}:it)
    },
    replaceChildren(...items){this.children=[];this.append(...items)},
    setAttribute(k,v){this.attrs[k]=v},
    querySelector(sel){
      if(sel==='input:checked'){
        const stack=[...this.children]
        while(stack.length){
          const cur=stack.shift()
          if(cur.tag==='input'&&cur.checked)return cur
          if(cur.children)stack.push(...cur.children)
        }
      }
      return null
    }
  }
  return node
}

function collect(node,pred,out=[]){
  if(pred(node))out.push(node)
  for(const ch of node.children||[])collect(ch,pred,out)
  return out
}

test('renderPermissionQuestion renders structured card without raw JSON dump and submits choice',async()=>{
  const calls=[]
  let refreshed=0
  const context=vm.createContext({
    el:(tag,text,cls)=>makeNode(tag,text,cls),
    request:async(path,body)=>{calls.push({path,body})},
    refresh:()=>{refreshed++}
  })
  const start=source.indexOf('function renderPermissionQuestion')
  vm.runInContext(source.slice(source.indexOf('function appendDecisionField'),source.indexOf('function renderSecretQuestion')),context)
  const end=source.indexOf('function renderScriptQuestion',start)
  vm.runInContext(source.slice(start,end),context)

  const form=makeNode('form')
  const q={
    id:'perm-1',
    chatId:'main',
    permission:true,
    permissionSummary:'Run command: git fetch origin',
    permissionRequest:{
      title:'Run command',
      kind:'command',
      summary:'Fetch latest commits',
      command:'git fetch origin',
      cwd:'/home/runner/workspace',
      bypassSandbox:true,
      locations:['/home/runner/workspace/.git'],
      review:{decision:'ask',reason:'Netzwerkzugriff außerhalb der Sandbox.'},
      rawDetails:'{"rawInput":{"CommandLine":"git fetch origin"}}'
    },
    fields:{
      permission:{
        title:'Run command\ngit fetch origin',
        oneOf:[
          {const:'once',title:'Einmal erlauben',description:'Allow once'},
          {const:'proj-1',title:'Befehle mit „git fetch“ für dieses Projekt erlauben',description:'Gilt für alle Chats.'}
        ]
      }
    }
  }
  context.renderPermissionQuestion(form,{id:'p1'},q,'Antigravity')

  // Header shows kind pill and sandbox warning pill.
  const pills=collect(form,n=>n.cls&&n.cls.includes('secret-pill'))
  assert.deepEqual(pills.map(p=>p.text),['Befehl','Ohne Sandbox'])

  // Command rendered in a dedicated code block, not inside a JSON legend.
  assert.equal(collect(form,n=>n.tag==='legend').length,0)
  const cmdBlock=collect(form,n=>n.cls==='perm-command')[0]
  assert.ok(cmdBlock)
  assert.equal(cmdBlock.children[0].text,'git fetch origin')

  // Reviewer explanation is shown prominently.
  const note=collect(form,n=>n.cls==='perm-review-note')[0]
  assert.ok(note)
  assert.ok(note.children.some(c=>c.text==='Netzwerkzugriff außerhalb der Sandbox.'))

  // Raw JSON is tucked into a collapsed <details> element.
  const rawDetails=collect(form,n=>n.tag==='details'&&n.cls==='perm-raw-details')[0]
  assert.ok(rawDetails)
  assert.equal(rawDetails.open,undefined)
  assert.equal(rawDetails.children[0].text,'Technische Details (JSON)')

  // First option ("Einmal erlauben") is pre-selected; submitting sends accept.
  const radios=collect(form,n=>n.tag==='input'&&n.type==='radio')
  assert.equal(radios.length,2)
  assert.equal(radios[0].checked,true)
  assert.equal(radios[1].checked,false)

  collect(form,n=>n.tag==='textarea')[0].value='  Bitte lokal bleiben. '
  await collect(form,n=>n.text==='Ablehnen')[0].onclick()
  assert.deepEqual(JSON.parse(JSON.stringify(calls.pop().body)),{
    id:'perm-1',chatId:'main',action:'cancel',content:{},reason:'Bitte lokal bleiben.'
  })
  refreshed=0
  context.renderPermissionQuestion(form,{id:'p1'},q,'Antigravity')
  collect(form,n=>n.tag==='textarea')[0].value='Nur für dieses Projekt'
  const updated=collect(form,n=>n.type==='radio')
  // Switch to project scope and submit.
  updated[0].checked=false
  updated[1].checked=true
  form.onsubmit({preventDefault(){}})
  await new Promise(r=>setImmediate(r))
  assert.deepEqual(JSON.parse(JSON.stringify(calls)),[{
    path:'/p1/answer',
    body:{id:'perm-1',chatId:'main',action:'accept',reason:'Nur für dieses Projekt',content:{permission:'proj-1'}}
  }])
  assert.equal(refreshed,1)
})
