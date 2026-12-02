// Instagram windows: log in on Instagram's own page, and pick a saved collection by opening it.
//
// Instagram runs in its own persistent session ("persist:instagram"), in a view with no access to the app. The bar
// above it is the app's own page. The session's cookies are handed to the engine, which writes the cookies.txt that
// the downloader uses. The app never sees the password.

"use strict";

const { BrowserWindow, WebContentsView, ipcMain, session, shell } = require("electron");
const path = require("node:path");

const PARTITION = "persist:instagram";
const HOME = "https://www.instagram.com/";
const LOGIN = "https://www.instagram.com/accounts/login/";
const COLLECTION_RE = /^https:\/\/www\.instagram\.com\/([A-Za-z0-9_.]+)\/saved\/([^/?#]+)\/(\d+)\/?(?:[?#].*)?$/;
const ALL_POSTS_RE = /^https:\/\/www\.instagram\.com\/([A-Za-z0-9_.]+)\/saved\/all-posts\/?(?:[?#].*)?$/;
const BAR = 64;

function chromeUA() {
  const major = (process.versions.chrome || "140.0.0.0").split(".")[0];
  const platform =
    process.platform === "win32" ? "Windows NT 10.0; Win64; x64" : process.platform === "darwin" ? "Macintosh; Intel Mac OS X 10_15_7" : "X11; Linux x86_64";
  return `Mozilla/5.0 (${platform}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/${major}.0.0.0 Safari/537.36`;
}

function igSession() {
  const ses = session.fromPartition(PARTITION);
  if (!ses.__rdReady) {
    ses.setUserAgent(chromeUA());
    ses.setPermissionRequestHandler((_wc, _permission, callback) => callback(false));
    ses.__rdReady = true;
  }
  return ses;
}

async function cookies() {
  const all = await igSession().cookies.get({});
  return all.filter((c) => (c.domain || "").includes("instagram.com"));
}

async function sessionCookie() {
  return (await cookies()).find((c) => c.name === "sessionid" && c.value);
}

/** Give the engine the current Instagram cookies. Returns the engine's Instagram status. */
async function syncToEngine(backend, username = "") {
  const list = await cookies();
  if (!list.some((c) => c.name === "sessionid" && c.value)) return null;
  return backend.request("POST", "/api/instagram/session", { cookies: list, user_agent: chromeUA(), username });
}

async function logout() {
  const ses = igSession();
  await ses.clearStorageData();
  await ses.clearCache();
}

/** Drop the login session but keep the device cookies, so Instagram still recognizes this computer. */
async function forgetSession() {
  const ses = igSession();
  for (const c of await cookies()) {
    if (c.name !== "sessionid" && c.name !== "ds_user_id") continue;
    const host = (c.domain || "www.instagram.com").replace(/^\./, "");
    await ses.cookies.remove(`https://${host}${c.path || "/"}`, c.name);
  }
}

function titleFromSlug(slug) {
  let s = slug || "";
  try {
    s = decodeURIComponent(s);
  } catch {
    /* not valid percent-encoding: use it as it is */
  }
  s = s.replace(/[-_]+/g, " ").trim();
  if (!s) return "Saved collection";
  return s[0].toUpperCase() + s.slice(1);
}

function parseCollection(url) {
  let m = COLLECTION_RE.exec(url || "");
  if (m && !["p", "reel", "reels", "explore", "accounts", "stories", "direct"].includes(m[1].toLowerCase())) {
    const clean = `https://www.instagram.com/${m[1]}/saved/${m[2]}/${m[3]}/`;
    return { url: clean, username: m[1], title: m[2] === "all-posts" ? "All saved posts" : titleFromSlug(m[2]) };
  }
  m = ALL_POSTS_RE.exec(url || "");
  if (m) return { url: `https://www.instagram.com/${m[1]}/saved/all-posts/`, username: m[1], title: "All saved posts" };
  return null;
}

/**
 * Opens a window: the app's bar on top, Instagram below.
 * mode "login": resolves when Instagram sets a session cookie. mode "pick": resolves when the user chooses a collection.
 */
function openWindow({ parent, mode, startUrl, log }) {
  return new Promise((resolve) => {
    const ses = igSession();
    const win = new BrowserWindow({
      parent,
      width: mode === "pick" ? 1100 : 520,
      height: mode === "pick" ? 860 : 820,
      minWidth: 420,
      minHeight: 560,
      title: mode === "pick" ? "Choose a collection · ReelDistill" : "Log in to Instagram · ReelDistill",
      autoHideMenuBar: true,
      backgroundColor: "#ffffff",
      show: false,
      webPreferences: {
        preload: path.join(__dirname, "..", "ig-preload.js"),
        contextIsolation: true,
        sandbox: true,
        nodeIntegration: false,
      },
    });
    win.setMenu(null);
    const view = new WebContentsView({
      webPreferences: { session: ses, contextIsolation: true, sandbox: true, nodeIntegration: false },
    });
    win.contentView.addChildView(view);
    const layout = () => {
      const [w, h] = win.getContentSize();
      view.setBounds({ x: 0, y: BAR, width: w, height: Math.max(0, h - BAR) });
    };
    win.on("resize", layout);
    layout();

    let done = false;
    let current = null;
    let poll = null;
    const bar = (state) => {
      if (!win.isDestroyed()) win.webContents.send("ig:state", state);
    };

    const finish = (result) => {
      if (done) return;
      done = true;
      if (poll) clearInterval(poll);
      ipcMain.removeListener("ig:action", onAction);
      if (!win.isDestroyed()) win.close();
      resolve(result);
    };

    const onAction = (event, action) => {
      if (event.sender !== win.webContents) return;
      if (action === "cancel") finish({ ok: false, cancelled: true });
      else if (action === "choose" && current) finish({ ok: true, ...current });
      else if (action === "back" && view.webContents.navigationHistory.canGoBack()) view.webContents.navigationHistory.goBack();
      else if (action === "home") view.webContents.loadURL(HOME);
    };
    ipcMain.on("ig:action", onAction);

    // Links that open new windows (Facebook login, help pages): Instagram/Facebook stay in the view, others go to
    // the default browser.
    view.webContents.setWindowOpenHandler(({ url }) => {
      if (/^https:\/\/([a-z0-9-]+\.)*(instagram|facebook)\.com\//i.test(url)) view.webContents.loadURL(url);
      else if (/^https?:\/\//i.test(url)) shell.openExternal(url);
      return { action: "deny" };
    });
    view.webContents.on("will-navigate", (event, url) => {
      if (!/^https:\/\//i.test(url)) event.preventDefault();
    });

    const onUrl = () => {
      const url = view.webContents.getURL();
      if (mode === "pick") {
        current = parseCollection(url);
        bar({ mode, collection: current, url });
      }
    };
    view.webContents.on("did-navigate", onUrl);
    view.webContents.on("did-navigate-in-page", onUrl);

    if (mode === "login") {
      poll = setInterval(async () => {
        try {
          const sid = await sessionCookie();
          const url = view.webContents.getURL();
          if (sid && !/\/(challenge|two_factor|accounts\/login)/.test(url)) {
            clearInterval(poll);
            poll = null;
            bar({ mode, loggedIn: true });
            const username = await whoAmI(view, log);
            finish({ ok: true, username });
          }
        } catch (err) {
          log(`Instagram login poll: ${err.message}`);
        }
      }, 1000);
    }

    win.on("closed", () => {
      try {
        if (!view.webContents.isDestroyed()) view.webContents.close();
      } catch {
        /* already gone */
      }
      finish({ ok: false, cancelled: true });
    });
    win.webContents.on("did-finish-load", () => bar({ mode, collection: null }));
    win.loadFile(path.join(__dirname, "..", "ig-window.html"), { query: { mode } });
    win.once("ready-to-show", () => win.show());
    view.webContents.loadURL(startUrl);
  });
}

/** The logged-in account's username, read with the page's own session. "" if Instagram doesn't say. */
async function whoAmI(view, log) {
  const sid = (await cookies()).find((c) => c.name === "ds_user_id");
  if (!sid) return "";
  try {
    const script = `fetch("/api/v1/users/${encodeURIComponent(sid.value)}/info/", {headers: {"X-IG-App-ID": "936619743392459"}, credentials: "include"})
      .then(r => r.ok ? r.json() : null).then(j => (j && j.user && j.user.username) || "").catch(() => "")`;
    const name = await Promise.race([view.webContents.executeJavaScript(script, true), new Promise((r) => setTimeout(() => r(""), 6000))]);
    return typeof name === "string" ? name : "";
  } catch (err) {
    log(`Couldn't read the Instagram username: ${err.message}`);
    return "";
  }
}

async function login({ parent, backend, log }) {
  // Always a fresh login. A session Instagram ended on its side (a password change, "log out everywhere") still looks
  // valid from here, and accepting it would close the window at once and bring the expired-login message right back.
  try {
    await forgetSession();
  } catch (err) {
    log(`Couldn't clear the old Instagram session: ${err.message}`);
  }
  const result = await openWindow({ parent, mode: "login", startUrl: LOGIN, log });
  if (!result.ok) return result;
  try {
    await syncToEngine(backend, result.username || "");
  } catch (err) {
    return { ok: false, error: `Logged in, but the app couldn't save the session: ${err.message}` };
  }
  return result;
}

async function pickCollection({ parent, backend, log, username }) {
  const start = username ? `https://www.instagram.com/${encodeURIComponent(username)}/saved/` : HOME;
  const result = await openWindow({ parent, mode: "pick", startUrl: start, log });
  if (result.ok) {
    try {
      await syncToEngine(backend, result.username || "");
    } catch (err) {
      log(`Cookie sync after picking failed: ${err.message}`);
    }
  }
  return result;
}

module.exports = { login, logout, forgetSession, pickCollection, syncToEngine, sessionCookie, chromeUA, parseCollection };
