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

test('worktree scope helpers highlight active chat, name other worktrees and strip display prefix',()=>{
  const ctx=vm.createContext({})
  vm.runInContext(part('function formatBytes','let fileBrowser='),ctx)
  const proj={
    id:'p1',
    chats:[
      {id:'main',name:'Hauptchat',lastReplyAt:100},
      {id:'436589ea13ed4105b8979e9a9f276f43',name:'Dateien verbessern',lastReplyAt:300},
      {id:'99887766554433221100aabbccddeeff',name:'Tests schreiben',lastReplyAt:250},
      {id:'11112222333344445555666677778888',name:'Alter Entwurf',archived:true,lastReplyAt:400},
    ],
  }
  const allFiles={
    'README.md':{size:10},
    'worktrees/436589ea13ed4105b8979e9a9f276f43/ai-controller/api.py':{size:200},
    'worktrees/99887766554433221100aabbccddeeff/docs/test.md':{size:50},
    'worktrees/11112222333344445555666677778888/old.txt':{size:12},
    'worktrees/deadbeef12345678/orphan.txt':{size:8},
  }
  const activeId='436589ea13ed4105b8979e9a9f276f43'
  const scopes=ctx.buildWorktreeScopes(proj,activeId,null,allFiles)
  assert.equal(scopes.active.id,activeId)
  assert.equal(scopes.active.label,'Dateien verbessern')
  assert.equal(scopes.active.isActive,true)
  assert.equal(scopes.active.badge,'Aktiver Chat')
  assert.equal(scopes.hasOtherWorktrees,true)
  assert.deepEqual(
    Array.from(scopes.others,s=>[s.id,s.label,s.archived,s.isKnownChat]),
    [
      ['main','Hauptchat',false,true],
      ['99887766554433221100aabbccddeeff','Tests schreiben',false,true],
      ['11112222333344445555666677778888','Alter Entwurf',true,true],
      ['deadbeef12345678','Worktree deadbeef…',false,false],
    ]
  )
  assert.equal(scopes.allScope.id,'all')

  // Scoped display strips worktrees/<cid>/ prefix while preserving realPath
  const scopedActive=ctx.scopeFilesForDisplay(allFiles,activeId)
  assert.deepEqual(Object.keys(scopedActive.displayFiles),['ai-controller/api.py'])
  assert.equal(
    scopedActive.displayFiles['ai-controller/api.py'].realPath,
    'worktrees/436589ea13ed4105b8979e9a9f276f43/ai-controller/api.py'
  )

  const scopedMain=ctx.scopeFilesForDisplay(allFiles,'main')
  assert.deepEqual(Object.keys(scopedMain.displayFiles),['README.md'])

  // All-mode file tree prioritizes active worktree first and filters by chat name
  const dirMeta=dirPath=>ctx.worktreeFolderInfo(dirPath,proj,activeId)
  const treeAll=ctx.buildFileTree(allFiles,'',dirMeta)
  const wtDir=treeAll.sortedDirs.find(d=>d.name==='worktrees')
  assert.equal(wtDir.sortedDirs[0].name,activeId)
  assert.equal(dirMeta('worktrees/'+activeId).label,'Dateien verbessern')
  assert.equal(dirMeta('worktrees/'+activeId).isActive,true)

  const byChatName=ctx.buildFileTree(allFiles,'tests schreiben',dirMeta)
  assert.equal(byChatName.count,1)
  assert.equal(byChatName.sortedDirs[0].sortedDirs[0].name,'99887766554433221100aabbccddeeff')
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

test('historyNodes renders script run and denial audit events cleanly',()=>{
  const el=(tag,text,cls='')=>({tag,text,cls,dataset:{},children:[],append(...xs){this.children.push(...xs)}})
  const ctx=vm.createContext({el,renderMessage(){},setInterval(){},document:{querySelectorAll:()=>[]}})
  vm.runInContext(part('function messageTime','function show(data'),ctx)
  const nodes=ctx.historyNodes([
    {seq:1,time:100,event:{scriptDecision:'denied',scriptName:'deploy-prod'}},
    {seq:2,time:101,event:{scriptRun:{name:'deploy-prod',target:'controller',exitCode:0,timedOut:false,durationMs:1460}}},
    {seq:3,time:102,event:{scriptRun:{name:'build-worker',target:'worker',exitCode:null,timedOut:true,durationMs:5000}}},
    {seq:4,time:103,event:{cronTrigger:{job:'disk-watch',script:'check-disk',source:'cron'}}},
    {seq:5,time:104,event:{cronTrigger:{job:null,script:'manual-check',source:'manual'}}},
  ],{querySelectorAll:()=>[]})
  assert.equal(nodes.length,5)
  assert.equal(nodes[0].text,'Skript-Ausführung für „deploy-prod“ abgelehnt')
  assert.equal(nodes[1].text,'Skript „deploy-prod“ (Controller) · Exit 0 · 1,5 s')
  assert.equal(nodes[2].text,'Skript „build-worker“ (Worker-VM) · Zeitüberschreitung · 5,0 s')
  assert.equal(nodes[3].text,'Ausgelöst durch Cron-Job „disk-watch“ (Skript „check-disk“)')
  assert.equal(nodes[4].text,'Ausgelöst durch Skript „manual-check“')
})

test('scriptSecretEnvName and parseScriptArgs format env vars and split quoted args',()=>{
  const ctx=vm.createContext({})
  vm.runInContext(part('function scriptSecretEnvName','function renderScriptCodePreview'),ctx)
  assert.equal(ctx.scriptSecretEnvName('deploy-token'),'AI_SECRET_DEPLOY_TOKEN')
  assert.equal(ctx.scriptSecretEnvName('prod.env'),'AI_SECRET_PROD_ENV')
  assert.equal(ctx.scriptSecretEnvName('123key'),'AI_SECRET_S_123KEY')
  assert.deepEqual(Array.from(ctx.parseScriptArgs('')),[])
  assert.deepEqual(
    Array.from(ctx.parseScriptArgs('staging --tag "v1.2.3 beta" \'no $expand\'')),
    ['staging','--tag','v1.2.3 beta','no $expand']
  )
})

test('formatRunSource and formatRunStatusBadge format cron and script run statuses',()=>{
  const ctx=vm.createContext({})
  vm.runInContext(part('function formatRunTimestamp','function openTriggeredChat'),ctx)
  assert.equal(ctx.formatRunSource('cron','nightly'),'Cron · nightly')
  assert.equal(ctx.formatRunSource('agent',null),'Agent')
  assert.equal(ctx.formatRunSource('manual',null),'Manuell')
  assert.equal(ctx.formatRunSource('manual','nightly'),'Manuell · nightly')
  assert.deepEqual({...ctx.formatRunStatusBadge({status:'completed',exitCode:0})},{text:'Exit 0',cls:'ok'})
  assert.deepEqual({...ctx.formatRunStatusBadge({status:'failed',exitCode:2})},{text:'Exit 2',cls:'err'})
  assert.deepEqual({...ctx.formatRunStatusBadge({status:'timeout',timedOut:true})},{text:'Zeitüberschreitung',cls:'err'})
  assert.deepEqual({...ctx.formatRunStatusBadge({status:'running'})},{text:'Läuft …',cls:'running'})
  assert.deepEqual({...ctx.formatRunStatusBadge({status:'error'})},{text:'Fehler',cls:'err'})
})
