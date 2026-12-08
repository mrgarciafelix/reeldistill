// The main window's preload. window.desktop is what the interface may ask the desktop app to do; window.rdShell is
// for the start-up screen. The main process checks which page sent each request. Nothing else is exposed.
"use strict";
const { contextBridge, ipcRenderer } = require("electron");

const info = ipcRenderer.sendSync("rd:info") || {};
const invoke = (channel, ...args) => ipcRenderer.invoke(`rd:${channel}`, ...args);

contextBridge.exposeInMainWorld("desktop", {
  platform: info.platform || "",
  version: info.version || "",
  locale: info.locale || "",
  instagramLogin: () => invoke("instagramLogin"),
  instagramPickCollection: (opts) => invoke("instagramPickCollection", opts || {}),
  instagramLogout: () => invoke("instagramLogout"),
  instagramSyncCookies: () => invoke("instagramSyncCookies"),
  openExternal: (url) => invoke("openExternal", String(url)),
  showItemInFolder: (p) => invoke("showItemInFolder", String(p)),
  pickFolder: (opts) => invoke("pickFolder", opts || {}),
  pickFile: (opts) => invoke("pickFile", opts || {}),
  readClipboard: () => invoke("readClipboard"),
  onWindowFocus: (cb) => {
    const handler = () => cb();
    ipcRenderer.on("rd:focus", handler);
    return () => ipcRenderer.removeListener("rd:focus", handler);
  },
  relaunch: () => ipcRenderer.send("rd:relaunch"),
  updateState: () => invoke("updateState"),
  updateCheck: () => invoke("updateCheck"),
  updateInstall: () => invoke("updateInstall"),
  onUpdate: (cb) => {
    const handler = (_e, state) => cb(state);
    ipcRenderer.on("rd:update", handler);
    return () => ipcRenderer.removeListener("rd:update", handler);
  },
});

contextBridge.exposeInMainWorld("rdShell", {
  onState: (cb) => ipcRenderer.on("shell:state", (_e, state) => cb(state)),
  retry: () => ipcRenderer.send("shell:action", "retry"),
  openLogs: () => ipcRenderer.send("shell:action", "logs"),
  copy: () => ipcRenderer.send("shell:action", "copy"),
  quit: () => ipcRenderer.send("shell:action", "quit"),
  onUpdate: (cb) => ipcRenderer.on("shell:update", (_e, state) => cb(state)),
  update: () => ipcRenderer.send("shell:action", "update"),
});
