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

test('settings navigate to details on mobile and retain list on desktop',()=>{
  const fields={}
  const $=id=>fields[id]??={classList:{add(){}},showModal(){this.open=true},setAttribute(){}}
  const media={matches:false,addEventListener(_,fn){this.resize=fn}}
  let shownErrors=0
  vm.runInNewContext(part('const wideSettings=', 'let saved'),{$,matchMedia:()=>media,config:{},showDiagnostics(){},showErrors(){shownErrors++}})
  $('settings').onclick()
  assert.equal($('settingsDetail').hidden,true)
  $('versionsTab').onclick()
  assert.equal($('settingsTabs').hidden,true)
  assert.equal($('versions').hidden,false)
  $('settingsBack').onclick()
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
})
