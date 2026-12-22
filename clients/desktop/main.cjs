const {app,safeStorage,BrowserWindow,dialog,ipcMain,shell,Notification,nativeImage}=require('electron')
const {Buffer}=require('node:buffer')
const crypto=require('node:crypto')
const path=require('node:path')
const {pipeline}=require('node:stream/promises')
const fs=require('node:fs')
const http=require('node:http'),https=require('node:https')
const MAX_IMAGE_BYTES=10*1024*1024
const IMAGE_EXT={'image/png':'png','image/jpeg':'jpg','image/webp':'webp','image/gif':'gif'}
function sniffImage(buf){
  if(!buf||buf.length<12)return null
  if(buf[0]===0x89&&buf[1]===0x50&&buf[2]===0x4e&&buf[3]===0x47&&buf[4]===0x0d&&buf[5]===0x0a&&buf[6]===0x1a&&buf[7]===0x0a)return 'image/png'
  if(buf[0]===0xff&&buf[1]===0xd8&&buf[2]===0xff)return 'image/jpeg'
  if(buf.subarray(0,6).toString('ascii')==='GIF87a'||buf.subarray(0,6).toString('ascii')==='GIF89a')return 'image/gif'
  if(buf.subarray(0,4).toString('ascii')==='RIFF'&&buf.subarray(8,12).toString('ascii')==='WEBP')return 'image/webp'
  return null
}
function validImageId(id){return typeof id==='string'&&/^[0-9a-f]{32}$/.test(id)}
function imageDir(){
  const dir=path.join(app.getPath('userData'),'images')
  fs.mkdirSync(dir,{recursive:true,mode:0o700})
  return dir
}
function readImageIndex(){
  const file=path.join(imageDir(),'index.json')
  if(!fs.existsSync(file))return []
  try{const parsed=JSON.parse(fs.readFileSync(file,'utf8'));return Array.isArray(parsed)?parsed:[]}
  catch{return []}
}
function writeImageIndex(items){
  const file=path.join(imageDir(),'index.json')
  const tmp=file+'.'+process.pid+'.'+crypto.randomBytes(4).toString('hex')
  fs.writeFileSync(tmp,JSON.stringify(items),{mode:0o600})
  fs.renameSync(tmp,file)
}
function cleanImageName(raw,mime){
  const base=typeof raw==='string'?path.basename(raw.replace(/\\/g,'/')).replace(/[\x00-\x1f]/g,'').trim().slice(0,128):''
  return (!base||base==='.'||base==='..')?'bild.'+(IMAGE_EXT[mime]||'jpg'):base
}
function imageEntryWithThumb(meta){
  const thumbFile=path.join(imageDir(),meta.id+'.thumb')
  let thumb=null
  if(fs.existsSync(thumbFile)){
    const mime=meta.thumbMime||'image/jpeg'
    thumb='data:'+mime+';base64,'+fs.readFileSync(thumbFile).toString('base64')
  }else{
    const bin=path.join(imageDir(),meta.id+'.bin')
    if(fs.existsSync(bin))thumb='data:'+meta.mimeType+';base64,'+fs.readFileSync(bin).toString('base64')
  }
  return {...meta,thumb}
}
function importImageBuffer(buf,rawName){
  if(!buf||!buf.length)throw Error('Leere Bilddatei')
  if(buf.length>MAX_IMAGE_BYTES)throw Error('Bild ist zu groß (max. 10 MB)')
  const mime=sniffImage(buf)
  if(!mime)throw Error('Ungültiges Bildformat (PNG, JPEG, WebP oder GIF erwartet)')
  const id=crypto.randomBytes(16).toString('hex')
  const dir=imageDir()
  const name=cleanImageName(rawName,mime)
  fs.writeFileSync(path.join(dir,id+'.bin'),buf,{mode:0o600})
  let thumbMime=mime
  try{
    if(nativeImage?.createFromBuffer){
      const img=nativeImage.createFromBuffer(buf)
      if(!img.isEmpty()){
        const {width,height}=img.getSize()
        const scaled=Math.max(width,height)>256
          ?img.resize(width>=height?{width:256}:{height:256})
          :img
        const jpg=scaled.toJPEG(75)
        if(jpg?.length){
          fs.writeFileSync(path.join(dir,id+'.thumb'),jpg,{mode:0o600})
          thumbMime='image/jpeg'
        }
      }
    }
  }catch{}
  const meta={id,name,mimeType:mime,size:buf.length,addedAt:Math.floor(Date.now()/1000),thumbMime}
  const index=readImageIndex()
  index.unshift(meta)
  writeImageIndex(index)
  return imageEntryWithThumb(meta)
}
function getLocalImage(id){
  if(!validImageId(id))throw Error('Ungültige Bild-ID')
  const meta=readImageIndex().find(item=>item.id===id)
  const file=path.join(imageDir(),id+'.bin')
  if(!meta||!fs.existsSync(file))throw Error('Bild im App-Bereich nicht gefunden')
  return {meta,file}
}
async function manageImages(win,input){
  const action=input.images
  if(action==='pendingShared')return []
  if(action==='list'){
    const dir=imageDir()
    return readImageIndex()
      .filter(item=>validImageId(item.id)&&fs.existsSync(path.join(dir,item.id+'.bin')))
      .map(imageEntryWithThumb)
  }
  if(action==='delete'){
    if(!validImageId(input.id))return {ok:true}
    const dir=imageDir()
    fs.rmSync(path.join(dir,input.id+'.bin'),{force:true})
    fs.rmSync(path.join(dir,input.id+'.thumb'),{force:true})
    writeImageIndex(readImageIndex().filter(item=>item.id!==input.id))
    return {ok:true}
  }
  if(action==='import'){
    if(typeof input.data!=='string')throw Error('Ungültige Bilddaten')
    return importImageBuffer(Buffer.from(input.data,'base64'),input.name)
  }
  if(action==='pick'){
    const {canceled,filePaths}=await dialog.showOpenDialog(win,{
      properties:['openFile','multiSelections'],
      filters:[{name:'Bilder',extensions:['png','jpg','jpeg','webp','gif']}]
    })
    if(canceled||!filePaths?.length)return []
    const imported=[]
    let lastError=null
    for(const filePath of filePaths){
      try{imported.push(importImageBuffer(fs.readFileSync(filePath),path.basename(filePath)))}
      catch(err){lastError=err}
    }
    if(!imported.length&&lastError)throw lastError
    return imported
  }
  throw Error('Unbekannte Bildaktion')
}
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
function request({url,token,body,path:route,download,uploadImage,binaryDataUrl}){
  const base=new URL(url)
  if((base.protocol!=='https:'&&!(base.protocol==='http:'&&['127.0.0.1','localhost','[::1]'].includes(base.hostname)))
     ||base.origin!==url||!/^\/projects(\/|$)/.test(route))throw Error('HTTPS oder lokales HTTP verwenden')
  let uploadBuf=null,headers={Authorization:'Bearer '+token}
  if(uploadImage){
    const {meta,file}=getLocalImage(uploadImage)
    uploadBuf=fs.readFileSync(file)
    headers['Content-Type']=meta.mimeType
    headers['Content-Length']=String(uploadBuf.length)
    headers['X-Image-Name']=encodeURIComponent(meta.name||'bild')
  }else if(body){
    headers['Content-Type']='application/json'
  }
  return new Promise((resolve,reject)=>{
    const client=base.protocol==='https:'?https:http
    const req=client.request(url+route,{method:(body||uploadImage)?'POST':'GET',headers},res=>{
      async function consume(){
        if(res.statusCode===200&&download){
          const {filePath}=await dialog.showSaveDialog({defaultPath:path.basename(download)})
          if(!filePath){res.destroy();return}
          await pipeline(res,fs.createWriteStream(filePath))
          return
        }
        if(res.statusCode===200&&binaryDataUrl){
          const mime=(res.headers['content-type']||'').split(';',1)[0].trim().toLowerCase()
          if(!mime.startsWith('image/'))throw Error('Ungültiger Bildinhalt')
          const chunks=[]
          let total=0
          for await(const part of res){
            total+=part.length
            if(total>MAX_IMAGE_BYTES){res.destroy();throw Error('Bild zu groß')}
            chunks.push(part)
          }
          return {dataUrl:'data:'+mime+';base64,'+Buffer.concat(chunks).toString('base64')}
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
    req.end(uploadBuf||(body?JSON.stringify(body):undefined))
  })
}
app.whenReady().then(()=>{
  const win=new BrowserWindow({title:'AI Controller',width:1160,height:800,minWidth:380,minHeight:520,
    backgroundColor:'#ffffff',autoHideMenuBar:true,webPreferences:{
      preload:path.join(__dirname,'preload.cjs'),sandbox:true,contextIsolation:true,nodeIntegration:false}})
  win.webContents.setWindowOpenHandler(()=>({action:'deny'}))
  win.webContents.on('will-navigate',e=>e.preventDefault())
  win.webContents.session.setPermissionRequestHandler((wc,permission,done,details)=>{
    done(wc===win.webContents && permission==='media' && details.isMainFrame!==false && wc.getURL().startsWith('file:') &&
      details.mediaTypes?.length===1 && details.mediaTypes[0]==='audio')
  })
  const notifications=new Map()
  win.on('closed',()=>{for(const n of notifications.values())n.close();notifications.clear()})
  ipcMain.handle('controller',(e,input)=>{
    if(e.senderFrame!==win.webContents.mainFrame)throw Error('Unbekannter Absender')
    if(input.vault)return credentials(input)
    if(input.images)return manageImages(win,input)
    if(input.notificationSupport)return {supported:Boolean(Notification?.isSupported?.())}
    if(input.clearNotification){
      if(input.clearNotification===true){
        for(const n of notifications.values())n.close()
        notifications.clear()
      }else{
        const existing=notifications.get(String(input.clearNotification))
        if(existing){notifications.delete(String(input.clearNotification));existing.close()}
      }
      return {ok:true}
    }
    if(input.notify){
      if(!Notification?.isSupported?.())return {supported:false,shown:false}
      const {key,projectId,chatId,title,body,viewing,force}=input.notify
      if(!force&&viewing&&win.isFocused())return {supported:true,shown:false}
      const id=String(key||'default')
      const previous=notifications.get(id)
      if(previous){notifications.delete(id);previous.close()}
      const item=new Notification({title:String(title||'AI Controller'),body:String(body||'')})
      item.on('click',()=>{
        if(win.isDestroyed())return
        if(win.isMinimized())win.restore()
        win.show()
        win.focus()
        if(projectId)win.webContents.send('open-chat',{projectId:String(projectId),chatId:String(chatId||'main')})
      })
      item.on('close',()=>{if(notifications.get(id)===item)notifications.delete(id)})
      notifications.set(id,item)
      item.show()
      return {supported:true,shown:true}
    }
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
