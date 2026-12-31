const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const source=require('node:fs').readFileSync(__dirname+'/ui/app.js','utf8')
const part=(from,to)=>source.slice(source.indexOf(from),source.indexOf(to,source.indexOf(from)))

test('Android checks on startup, offers only newer builds and retries after failure',async()=>{
  const fields={}
  const $=id=>fields[id]??={}
  let code=26,installed
  const transport=async input=>{
    if(input.version)return {name:'0.1.4',code:25}
    if(input.installUpdate){installed=input.installUpdate;return}
    if(!code)throw Error('offline')
    return {name:'0.1.4',code}
  }
  vm.runInNewContext(part('if(window.Android){','function el('),{$,window:{Android:{}},transport})
  await new Promise(resolve=>setImmediate(resolve))
  assert.equal($('updateNotice').hidden,false)
  assert.equal(installed,undefined)
  await $('installUpdate').onclick()
  assert.equal(installed,26)
  assert.equal($('updateNotice').hidden,true)
  assert.equal($('installUpdate').hidden,true)
  assert.match($('updateStatus').textContent,/Update installiert/)
  for(code of [25,24,0]){
    await $('checkUpdate').onclick()
    assert.equal($('installUpdate').hidden,true)
    assert.equal($('checkUpdate').disabled,false)
  }
  assert.equal($('updateStatus').textContent,'offline')
  code=27
  await $('checkUpdate').onclick()
  assert.equal($('installUpdate').hidden,false)
})

test('Android waits for the installer, blocks duplicate updates and allows retry after cancellation',async()=>{
  const fields={}
  const $=id=>fields[id]??={}
  let installs=0,cancel
  const transport=async input=>{
    if(input.version)return {name:'0.1.4',code:25}
    if(input.checkUpdate)return {name:'0.1.4',code:26}
    if(++installs===1)return new Promise((_,reject)=>{cancel=reject})
  }
  vm.runInNewContext(part('if(window.Android){','function el('),{$,window:{Android:{}},transport})
  await new Promise(resolve=>setImmediate(resolve))
  const pending=$('installUpdate').onclick()
  for(const id of ['checkUpdate','installUpdate','updateNotice'])assert.equal($(id).disabled,true)
  await $('installUpdate').onclick()
  assert.equal(installs,1)
  cancel(Error('Installation abgebrochen.'))
  await pending
  assert.equal($('updateStatus').textContent,'Installation abgebrochen.')
  for(const id of ['checkUpdate','installUpdate','updateNotice'])assert.equal($(id).disabled,false)
  assert.equal($('installUpdate').hidden,false)
  await $('installUpdate').onclick()
  assert.equal(installs,2)
})

test('settings navigate to details on mobile and retain list on desktop',()=>{
  const fields={}
  const document={querySelector:()=>null,addEventListener(){}}
  const $=id=>fields[id]??={
    id,classList:{add(value){this.value=value}},showModal(){this.open=true},close(){this.open=false},
    setAttribute(k,v){this[k]=v},focus(){document.activeElement=this},
    contains:node=>node?.id.endsWith('Tab'),
    querySelector:()=>Object.values(fields).find(f=>f['aria-pressed']==='true')
  }
  const media={matches:false,addEventListener(_,fn){this.resize=fn}}
  let shownErrors=0
  const ctx=vm.createContext({$,window:{},document,matchMedia:()=>media,config:{},showDiagnostics(){},showErrors(){shownErrors++}})
  vm.runInContext(part('const wideSettings=', 'let saved'),ctx)
  vm.runInContext(part('window.chatOverviewBack=',"$('title').onclick"),ctx)
  $('settings').onclick()
  assert.equal($('connection').classList.value,'settings-view')
  assert.equal(document.activeElement,$('connectionTab'))
  assert.equal($('settingsDetail').hidden,true)
  $('versionsTab').onclick()
  assert.equal($('settingsTabs').hidden,true)
  assert.equal($('versions').hidden,false)
  assert.equal(document.activeElement,$('settingsBack'))
  $('settingsBack').onclick()
  assert.equal(document.activeElement,$('versionsTab'))
  $('versionsTab').onclick()
  assert.equal(ctx.window.chatOverviewBack(),true)
  assert.equal($('connection').open,true)
  assert.equal($('settingsDetail').hidden,true)
  assert.equal(ctx.window.chatOverviewBack(),true)
  assert.equal($('connection').open,false)
  $('settings').onclick()
  assert.equal($('settingsTabs').hidden,false)
  media.matches=true
  media.resize()
  $('errorsTab').onclick()
  assert.equal($('settingsTabs').hidden,false)
  assert.equal($('errors').hidden,false)
  assert.equal($('join').hidden,true)
  assert.ok(shownErrors>0)
  $('accountTab').onclick()
  assert.equal($('settingsTabs').hidden,false)
  assert.equal($('accountSettings').hidden,false)
  assert.equal($('join').hidden,true)
  $('connectionTab').onclick()
  $('address').focus()
  $('settingsDetail').scrollTop=95
  media.matches=false
  media.resize()
  assert.equal(document.activeElement,$('address'))
  assert.equal($('settingsDetail').scrollTop,95)
  $('connection').oncancel({preventDefault(){}})
  assert.equal($('settingsDetail').hidden,true)
  $('errorsTab').onclick()
  assert.equal($('settingsDetail').scrollTop,0)
  $('cancel').onclick()
  assert.equal($('connection').open,false)
  media.matches=true
  ctx.openSettings('scriptsSettings')
  assert.equal(document.activeElement,$('scriptsSettingsTab'))
  assert.equal($('settingsBack').hidden,true)
  ctx.window.chatOverviewBack()
  assert.equal($('connection').open,false)
})
