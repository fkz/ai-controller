const {contextBridge,ipcRenderer}=require('electron')
contextBridge.exposeInMainWorld('desktop',{
  request:input=>ipcRenderer.invoke('controller',input),
  onOpenChat:callback=>ipcRenderer.on('open-chat',(_event,target)=>callback(target)),
  onNotificationAction:callback=>ipcRenderer.on('notification-action',(_event,payload)=>callback(payload))
})
