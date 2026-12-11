const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('nestorBridge', Object.freeze({
  getConfig: () => ipcRenderer.invoke('nestor:get-config'),
  startLlm: () => ipcRenderer.invoke('nestor:start-llm'),
  restartLlm: () => ipcRenderer.invoke('nestor:restart-llm'),
  openExternal: (url) => ipcRenderer.invoke('nestor:open-external', String(url || '')),
}));
