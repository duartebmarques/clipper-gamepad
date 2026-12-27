// The page's only way out: one function that asks bridge.py (through main.js).
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("clipper", { call: (method, args) => ipcRenderer.invoke("call", method, args) });
