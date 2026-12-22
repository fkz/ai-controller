const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')
const source=fs.readFileSync(__dirname+'/ui/app.js','utf8')
const part=(from,to)=>source.slice(source.indexOf(from),source.indexOf(to,source.indexOf(from)))

test('formatBytes and fileBadge format sizes and extensions cleanly',()=>{
  const ctx=vm.createContext({})
  vm.runInContext(part('function formatBytes','let fileBrowser='),ctx)
  assert.equal(ctx.formatBytes(0),'0 B')
  assert.equal(ctx.formatBytes(512),'512 B')
  assert.equal(ctx.formatBytes(1536),'1,5 KB')
  assert.equal(ctx.formatBytes(20480),'20 KB')
  assert.equal(ctx.formatBytes(2.5*1048576),'2,5 MB')
  assert.equal(ctx.fileBadge('docs/README.md'),'MD')
  assert.equal(ctx.fileBadge('img/logo.PNG'),'IMG')
  assert.equal(ctx.fileBadge('src/app.py'),'PY')
  assert.equal(ctx.fileBadge('Makefile'),'FILE')
})

test('buildFileTree groups directories, sorts folders first and filters by query',()=>{
  const ctx=vm.createContext({})
  vm.runInContext(part('function formatBytes','let fileBrowser='),ctx)
  const files={
    'zebra.txt':{size:10},
    'src/z.js':{size:20},
    'src/a.js':{size:30},
    'docs/guide.md':{size:40},
    'alpha.txt':{size:5},
  }
  const tree=ctx.buildFileTree(files,'')
  assert.equal(tree.count,5)
  assert.deepEqual(Array.from(tree.sortedDirs,d=>d.name),['docs','src'])
  assert.deepEqual(Array.from(tree.files,f=>f.name),['alpha.txt','zebra.txt'])
  assert.deepEqual(Array.from(tree.sortedDirs[1].files,f=>f.name),['a.js','z.js'])

  const filtered=ctx.buildFileTree(files,'guide')
  assert.equal(filtered.count,1)
  assert.deepEqual(Array.from(filtered.sortedDirs,d=>d.name),['docs'])
  assert.equal(filtered.files.length,0)
})

test('historyNodes renders secret grant and denial audit events safely',()=>{
  const el=(tag,text,cls='')=>({tag,text,cls,dataset:{},children:[],append(...xs){this.children.push(...xs)}})
  const ctx=vm.createContext({el,renderMessage(){},setInterval(){},document:{querySelectorAll:()=>[]}})
  vm.runInContext(part('function messageTime','function show(data'),ctx)
  const nodes=ctx.historyNodes([
    {seq:1,time:100,event:{secretDecision:'granted',secretName:'github-token'}},
    {seq:2,time:101,event:{secretDecision:'denied',secretName:'prod-key'}},
  ],{querySelectorAll:()=>[]})
  assert.equal(nodes.length,2)
  assert.equal(nodes[0].text,'Secret „github-token“ freigegeben (/home/runner/.secrets/github-token)')
  assert.equal(nodes[1].text,'Secret-Anfrage für „prod-key“ abgelehnt')
})
