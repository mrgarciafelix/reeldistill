// The bar above the Instagram view: it only reports what the app sees and sends "choose" or "cancel".
"use strict";
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("igBar", {
  onState: (cb) => ipcRenderer.on("ig:state", (_e, state) => cb(state)),
  action: (name) => ipcRenderer.send("ig:action", String(name)),
});
