/**
 * preload.js — Electron preload script
 *
 * Exposes a safe, minimal API to the renderer via contextBridge.
 * The renderer never has direct access to Node.js or Electron internals.
 */

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("electronAPI", {
  // Folder picker dialog
  pickFolder: (opts) => ipcRenderer.invoke("pick-folder", opts),

  // Persist config to catphan_config.json
  saveConfig: (config) => ipcRenderer.invoke("save-config", config),

  // Open a file with the OS default application (e.g. HTML report)
  openFile: (filePath) => ipcRenderer.invoke("open-file", filePath),

  // Listen for app-config sent from main process after window loads
  onAppConfig: (callback) => ipcRenderer.on("app-config", (_, data) => callback(data)),
});
