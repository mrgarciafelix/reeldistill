// ReelDistill desktop app: one window around the local engine.
//
// Start-up: show the start screen, start the engine (bundled Python), then load the interface it serves on
// 127.0.0.1 with a per-launch token. Instagram logins and the collection picker open in windows of their own.

"use strict";

const { app, BrowserWindow, clipboard, dialog, ipcMain, Menu, nativeImage, net, screen, shell } = require("electron");
const fs = require("node:fs");
const path = require("node:path");
const { Backend } = require("./lib/backend");
const instagram = require("./lib/instagram");
const { Updater, newer } = require("./lib/updater");
const pkg = require("./package.json");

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
    confirmStop("quit")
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

/** Ask before quitting (or updating, which quits) stops a run. */
async function confirmStop(kind) {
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
  const update = kind === "update";
  const { response } = await dialog.showMessageBox(mainWindow, {
    type: "question",
    buttons: update ? ["Update later", "Stop and update"] : ["Keep it running", "Stop and quit"],
    defaultId: 0,
    cancelId: 0,
    noLink: true,
    title: APP_NAME,
    message: "Something is still running",
    detail: update
      ? `${what} hasn't finished. Updating closes ReelDistill for about a minute, which stops it. Everything finished so far is kept, and the next run continues from there.`
      : `${what} hasn't finished. Quitting stops it. Everything finished so far is kept, and the next run continues from there.`,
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
  sendUpdateState();
}

function loadInterface() {
  if (!mainWindow || !backend.url) return;
  return mainWindow.loadURL(`${backend.url}#token=${encodeURIComponent(backend.token)}`);
}

// ---------------------------------------------------------------------------
// updates
// ---------------------------------------------------------------------------

// New versions come from the GitHub releases of the repository named in package.json (updateRepo). The installed
// Windows app downloads them in the background and installs them when asked: Setup replaces only the program
// folder, so settings, keys, the Instagram login and the collections stay. REELDISTILL_UPDATE_API (a stand-in for
// GitHub's API, used by the build's update test) turns checking on in any copy.
const UPDATE_API = process.env.REELDISTILL_UPDATE_API || "";
let updater = null;
let updatedFrom = "";

/** Remember which version ran, and return the older version this one replaced (after an update), if any. */
function noteVersion() {
  const file = path.join(app.getPath("userData"), "version.json");
  let previous = "";
  try {
    previous = String(JSON.parse(fs.readFileSync(file, "utf8")).version || "");
  } catch {
    /* first start */
  }
  if (previous !== app.getVersion()) {
    try {
      fs.writeFileSync(file, JSON.stringify({ version: app.getVersion() }));
    } catch {
      /* ignore */
    }
  }
  return previous && newer(app.getVersion(), previous) ? previous : "";
}

/** Only a copy that Setup installed can update itself (a portable copy points to the download page instead). */
function installedCopy() {
  return process.platform === "win32" && app.isPackaged && fs.existsSync(path.join(path.dirname(process.execPath), "Uninstall ReelDistill.exe"));
}

function startUpdater() {
  updatedFrom = noteVersion();
  if (updatedFrom) log(`Updated from ${updatedFrom} to ${app.getVersion()}`);
  if (!pkg.updateRepo || (!UPDATE_API && (SMOKE_DIR || !app.isPackaged))) return;
  updater = new Updater({
    repo: pkg.updateRepo,
    version: app.getVersion(),
    dir: path.join(app.getPath("temp"), `${APP_NAME}-update`),
    fetch: (url, init) => net.fetch(url, init),
    api: UPDATE_API || undefined,
    canInstall: installedCopy(),
    log,
    onState: sendUpdateState,
  });
  updater.start({ firstDelayMs: UPDATE_API ? 3000 : 15000 });
}

function updateState() {
  return { ...(updater ? updater.state : { status: "off", current: app.getVersion() }), updatedFrom };
}

function sendUpdateState() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  const wc = mainWindow.webContents;
  wc.send(wc.getURL().startsWith("file://") ? "shell:update" : "rd:update", updateState());
}

async function installUpdate() {
  if (!updater) return { ok: false, error: "This copy of ReelDistill doesn't update itself." };
  if (!(await confirmStop("update"))) return { ok: false, cancelled: true };
  try {
    await updater.install();
  } catch (err) {
    log(`Couldn't start the update: ${err.stack}`);
    return { ok: false, error: err.message };
  }
  // Setup waits for this process to end, replaces the program files and opens the app again.
  setTimeout(() => app.quit(), 300);
  return { ok: true };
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
  } else if (action === "update") {
    const r = await installUpdate();
    if (!r.ok && r.error) shellState({ error: `The update didn't start: ${r.error}`, details: backend.details() });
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
handle("updateState", async () => updateState());
handle("updateCheck", async () => {
  if (updater) await updater.check();
  return updateState();
});
handle("updateInstall", async () => installUpdate());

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
  startUpdater();
  const ok = await boot();
  if (SMOKE_DIR) {
    let passed = false;
    const smoke = require("./lib/smoke");
    const updatePhase = process.env.REELDISTILL_SMOKE_UPDATE || "";
    if (ok && updatePhase) passed = await smoke.runUpdate({ win: mainWindow, backend, dir: SMOKE_DIR, log, phase: updatePhase, instagram, version: app.getVersion() });
    else if (ok) passed = await smoke.run({ win: mainWindow, backend, dir: SMOKE_DIR, log });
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
