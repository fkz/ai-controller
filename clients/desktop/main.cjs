const {app,safeStorage,BrowserWindow,dialog,ipcMain,shell}=require('electron')
const path=require('node:path')
const {pipeline}=require('node:stream/promises')
const fs=require('node:fs')
const http=require('node:http'),https=require('node:https')
function credentials({vault,data}){
  const file=path.join(app.getPath('userData'),'ai-controller.credentials')
  if(vault==='forget')return fs.rmSync(file,{force:true})
  if(vault==='load'&&!fs.existsSync(file))return null
  if(!safeStorage.isEncryptionAvailable()||
     (process.platform==='linux'&&safeStorage.getSelectedStorageBackend()==='basic_text'))
    throw Error('Kein sicherer Schlüsselbund verfügbar')
  if(vault==='load')return JSON.parse(safeStorage.decryptString(fs.readFileSync(file)))
  if(vault!=='save')throw Error('Unbekannte Aktion')
  const temp=file+'.'+process.pid
  fs.writeFileSync(temp,safeStorage.encryptString(JSON.stringify(data)),{mode:0o600})
  fs.renameSync(temp,file)
}
function request({url,token,body,path:route,download}){
  const base=new URL(url)
  if((base.protocol!=='https:'&&!(base.protocol==='http:'&&['127.0.0.1','localhost','[::1]'].includes(base.hostname)))
     ||base.origin!==url||!/^\/projects(\/|$)/.test(route))throw Error('HTTPS oder lokales HTTP verwenden')
  return new Promise((resolve,reject)=>{
    const client=base.protocol==='https:'?https:http
    const req=client.request(url+route,{method:body?'POST':'GET',headers:{
      Authorization:'Bearer '+token,'Content-Type':'application/json'}},res=>{
      async function consume(){
        if(res.statusCode===200&&download){
          const {filePath}=await dialog.showSaveDialog({defaultPath:path.basename(download)})
          if(!filePath){res.destroy();return}
          await pipeline(res,fs.createWriteStream(filePath))
          return
        }
        let text=''
        res.setEncoding('utf8')
        for await(const part of res)text+=part
        if(res.statusCode===401)throw Error('Controller-Token ungültig')
        const status='HTTP '+res.statusCode
        if(!text.trim())throw Error(status+' – Leere Antwort vom Controller')
        let result
        try{result=JSON.parse(text)}
        catch{throw Error(status+' – Ungültige JSON-Antwort vom Controller')}
        if(res.statusCode>=300)throw Error(result?.error?status+' '+result.error:status)
        return result
      }
      consume().then(resolve,reject)
    })
    req.setTimeout(3600000,()=>req.destroy(new Error('Zeitüberschreitung')))
    req.on('error',reject)
    req.end(body?JSON.stringify(body):undefined)
  })
}
app.whenReady().then(()=>{
  const win=new BrowserWindow({title:'AI Controller',width:1160,height:800,minWidth:380,minHeight:520,
    backgroundColor:'#14171c',autoHideMenuBar:true,webPreferences:{
      preload:path.join(__dirname,'preload.cjs'),sandbox:true,contextIsolation:true,nodeIntegration:false}})
  win.webContents.setWindowOpenHandler(()=>({action:'deny'}))
  win.webContents.on('will-navigate',e=>e.preventDefault())
  win.webContents.session.setPermissionRequestHandler((wc,permission,done,details)=>{
    done(wc===win.webContents && permission==='media' && details.isMainFrame!==false && wc.getURL().startsWith('file:') &&
      details.mediaTypes?.length===1 && details.mediaTypes[0]==='audio')
  })
  ipcMain.handle('controller',(e,input)=>{
    if(e.senderFrame!==win.webContents.mainFrame)throw Error('Unbekannter Absender')
    if(input.vault)return credentials(input)
    if(input.external){
      const url=new URL(input.external)
      if(!["https:","http:"].includes(url.protocol))throw Error("Ungültiger Link")
      return shell.openExternal(url.href)
    }
    return input.login?shell.openExternal('https://auth.openai.com/codex/device'):request(input)
  })
  win.loadFile(path.join(__dirname,'../ui/index.html'))
})
app.on('window-all-closed',()=>app.quit())
