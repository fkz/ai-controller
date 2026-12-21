const {contextBridge,ipcRenderer}=require('electron')
contextBridge.exposeInMainWorld('desktop',{request:input=>ipcRenderer.invoke('controller',input)})
