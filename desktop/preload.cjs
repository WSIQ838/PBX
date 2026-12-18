'use strict';
const {contextBridge, ipcRenderer} = require('electron');
contextBridge.exposeInMainWorld('pbxClient', {
  connect: address => ipcRenderer.invoke('pbx:connect', address)
});
