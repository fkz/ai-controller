const test=require('node:test')
const assert=require('node:assert/strict')
const http=require('node:http')
const fs=require('node:fs')
const vm=require('node:vm')

test('desktop controller responses',async t=>{
  const app={whenReady:()=>({then(){}}),on(){}}
  const request=vm.runInNewContext(
    fs.readFileSync(require.resolve('./desktop/main.cjs'),'utf8')+'\nrequest',
    {URL,require:name=>name==='electron'?{app}:require(name)})
  let status,body
  const server=http.createServer((req,res)=>res.writeHead(status).end(body))
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  t.after(()=>server.close())
  function respond(code,text){
    status=code
    body=text
    return request({url:'http://127.0.0.1:'+server.address().port,path:'/projects'})
  }
  assert.equal((await respond(200,'{"ok":true}')).ok,true)
  await assert.rejects(respond(401,''),/Controller-Token ungültig/)
  await assert.rejects(respond(403,'{"error":"denied"}'),/HTTP 403 denied/)
  await assert.rejects(respond(502,''),/HTTP 502.*Leere Antwort/)
  await assert.rejects(respond(503,'<html>'),/HTTP 503.*Ungültige JSON/)
  await assert.rejects(respond(200,'  '),/HTTP 200.*Leere Antwort/)
  await assert.rejects(respond(200,'{"ok":'),/HTTP 200.*Ungültige JSON/)
})
