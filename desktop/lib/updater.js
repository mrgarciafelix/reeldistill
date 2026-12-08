// Keeps ReelDistill up to date from its GitHub releases.
//
// check()    asks GitHub for the latest release. When it's newer than this app, its installer is downloaded in the
//            background and checked against the size and SHA-256 that GitHub lists for it.
// install()  starts that installer in update mode (/UPDATE /PID=<this app>); the caller then quits. The installer
//            waits for the app to close, replaces the program files and opens the app again. Settings, keys, the
//            Instagram login, the speech model and the collections all live outside the program folder, so an
//            update keeps them.

"use strict";

const { spawn } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const GITHUB_API = "https://api.github.com";

function parseVersion(v) {
  const m = /^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$/.exec(String(v || "").trim());
  return m ? { parts: [Number(m[1]), Number(m[2]), Number(m[3])], pre: m[4] || "" } : null;
}

/** Is version a newer than version b? A pre-release comes before its release (1.0.0-beta < 1.0.0). */
function newer(a, b) {
  const x = parseVersion(a);
  const y = parseVersion(b);
  if (!x || !y) return false;
  for (let i = 0; i < 3; i++) if (x.parts[i] !== y.parts[i]) return x.parts[i] > y.parts[i];
  if (x.pre === y.pre) return false;
  if (!x.pre) return true;
  if (!y.pre) return false;
  return x.pre.localeCompare(y.pre, "en", { numeric: true }) > 0;
}

/** The "What's new" part of release notes (the whole notes when there's no such heading), as plain text. */
function whatsNew(body) {
  const text = String(body || "").replace(/\r\n/g, "\n");
  const m = /^#{2,4}\s*What['’]s new[^\n]*\n([\s\S]*?)(?=^#{1,4}\s|(?![\s\S]))/im.exec(text);
  const part = (m ? m[1] : text).trim();
  return part.replace(/\*\*(.+?)\*\*/g, "$1").replace(/`([^`]+)`/g, "$1").slice(0, 3000);
}

function sha256File(file) {
  return new Promise((resolve, reject) => {
    const hash = crypto.createHash("sha256");
    fs.createReadStream(file)
      .on("error", reject)
      .on("data", (chunk) => hash.update(chunk))
      .on("end", () => resolve(hash.digest("hex")));
  });
}

/** The environment for the installer (and, through it, the app it opens again): this process's own markers removed. */
function cleanEnv(env) {
  const out = {};
  for (const [k, v] of Object.entries(env)) {
    if (/^(ELECTRON_|CHROME_)/i.test(k) || /^NODE_(OPTIONS|CHANNEL_FD|UNIQUE_ID)$/i.test(k)) continue;
    out[k] = v;
  }
  return out;
}

class Updater {
  /**
   * @param {object} o
   * @param {string} o.repo          GitHub repository, "owner/name"
   * @param {string} o.version       this app's version
   * @param {string} o.dir           where installers are downloaded
   * @param {(url: string, init?: object) => Promise<Response>} o.fetch   Electron's net.fetch in the app
   * @param {(msg: string) => void} [o.log]
   * @param {string} [o.api]         GitHub's API (tests point it at a local server; downloads may then come from it)
   * @param {boolean} [o.canInstall] whether install() may run the installer (the installed Windows app)
   * @param {(state: object) => void} [o.onState]
   * @param {Function} [o.spawn]
   * @param {number} [o.stallMs]     give up on a download that sends nothing for this long
   * @param {number} [o.pid]         the process the installer waits for (this app)
   */
  constructor(o) {
    this.repo = o.repo;
    this.version = o.version;
    this.dir = o.dir;
    this.fetch = o.fetch;
    this.log = o.log || (() => undefined);
    this.api = String(o.api || GITHUB_API).replace(/\/+$/, "");
    this.canInstall = !!o.canInstall;
    this.onState = o.onState || (() => undefined);
    this.spawn = o.spawn || spawn;
    this.stallMs = o.stallMs || 60000;
    this.pid = o.pid || process.pid;
    // Installers only come from this repository's releases (or, in a test, from the test server).
    this.allowed = [`https://github.com/${this.repo}/releases/download/`];
    if (this.api !== GITHUB_API) this.allowed.push(new URL(this.api).origin + "/");
    this.state = { status: "idle", current: this.version, canInstall: this.canInstall };
    this.file = "";
    this.running = null;
    this.timers = [];
  }

  set(patch) {
    this.state = { ...this.state, ...patch };
    for (const [k, v] of Object.entries(this.state)) if (v === undefined) delete this.state[k];
    try {
      this.onState(this.state);
    } catch (err) {
      this.log(`Update state listener: ${err.message}`);
    }
  }

  /** Check now and every few hours. */
  start({ firstDelayMs = 15000, everyMs = 4 * 3600 * 1000 } = {}) {
    this.timers.push(setTimeout(() => this.check(), firstDelayMs));
    this.timers.push(setInterval(() => this.check(), everyMs));
  }

  stop() {
    for (const t of this.timers) clearTimeout(t);
    this.timers = [];
  }

  /** Look for a newer version and download it. Resolves with the state; never throws. */
  check() {
    if (!this.running) {
      this.running = this.checkNow()
        .catch((err) => {
          this.log(`Update check failed: ${err.message}`);
          this.set({ status: "error", error: err.message, percent: undefined, checkedAt: Date.now() });
        })
        .finally(() => {
          this.running = null;
        });
    }
    return this.running.then(() => this.state);
  }

  async checkNow() {
    if (this.state.status === "installing") return;
    const ready = this.state.status === "ready";
    if (!ready) this.set({ status: "checking", error: undefined });
    const release = await this.latest();
    const checkedAt = Date.now();
    if (!release || !newer(release.version, this.version) || !release.asset) {
      // No newer version (or its installer isn't uploaded yet: the next check picks it up).
      if (release && release.asset === null && newer(release.version, this.version)) this.log(`Release ${release.version} has no installer yet.`);
      this.file = "";
      this.cleanup("");
      this.set({ status: "latest", version: undefined, notes: undefined, page: undefined, percent: undefined, error: undefined, checkedAt });
      return;
    }
    const { asset } = release;
    const file = path.join(this.dir, asset.name);
    this.set({ version: release.version, notes: release.notes, page: release.page, error: undefined, checkedAt });
    if (ready && this.file === file) return;
    this.cleanup(file);
    if (await this.verified(file, asset)) {
      this.log(`Update ${release.version} was already downloaded.`);
    } else {
      this.log(`Downloading update ${release.version} (${asset.size} bytes)`);
      await this.download(asset, file);
      this.log(`Update ${release.version} downloaded and verified.`);
    }
    this.file = file;
    this.asset = asset;
    this.set({ status: "ready", percent: undefined });
  }

  /** The latest published release, or null when there is none. */
  async latest() {
    let res;
    try {
      res = await this.fetch(`${this.api}/repos/${this.repo}/releases/latest`, {
        headers: { Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": `ReelDistill/${this.version}` },
        signal: AbortSignal.timeout(20000),
      });
    } catch (err) {
      throw new Error(`Couldn't reach GitHub (${err.message}). Is the computer online?`);
    }
    if (res.status === 404) return null; // no release published yet
    if (res.status === 403 || res.status === 429) throw new Error("GitHub asked to wait a little. The app tries again later.");
    if (!res.ok) throw new Error(`GitHub answered HTTP ${res.status}. The app tries again later.`);
    const data = await res.json();
    const version = String(data.tag_name || "").replace(/^v/i, "");
    if (!parseVersion(version) || data.draft || data.prerelease) return null;
    const name = `ReelDistill-Setup-${version}.exe`;
    const a = (Array.isArray(data.assets) ? data.assets : []).find((x) => x && x.name === name && x.state !== "uploading");
    const digest = a && /^sha256:([0-9a-f]{64})$/i.exec(String(a.digest || ""));
    return {
      version,
      notes: whatsNew(data.body),
      page: typeof data.html_url === "string" && data.html_url.startsWith("https://") ? data.html_url : "",
      asset: a ? { name, url: String(a.browser_download_url || ""), size: Number(a.size) || 0, sha256: digest ? digest[1].toLowerCase() : "" } : null,
    };
  }

  /** Is the file already there, complete and unchanged? */
  async verified(file, asset) {
    try {
      const size = fs.statSync(file).size;
      if (!size || (asset.size && size !== asset.size)) return false;
      return !asset.sha256 || (await sha256File(file)) === asset.sha256;
    } catch {
      return false;
    }
  }

  async download(asset, file) {
    if (!this.allowed.some((prefix) => asset.url.startsWith(prefix))) throw new Error("The update's download link isn't one of ReelDistill's releases.");
    if (!asset.sha256) this.log("The release lists no SHA-256 for the installer; checking its size only.");
    fs.mkdirSync(this.dir, { recursive: true });
    const part = `${file}.part`;
    const ctrl = new AbortController();
    let stalled = false;
    let timer = null;
    const watch = () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        stalled = true;
        ctrl.abort();
      }, this.stallMs);
    };
    this.set({ status: "downloading", percent: 0 });
    let fh = null;
    try {
      watch();
      const res = await this.fetch(asset.url, { signal: ctrl.signal, headers: { "User-Agent": `ReelDistill/${this.version}` } });
      if (!res.ok || !res.body) throw new Error(`The download failed (HTTP ${res.status}).`);
      const total = asset.size || Number(res.headers.get("content-length")) || 0;
      const hash = crypto.createHash("sha256");
      fh = await fs.promises.open(part, "w");
      const reader = res.body.getReader();
      let got = 0;
      let shown = 0;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        watch();
        got += value.length;
        if (asset.size && got > asset.size) throw new Error("The download is bigger than GitHub said it would be.");
        hash.update(value);
        await fh.write(value);
        if (total && Date.now() - shown > 300) {
          shown = Date.now();
          this.set({ percent: Math.min(99, Math.floor((got / total) * 100)) });
        }
      }
      await fh.close();
      fh = null;
      if (asset.size && got !== asset.size) throw new Error("The download was cut off.");
      if (asset.sha256 && hash.digest("hex") !== asset.sha256) throw new Error("The download arrived damaged (its checksum doesn't match).");
      fs.renameSync(part, file);
    } catch (err) {
      if (fh) await fh.close().catch(() => undefined);
      fs.rmSync(part, { force: true });
      if (stalled) throw new Error("The download stopped sending data. The app tries again later.");
      if (err && err.name === "AbortError") throw new Error("The download was interrupted.");
      throw err;
    } finally {
      clearTimeout(timer);
    }
  }

  /** Remove downloaded installers other than keep (old versions, interrupted downloads). */
  cleanup(keep) {
    let names = [];
    try {
      names = fs.readdirSync(this.dir);
    } catch {
      return;
    }
    for (const name of names) {
      const p = path.join(this.dir, name);
      if (p === keep) continue;
      try {
        fs.rmSync(p, { force: true, recursive: true });
      } catch {
        /* still in use (an installer that's finishing): next time */
      }
    }
  }

  /** Start the downloaded installer in update mode. The caller quits the app once this resolves. */
  install() {
    // Two clicks (the banner and Settings) must not start Setup twice.
    if (!this.starting) this.starting = this.startInstaller().finally(() => (this.starting = null));
    return this.starting;
  }

  async startInstaller() {
    if (this.state.status !== "ready" || !this.file) throw new Error("No update is ready to install.");
    if (!this.canInstall) throw new Error("This copy of ReelDistill can't update itself. Download the new version from its release page.");
    // It waited in the temp folder: make sure it's still the file that was checked.
    if (!(await this.verified(this.file, this.asset))) {
      this.file = "";
      this.set({ status: "error", error: "The downloaded update changed on disk. The app downloads it again at the next check." });
      throw new Error("The downloaded update changed on disk. Try again in a moment.");
    }
    const child = this.spawn(this.file, ["/UPDATE", `/PID=${this.pid}`], {
      detached: true,
      stdio: "ignore",
      cwd: this.dir,
      env: cleanEnv(process.env),
    });
    await new Promise((resolve, reject) => {
      child.once("spawn", resolve);
      child.once("error", reject);
    });
    child.unref();
    this.log(`Installing update ${this.state.version}: started ${this.file}`);
    this.set({ status: "installing" });
  }
}

module.exports = { Updater, newer, parseVersion, whatsNew, cleanEnv, GITHUB_API };
