const {
  app,
  BrowserWindow,
  Tray,
  Menu,
  globalShortcut,
  ipcMain,
  screen,
  nativeImage,
  shell,
} = require("electron");
const path = require("path");
const fs = require("fs");
const { spawn } = require("child_process");

const BACKEND_PORT = process.env.ABOODI_PORT || process.env.OPENDIVE_PORT || "8765";
const BACKEND_URL = `ws://127.0.0.1:${BACKEND_PORT}`;
const BAR_WIDTH = 520;
const BAR_DEFAULT_HEIGHT = 112;

let barWindow = null;
let overlayWindow = null;
let settingsWindow = null;
let setupWindow = null;
let tray = null;
let pythonProc = null;
let currentHotkey = "Control+Space";
let currentVoiceHotkey = "Control+D";
let currentBarPosition = "top-center";
let isQuitting = false;
let lastOverlayBoundsKey = "";

function getSettingsFilePath() {
  const appData = process.env.APPDATA || path.join(app.getPath("home"), ".config");
  const primary = path.join(appData, "aboodi", "settings.json");
  if (fs.existsSync(primary)) return primary;
  const legacy = path.join(appData, "OpenDive", "settings.json");
  if (fs.existsSync(legacy)) return legacy;
  return primary;
}

function readSavedConfig() {
  try {
    const file = getSettingsFilePath();
    if (fs.existsSync(file)) {
      return JSON.parse(fs.readFileSync(file, "utf8"));
    }
  } catch (_err) {}
  return {};
}

function hasSavedApiKey(cfg) {
  const key = String(cfg.gemini_api_key || process.env.GEMINI_API_KEY || "").trim();
  return Boolean(key && key !== "your_gemini_api_key_here");
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (setupWindow && !setupWindow.isDestroyed()) {
      setupWindow.show();
      setupWindow.focus();
    } else {
      showBar();
    }
  });
}

function createTrayIcon() {
  const iconPng = path.join(__dirname, "build", "icon.png");
  if (fs.existsSync(iconPng)) {
    return nativeImage.createFromPath(iconPng).resize({ width: 16, height: 16 });
  }
  const size = 32;
  const svg = `
    <svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 32 32">
      <defs>
        <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="#38bdf8"/>
          <stop offset="100%" stop-color="#6366f1"/>
        </linearGradient>
      </defs>
      <rect x="2" y="2" width="28" height="28" rx="9" fill="#0b1120"/>
      <path d="M16 7 L24 16 L16 25 L8 16 Z" fill="url(#g)"/>
      <circle cx="16" cy="16" r="3" fill="#0b1120"/>
    </svg>
  `;
  const base64 = Buffer.from(svg).toString("base64");
  return nativeImage.createFromDataURL(`data:image/svg+xml;base64,${base64}`).resize({ width: 16, height: 16 });
}

function findPythonExecutable() {
  const rootDir = path.resolve(__dirname, "..");
  const winVenv = path.join(rootDir, "backend", ".venv", "Scripts", "python.exe");
  const nixVenv = path.join(rootDir, "backend", ".venv", "bin", "python");
  if (fs.existsSync(winVenv)) return winVenv;
  if (fs.existsSync(nixVenv)) return nixVenv;
  return process.platform === "win32" ? "python" : "python3";
}

function startPythonBackend() {
  if (process.env.ABOODI_EXTERNAL_BACKEND === "1") return;

  if (app.isPackaged) {
    const exeName = process.platform === "win32" ? "aboodi-backend.exe" : "aboodi-backend";
    const bundledExe = path.join(process.resourcesPath, "backend", exeName);
    if (!fs.existsSync(bundledExe)) {
      console.error("[aboodi] Bundled backend executable not found:", bundledExe);
      return;
    }
    try {
      pythonProc = spawn(bundledExe, [], {
        cwd: path.dirname(bundledExe),
        env: { ...process.env, ABOODI_PORT: BACKEND_PORT, PYTHONUTF8: "1" },
        windowsHide: true,
        stdio: "ignore",
      });
      pythonProc.on("exit", (code) => {
        if (!isQuitting) console.log(`[aboodi] Backend exited with code ${code}`);
        pythonProc = null;
      });
    } catch (err) {
      console.error("[aboodi] Failed to spawn bundled backend:", err);
    }
    return;
  }

  const pyExe = findPythonExecutable();
  const scriptPath = path.resolve(__dirname, "..", "backend", "main.py");
  if (!fs.existsSync(scriptPath)) {
    console.error("[aboodi] Backend script not found:", scriptPath);
    return;
  }
  try {
    pythonProc = spawn(pyExe, [scriptPath], {
      cwd: path.dirname(scriptPath),
      env: { ...process.env, ABOODI_PORT: BACKEND_PORT, PYTHONUTF8: "1" },
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    });
    pythonProc.stdout.on("data", (d) => process.stdout.write(d));
    pythonProc.stderr.on("data", (d) => process.stderr.write(d));
    pythonProc.on("exit", (code) => {
      if (!isQuitting) console.log(`[aboodi] Backend exited with code ${code}`);
      pythonProc = null;
    });
  } catch (err) {
    console.error("[aboodi] Failed to spawn backend:", err);
  }
}

function stopPythonBackend() {
  if (!pythonProc) return;
  try {
    if (process.platform === "win32") {
      spawn("taskkill", ["/pid", String(pythonProc.pid), "/T", "/F"], { windowsHide: true });
    } else {
      pythonProc.kill("SIGTERM");
    }
  } catch (_err) {}
  pythonProc = null;
}

function computeBarBounds(position = currentBarPosition, height = BAR_DEFAULT_HEIGHT) {
  const display = screen.getPrimaryDisplay();
  const area = display.workArea;
  const margin = 16;
  let x = area.x + Math.round((area.width - BAR_WIDTH) / 2);
  if (position === "top-left") {
    x = area.x + margin;
  } else if (position === "top-right") {
    x = area.x + area.width - BAR_WIDTH - margin;
  }
  const y = area.y + 12;
  return { x, y, width: BAR_WIDTH, height };
}

function createSetupWindow() {
  if (setupWindow && !setupWindow.isDestroyed()) {
    setupWindow.show();
    setupWindow.focus();
    return;
  }
  setupWindow = new BrowserWindow({
    width: 500,
    height: 650,
    resizable: false,
    frame: false,
    center: true,
    backgroundColor: "#070c18",
    title: "aboodi — إعداد روزي",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  setupWindow.loadFile(path.join(__dirname, "renderer", "setup.html"));
  setupWindow.on("closed", () => {
    setupWindow = null;
  });
}

function createBarWindow() {
  const bounds = computeBarBounds(currentBarPosition, BAR_DEFAULT_HEIGHT);
  barWindow = new BrowserWindow({
    ...bounds,
    frame: false,
    transparent: true,
    alwaysOnTop: true,
    resizable: false,
    movable: true,
    skipTaskbar: true,
    hasShadow: false,
    focusable: true,
    title: "aboodi",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  barWindow.setAlwaysOnTop(true, "screen-saver");
  barWindow.loadFile(path.join(__dirname, "renderer", "bar.html"));
  barWindow.on("close", (e) => {
    if (!isQuitting) {
      e.preventDefault();
      hideBar();
    }
  });
}

function createOverlayWindow() {
  const display = screen.getPrimaryDisplay();
  const { x, y, width, height } = display.bounds;
  overlayWindow = new BrowserWindow({
    x,
    y,
    width,
    height,
    frame: false,
    transparent: true,
    alwaysOnTop: true,
    resizable: false,
    movable: false,
    skipTaskbar: true,
    focusable: false,
    hasShadow: false,
    enableLargerThanScreen: true,
    title: "aboodi Overlay",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  overlayWindow.setAlwaysOnTop(true, "screen-saver");
  overlayWindow.setIgnoreMouseEvents(true, { forward: true });
  overlayWindow.loadFile(path.join(__dirname, "renderer", "overlay.html"));
  overlayWindow.on("closed", () => {
    overlayWindow = null;
  });
}

function alignOverlayToPhysicalBounds(bounds) {
  if (!overlayWindow || overlayWindow.isDestroyed() || !bounds) return;
  const key = `${bounds.left},${bounds.top},${bounds.width},${bounds.height}`;
  if (key === lastOverlayBoundsKey) return;
  lastOverlayBoundsKey = key;
  try {
    const dipRect =
      process.platform === "win32" && typeof screen.screenToDipRect === "function"
        ? screen.screenToDipRect(overlayWindow, {
            x: Math.round(bounds.left),
            y: Math.round(bounds.top),
            width: Math.round(bounds.width),
            height: Math.round(bounds.height),
          })
        : {
            x: Math.round(bounds.left),
            y: Math.round(bounds.top),
            width: Math.round(bounds.width),
            height: Math.round(bounds.height),
          };
    overlayWindow.setBounds(dipRect, false);
    overlayWindow.setAlwaysOnTop(true, "screen-saver");
  } catch (_err) {}
}

function raiseOverlayWindow() {
  if (!overlayWindow || overlayWindow.isDestroyed()) return;
  try {
    if (!overlayWindow.isVisible()) overlayWindow.showInactive();
    overlayWindow.setAlwaysOnTop(true, "screen-saver");
    overlayWindow.moveTop();
  } catch (_err) {}
}

function launchSkydiveExperience({ autoStart = false } = {}) {
  if (!overlayWindow || overlayWindow.isDestroyed()) {
    createOverlayWindow();
  }
  if (!barWindow || barWindow.isDestroyed()) {
    createBarWindow();
  } else {
    showBar();
  }
  if (!tray) {
    setupTray();
  }
  registerShortcuts(currentHotkey, currentVoiceHotkey);

  if (autoStart) {
    barWindow.webContents.once("did-finish-load", () => {
      setTimeout(() => {
        if (barWindow && !barWindow.isDestroyed()) {
          barWindow.webContents.send("bar:auto-start");
        }
      }, 400);
    });
  }
}

function openSettingsWindow() {
  if (settingsWindow && !settingsWindow.isDestroyed()) {
    settingsWindow.show();
    settingsWindow.focus();
    return;
  }
  settingsWindow = new BrowserWindow({
    width: 680,
    height: 780,
    minWidth: 580,
    minHeight: 620,
    title: "aboodi — الإعدادات (روزي)",
    backgroundColor: "#0b1120",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  settingsWindow.loadFile(path.join(__dirname, "renderer", "settings.html"));
  settingsWindow.on("closed", () => {
    settingsWindow = null;
  });
}

function showBar() {
  if (!barWindow || barWindow.isDestroyed()) return;
  barWindow.show();
  barWindow.focus();
  barWindow.setAlwaysOnTop(true, "screen-saver");
  barWindow.moveTop();
  barWindow.webContents.send("bar:visibility", true);
  barWindow.webContents.send("bar:focus-input");
}

function hideBar() {
  if (!barWindow || barWindow.isDestroyed()) return;
  barWindow.hide();
  barWindow.webContents.send("bar:visibility", false);
}

function toggleBar() {
  if (!barWindow || barWindow.isDestroyed()) return;
  if (barWindow.isVisible()) {
    hideBar();
  } else {
    showBar();
  }
}

function normalizeAccelerator(shortcut) {
  return String(shortcut || "Control+Space")
    .replace(/Cmd/gi, "Command")
    .replace(/Ctrl/gi, "Control")
    .trim();
}

function registerShortcuts(toggleShortcut, voiceShortcut) {
  globalShortcut.unregisterAll();
  currentHotkey = normalizeAccelerator(toggleShortcut || currentHotkey);
  currentVoiceHotkey = normalizeAccelerator(voiceShortcut || currentVoiceHotkey);

  try {
    globalShortcut.register(currentHotkey, () => toggleBar());
  } catch (err) {
    console.warn("[aboodi] Failed to register hotkey:", currentHotkey, err.message);
  }

  try {
    globalShortcut.register(currentVoiceHotkey, () => {
      if (barWindow && !barWindow.isDestroyed() && barWindow.isVisible()) {
        barWindow.webContents.send("bar:toggle-voice-typing");
      }
    });
  } catch (err) {
    console.warn("[aboodi] Failed to register voice hotkey:", currentVoiceHotkey, err.message);
  }
}

function setupTray() {
  tray = new Tray(createTrayIcon());
  tray.setToolTip("aboodi — روزي (قل «يا روزي» أو Ctrl+Space)");
  const menu = Menu.buildFromTemplate([
    { label: "إظهار / إخفاء (Ctrl+Space)", click: () => toggleBar() },
    { label: "الإعدادات / Settings", click: () => openSettingsWindow() },
    { type: "separator" },
    {
      label: "خروج / Quit aboodi",
      click: () => {
        isQuitting = true;
        app.quit();
      },
    },
  ]);
  tray.setContextMenu(menu);
  tray.on("click", () => toggleBar());
}

// IPC handlers
ipcMain.handle("backend:get-url", () => BACKEND_URL);
ipcMain.on("bar:minimize", () => hideBar());
ipcMain.on("bar:show", () => showBar());

ipcMain.on("bar:snap", (_evt, pos) => {
  if (!barWindow || barWindow.isDestroyed()) return;
  if (["top-left", "top-center", "top-right"].includes(pos)) {
    currentBarPosition = pos;
    const [, h] = barWindow.getSize();
    barWindow.setBounds(computeBarBounds(pos, h), true);
  }
});

ipcMain.on("bar:resize", (_evt, height) => {
  if (!barWindow || barWindow.isDestroyed()) return;
  const clamped = Math.max(64, Math.min(480, Math.round(Number(height) || BAR_DEFAULT_HEIGHT)));
  const b = barWindow.getBounds();
  if (b.height !== clamped) {
    barWindow.setBounds({ x: b.x, y: b.y, width: BAR_WIDTH, height: clamped }, false);
  }
});

ipcMain.on("overlay:interactive", (_evt, interactive) => {
  if (!overlayWindow || overlayWindow.isDestroyed()) return;
  if (interactive) overlayWindow.setIgnoreMouseEvents(false);
  else overlayWindow.setIgnoreMouseEvents(true, { forward: true });
});

ipcMain.on("overlay:raise", () => raiseOverlayWindow());
ipcMain.on("overlay:bounds", (_evt, bounds) => alignOverlayToPhysicalBounds(bounds));

ipcMain.on("settings:open", () => openSettingsWindow());
ipcMain.on("settings:close", () => {
  if (settingsWindow && !settingsWindow.isDestroyed()) settingsWindow.close();
});

ipcMain.on("hotkeys:update", (_evt, { hotkey, voiceHotkey }) => {
  registerShortcuts(hotkey, voiceHotkey);
});

ipcMain.on("onboarding:complete", (_evt, opts = {}) => {
  if (setupWindow && !setupWindow.isDestroyed()) {
    setupWindow.destroy();
    setupWindow = null;
  }
  launchSkydiveExperience({ autoStart: Boolean(opts.autoStart ?? false) });
});

ipcMain.on("app:set-login-item", (_evt, enabled) => {
  if (process.platform === "win32" || process.platform === "darwin") {
    try {
      app.setLoginItemSettings({ openAtLogin: Boolean(enabled) });
    } catch (_err) {}
  }
});

ipcMain.on("app:open-external", (_evt, url) => {
  if (typeof url === "string" && (url.startsWith("https://") || url.startsWith("http://"))) {
    shell.openExternal(url);
  }
});

ipcMain.on("app:quit", () => {
  isQuitting = true;
  app.quit();
});

app.whenReady().then(() => {
  const cfg = readSavedConfig();
  if (cfg.hotkey) currentHotkey = cfg.hotkey;
  if (cfg.voice_toggle_hotkey) currentVoiceHotkey = cfg.voice_toggle_hotkey;
  if (cfg.bar_position) currentBarPosition = cfg.bar_position;

  startPythonBackend();

  if (!hasSavedApiKey(cfg)) {
    createSetupWindow();
  } else {
    launchSkydiveExperience({ autoStart: Boolean(cfg.auto_start_session) });
  }

  screen.on("display-metrics-changed", () => {
    lastOverlayBoundsKey = "";
    if (overlayWindow && !overlayWindow.isDestroyed()) {
      overlayWindow.setBounds(screen.getPrimaryDisplay().bounds);
    }
    if (barWindow && !barWindow.isDestroyed()) {
      const [, h] = barWindow.getSize();
      barWindow.setBounds(computeBarBounds(currentBarPosition, h));
    }
  });
});

app.on("before-quit", () => {
  isQuitting = true;
  globalShortcut.unregisterAll();
  stopPythonBackend();
});

app.on("window-all-closed", () => {
  if (isQuitting) app.quit();
});
