const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("opendive", {
  // Window & shell controls
  minimizeBar: () => ipcRenderer.send("bar:minimize"),
  showBar: () => ipcRenderer.send("bar:show"),
  snapBar: (position) => ipcRenderer.send("bar:snap", position),
  resizeBar: (height) => ipcRenderer.send("bar:resize", height),
  openSettings: () => ipcRenderer.send("settings:open"),
  closeSettings: () => ipcRenderer.send("settings:close"),
  quitApp: () => ipcRenderer.send("app:quit"),
  openExternal: (url) => ipcRenderer.send("app:open-external", url),

  // Overlay click-through dynamic toggle, z-order raise, & DPI monitor alignment
  setOverlayInteractive: (interactive) =>
    ipcRenderer.send("overlay:interactive", Boolean(interactive)),
  raiseOverlay: () => ipcRenderer.send("overlay:raise"),
  setOverlayBounds: (bounds) => ipcRenderer.send("overlay:bounds", bounds),

  // Hotkey management
  updateHotkeys: (hotkeys) => ipcRenderer.send("hotkeys:update", hotkeys),

  // Onboarding & Windows startup
  completeOnboarding: (opts) => ipcRenderer.send("onboarding:complete", opts),
  setLaunchOnBoot: (enabled) => ipcRenderer.send("app:set-login-item", Boolean(enabled)),

  // Events from main process
  onFocusInput: (cb) => ipcRenderer.on("bar:focus-input", () => cb()),
  onToggleVoiceTyping: (cb) =>
    ipcRenderer.on("bar:toggle-voice-typing", () => cb()),
  onBarVisibility: (cb) =>
    ipcRenderer.on("bar:visibility", (_evt, visible) => cb(visible)),
  onBackendUrl: (cb) =>
    ipcRenderer.on("backend:url", (_evt, url) => cb(url)),
  onAutoStart: (cb) =>
    ipcRenderer.on("bar:auto-start", () => cb()),

  // Backend WS URL getter
  getBackendUrl: () => ipcRenderer.invoke("backend:get-url"),
});
