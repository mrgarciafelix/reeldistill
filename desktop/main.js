// ReelDistill desktop app: one window around the local engine.
//
// Start-up: show the start screen, start the engine (bundled Python), then load the interface it serves on
// 127.0.0.1 with a per-launch token. Instagram logins and the collection picker open in windows of their own.

"use strict";

const { app, BrowserWindow, clipboard, dialog, ipcMain, Menu, nativeImage, screen, shell } = require("electron");
const fs = require("node:fs");
const path = require("node:path");
const { Backend } = require("./lib/backend");
const instagram = require("./lib/instagram");

const APP_NAME = "ReelDistill";
const smokeArg = process.argv.find((a) => a.startsWith("--smoke-test="));
const SMOKE_DIR = smokeArg ? path.resolve(smokeArg.slice("--smoke-test=".length)) : process.env.REELDISTILL_SMOKE_DIR || "";

app.setName(APP_NAME);
// Electron's own files (cache, window state) live apart from the engine's data (settings, keys, logs).
app.setPath("userData", path.join(app.getPath("appData"), APP_NAME, "desktop"));
if (process.platform === "win32") app.setAppUserModelId("app.reeldistill.desktop");
// If the graphics driver keeps crashing Chromium's GPU process, start with software drawing next time.
const safeModeFlag = () => path.join(app.getPath("userData"), "software-rendering");
if (process.env.REELDISTILL_SOFTWARE_RENDERING === "1" || fs.existsSync(safeModeFlag())) app.disableHardwareAcceleration();
app.on("child-process-gone", (_e, details) => {
  if (details.type === "GPU" && details.reason !== "clean-exit") {
    try {
      fs.writeFileSync(safeModeFlag(), new Date().toISOString());
    } catch {
      /* ignore */
    }
  }
});

// ---------------------------------------------------------------------------
// logging
// ---------------------------------------------------------------------------

const logDir = path.join(app.getPath("userData"), "logs");
fs.mkdirSync(logDir, { recursive: true });
const logFile = path.join(logDir, "desktop.log");
try {
  if (fs.existsSync(logFile) && fs.statSync(logFile).size > 2_000_000) fs.renameSync(logFile, logFile + ".1");
} catch {
  /* ignore */
}
function log(message) {
  const line = `${new Date().toISOString()} ${message}\n`;
  try {
    fs.appendFileSync(logFile, line);
  } catch {
    /* ignore */
  }
  if (!app.isPackaged || SMOKE_DIR) process.stdout.write(line);
}

process.on("uncaughtException", (err) => log(`Uncaught: ${err && err.stack}`));
process.on("unhandledRejection", (err) => log(`Unhandled rejection: ${err && err.stack}`));

// ---------------------------------------------------------------------------
// single instance
// ---------------------------------------------------------------------------

if (!SMOKE_DIR && !app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
    }
  });
}

const backend = new Backend(app, log);
let mainWindow = null;
let quitting = false;
let crashes = []; // times of unexpected engine exits

// ---------------------------------------------------------------------------
// window state
// ---------------------------------------------------------------------------

const stateFile = path.join(app.getPath("userData"), "window.json");
function loadBounds() {
  let b;
  try {
    b = JSON.parse(fs.readFileSync(stateFile, "utf8"));
  } catch {
    return { width: 1280, height: 840 };
  }
  // A window saved on a monitor that's gone would open off-screen: keep the size, drop the position.
  const visible =
    Number.isFinite(b.x) &&
    Number.isFinite(b.y) &&
    screen.getAllDisplays().some(({ workArea: a }) => b.x + 100 > a.x && b.y + 40 > a.y && b.x + 100 < a.x + a.width && b.y < a.y + a.height - 40);
  if (!visible) {
    delete b.x;
    delete b.y;
  }
  return b;
}
function saveBounds() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  try {
    fs.writeFileSync(stateFile, JSON.stringify({ ...mainWindow.getNormalBounds(), maximized: mainWindow.isMaximized() }));
  } catch {
    /* ignore */
  }
}

function iconPath() {
  const p = path.join(__dirname, "icon.png");
  return fs.existsSync(p) ? p : undefined;
}

function createWindow() {
  const b = loadBounds();
  mainWindow = new BrowserWindow({
    x: b.x,
    y: b.y,
    width: Math.max(900, b.width || 1280),
    height: Math.max(600, b.height || 840),
    minWidth: 820,
    minHeight: 560,
    title: APP_NAME,
    icon: iconPath() ? nativeImage.createFromPath(iconPath()) : undefined,
    backgroundColor: "#f6f6f8",
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
      spellcheck: false,
    },
  });
  if (b.maximized) mainWindow.maximize();
  mainWindow.once("ready-to-show", () => mainWindow.show());
  let closeConfirmed = false;
  let confirming = false;
  mainWindow.on("close", (event) => {
    saveBounds();
    if (closeConfirmed || quitting || SMOKE_DIR || !backend.url) return;
    // Closing the window quits the app, which stops a run: ask first (once, however often the X is clicked).
    event.preventDefault();
    if (confirming) return;
    confirming = true;
    confirmClose()
      .catch(() => true)
      .then((ok) => {
        confirming = false;
        if (ok && mainWindow && !mainWindow.isDestroyed()) {
          closeConfirmed = true;
          mainWindow.close();
        }
      });
  });
  mainWindow.on("closed", () => (mainWindow = null));
  mainWindow.on("focus", () => {
    if (mainWindow && !mainWindow.webContents.isLoading()) mainWindow.webContents.send("rd:focus");
  });

  const wc = mainWindow.webContents;
  // Only the engine's own pages may load in this window; web links open in the default browser.
  wc.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url) && !isEngineUrl(url)) shell.openExternal(url);
    return { action: "deny" };
  });
  wc.on("will-navigate", (event, url) => {
    if (isEngineUrl(url) || url.startsWith("file://")) return;
    event.preventDefault();
    if (/^https?:\/\//i.test(url)) shell.openExternal(url);
  });
  wc.session.setPermissionRequestHandler((webContents, permission, callback) => {
    callback(permission === "notifications" && isEngineUrl(webContents.getURL()));
  });
  wc.on("before-input-event", (event, input) => {
    const devtools = (input.control || input.meta) && input.shift && input.key.toLowerCase() === "i";
    if (devtools || input.key === "F12") {
      wc.toggleDevTools();
      event.preventDefault();
    }
    if ((input.control || input.meta) && input.key.toLowerCase() === "r" && !input.shift) {
      wc.reload();
      event.preventDefault();
    }
  });
  wc.on("render-process-gone", (_e, details) => {
    log(`Renderer gone: ${details.reason}`);
    if (!quitting && backend.url && details.reason !== "clean-exit") setTimeout(loadInterface, 500);
  });
}

async function confirmClose() {
  let jobs = [];
  try {
    jobs = await backend.request("GET", "/api/jobs", undefined, { timeoutMs: 3000 });
  } catch {
    return true; // the engine is gone: nothing to stop
  }
  const running = jobs.filter((j) => j.status === "running" || j.status === "queued");
  if (!running.length || !mainWindow) return true;
  const job = running[0];
  const what = job.meta && job.meta.collection ? `${job.title} (${job.meta.collection})` : job.title;
  const { response } = await dialog.showMessageBox(mainWindow, {
    type: "question",
    buttons: ["Keep it running", "Stop and quit"],
    defaultId: 0,
    cancelId: 0,
    noLink: true,
    title: APP_NAME,
    message: "Something is still running",
    detail: `${what} hasn't finished. Quitting stops it. Everything finished so far is kept, and the next run continues from there.`,
  });
  return response === 1;
}

function isEngineUrl(url) {
  return !!backend.url && url.startsWith(backend.url);
}

function shellState(state) {
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send("shell:state", state);
}

async function showShell(state) {
  if (!mainWindow) return;
  if (!mainWindow.webContents.getURL().startsWith("file://")) await mainWindow.loadFile(path.join(__dirname, "shell.html"));
  shellState(state);
}

function loadInterface() {
  if (!mainWindow || !backend.url) return;
  return mainWindow.loadURL(`${backend.url}#token=${encodeURIComponent(backend.token)}`);
}

// ---------------------------------------------------------------------------
// start-up
// ---------------------------------------------------------------------------

async function boot() {
  await showShell({ status: "Starting the engine…" });
  try {
    await backend.start({
      onSlow: (i) =>
        shellState({ status: i === 0 ? "The first start takes a little longer…" : "Still starting… Windows may be checking the app's files. This happens once." }),
    });
  } catch (err) {
    log(`Start-up failed: ${err.message}`);
    await showShell({ error: err.message, details: backend.details() });
    return false;
  }
  backend.onExit = async (code) => {
    if (quitting) return;
    // Restart after a crash, but not in a loop: three crashes in three minutes show the error screen instead.
    const now = Date.now();
    crashes = crashes.filter((t) => now - t < 180000).concat(now);
    if (crashes.length >= 3) {
      log("The engine keeps stopping; showing the error screen.");
      await showShell({ error: `The engine stopped unexpectedly (exit code ${code}) several times.`, details: backend.details() });
      return;
    }
    log("The engine stopped unexpectedly; restarting it.");
    await showShell({ status: "The engine stopped. Restarting it…" });
    boot();
  };
  // Keep the engine's copy of the Instagram session fresh (Instagram rotates cookies).
  instagram.syncToEngine(backend).catch((err) => log(`Instagram cookie sync: ${err.message}`));
  await loadInterface();
  return true;
}

ipcMain.on("shell:action", async (event, action) => {
  if (!mainWindow || event.sender !== mainWindow.webContents || !event.sender.getURL().startsWith("file://")) return;
  if (action === "retry") {
    await backend.stop().catch(() => undefined);
    backend.quitting = false;
    crashes = [];
    boot();
  } else if (action === "logs") {
    shell.openPath(logDir);
  } else if (action === "copy") {
    clipboard.writeText(`ReelDistill ${app.getVersion()} on ${process.platform} ${process.arch}\n\n${backend.details()}`);
  } else if (action === "quit") {
    app.quit();
  }
});

// ---------------------------------------------------------------------------
// the desktop bridge (window.desktop in the interface)
// ---------------------------------------------------------------------------

function fromInterface(event) {
  return mainWindow && event.sender === mainWindow.webContents && isEngineUrl(event.senderFrame ? event.senderFrame.url : event.sender.getURL());
}

function handle(channel, fn) {
  ipcMain.handle(`rd:${channel}`, async (event, ...args) => {
    if (!fromInterface(event)) throw new Error("Not allowed.");
    return fn(...args);
  });
}

ipcMain.on("rd:info", (event) => {
  event.returnValue = { platform: process.platform, version: app.getVersion(), locale: app.getLocale() };
});
ipcMain.on("rd:relaunch", (event) => {
  if (!fromInterface(event)) return;
  app.relaunch();
  app.quit();
});

handle("instagramLogin", async () => {
  try {
    return await instagram.login({ parent: mainWindow, backend, log });
  } catch (err) {
    log(`Instagram login failed: ${err.stack}`);
    return { ok: false, error: err.message };
  }
});
handle("instagramPickCollection", async (opts = {}) => {
  try {
    return await instagram.pickCollection({ parent: mainWindow, backend, log, username: String(opts.username || "") });
  } catch (err) {
    log(`Collection picker failed: ${err.stack}`);
    return { ok: false, error: err.message };
  }
});
handle("instagramLogout", async () => instagram.logout());
handle("instagramSyncCookies", async () => !!(await instagram.syncToEngine(backend)));
handle("openExternal", async (url) => {
  if (/^https?:\/\//i.test(url)) await shell.openExternal(url);
});
handle("showItemInFolder", async (p) => shell.showItemInFolder(p));
handle("pickFolder", async (opts = {}) => {
  const r = await dialog.showOpenDialog(mainWindow, { title: opts.title, defaultPath: opts.defaultPath, properties: ["openDirectory", "createDirectory"] });
  return r.canceled || !r.filePaths.length ? null : r.filePaths[0];
});
handle("pickFile", async (opts = {}) => {
  const r = await dialog.showOpenDialog(mainWindow, { title: opts.title, filters: opts.filters, properties: ["openFile"] });
  return r.canceled || !r.filePaths.length ? null : r.filePaths[0];
});
handle("readClipboard", async () => clipboard.readText());

// ---------------------------------------------------------------------------
// app life cycle
// ---------------------------------------------------------------------------

app.whenReady().then(async () => {
  Menu.setApplicationMenu(
    process.platform === "darwin"
      ? Menu.buildFromTemplate([{ role: "appMenu" }, { role: "editMenu" }, { role: "viewMenu" }, { role: "windowMenu" }])
      : null,
  );
  log(`${APP_NAME} ${app.getVersion()} starting (Electron ${process.versions.electron}, ${process.platform} ${process.arch}, packaged: ${app.isPackaged})`);
  createWindow();
  const ok = await boot();
  if (SMOKE_DIR) {
    let passed = false;
    if (ok) passed = await require("./lib/smoke").run({ win: mainWindow, backend, dir: SMOKE_DIR, log });
    log(`Smoke test ${passed ? "passed" : "FAILED"}`);
    quitting = true;
    await backend.stop().catch(() => undefined);
    app.exit(passed ? 0 : 1);
  }
});

app.on("window-all-closed", () => app.quit());

app.on("before-quit", (event) => {
  if (quitting) return;
  event.preventDefault();
  quitting = true;
  saveBounds();
  backend
    .stop()
    .catch((err) => log(`Stopping the engine: ${err.message}`))
    .finally(() => app.quit());
});

app.on("activate", () => {
  if (!mainWindow) {
    createWindow();
    boot();
  }
});
