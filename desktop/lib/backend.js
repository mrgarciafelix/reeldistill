// Starts the ReelDistill engine (the Python server) and keeps track of it.
//
// Packaged layout (Windows):  resources/runtime/python/python.exe, resources/runtime/ffmpeg/*.exe, resources/ui/
// Development:                 REELDISTILL_PYTHON (or python on PATH) and ../ui/dist

"use strict";

const { spawn, execFile } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const READY_PREFIX = "REELDISTILL_READY ";

function exists(p) {
  try {
    fs.accessSync(p);
    return true;
  } catch {
    return false;
  }
}

/** Where the bundled Python, ffmpeg and interface live. */
function locate(app) {
  const win = process.platform === "win32";
  const res = app.isPackaged ? process.resourcesPath : path.resolve(__dirname, "..", "..");
  const runtime = app.isPackaged ? path.join(res, "runtime") : path.join(res, "packaging", "runtime");
  const bundledPython = win ? path.join(runtime, "python", "python.exe") : path.join(runtime, "python", "bin", "python3");
  let python = process.env.REELDISTILL_PYTHON || "";
  if (!python) python = exists(bundledPython) ? bundledPython : win ? "python" : "python3";
  const ffmpegDir = path.join(runtime, "ffmpeg");
  const ui = app.isPackaged ? path.join(res, "ui") : path.join(res, "ui", "dist");
  return { python, ffmpegDir: exists(ffmpegDir) ? ffmpegDir : "", ui: exists(path.join(ui, "index.html")) ? ui : "", bundled: python === bundledPython };
}

class Backend {
  constructor(app, log) {
    this.app = app;
    this.log = log;
    this.proc = null;
    this.port = 0;
    this.url = "";
    this.token = crypto.randomBytes(24).toString("base64url");
    this.tail = [];
    this.quitting = false;
    this.onExit = null; // (code, signal) => void, for unexpected exits
  }

  remember(line) {
    this.tail.push(line);
    if (this.tail.length > 200) this.tail.splice(0, this.tail.length - 200);
  }

  details() {
    const where = locate(this.app);
    return [`Python: ${where.python}`, `ffmpeg folder: ${where.ffmpegDir || "(not bundled)"}`, `Interface: ${where.ui || "(missing)"}`, "", ...this.tail].join("\n");
  }

  /** Resolves with the server URL once it prints its READY line. */
  start({ timeoutMs = 180000, onSlow } = {}) {
    const where = locate(this.app);
    const env = { ...process.env };
    // A Python set up by the user must not leak into the bundled one.
    for (const k of ["PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "VIRTUAL_ENV", "CONDA_PREFIX"]) delete env[k];
    Object.assign(env, {
      PYTHONUTF8: "1",
      PYTHONIOENCODING: "utf-8",
      PYTHONUNBUFFERED: "1",
      PYTHONNOUSERSITE: "1",
      REELDISTILL_NO_CONSOLE: "1",
      REELDISTILL_TOKEN: this.token,
    });
    if (where.ffmpegDir) env.PATH = where.ffmpegDir + path.delimiter + (env.PATH || env.Path || "");
    if (process.platform === "win32" && env.Path && env.PATH) delete env.Path;

    const args = ["-m", "reeldistill.server", "--desktop", "--parent-pid", String(process.pid)];
    if (where.ui) args.push("--static-dir", where.ui);
    if (process.env.REELDISTILL_DATA_DIR) args.push("--data-dir", process.env.REELDISTILL_DATA_DIR);
    if (process.env.REELDISTILL_LIBRARY_DIR) args.push("--library-dir", process.env.REELDISTILL_LIBRARY_DIR);
    this.log(`Starting the engine: ${where.python} ${args.join(" ")}`);
    this.tail = [];

    return new Promise((resolve, reject) => {
      let settled = false;
      let ready = false;
      let proc;
      try {
        proc = spawn(where.python, args, { env, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
      } catch (err) {
        reject(new Error(`Couldn't start the engine: ${err.message}`));
        return;
      }
      this.proc = proc;
      const slowTimers = [15000, 60000].map((ms, i) => setTimeout(() => !settled && onSlow && onSlow(i), ms));
      const timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        this.log("The engine didn't start in time.");
        reject(new Error("The engine took too long to start."));
      }, timeoutMs);
      const finish = (err, url) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        slowTimers.forEach(clearTimeout);
        err ? reject(err) : resolve(url);
      };

      let buffer = "";
      proc.stdout.setEncoding("utf8");
      proc.stdout.on("data", (chunk) => {
        buffer += chunk;
        let i;
        while ((i = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, i).replace(/\r$/, "");
          buffer = buffer.slice(i + 1);
          if (line.startsWith(READY_PREFIX)) {
            try {
              const info = JSON.parse(line.slice(READY_PREFIX.length));
              this.port = info.port;
              this.url = `http://127.0.0.1:${info.port}/`;
              this.log(`Engine ready on ${this.url} (version ${info.version})`);
              ready = !settled;
              finish(null, this.url);
            } catch (err) {
              finish(new Error(`The engine sent a bad start message: ${err.message}`));
            }
          } else if (line.trim()) {
            this.remember(line);
            this.log(`[engine] ${line}`);
          }
        }
      });
      let errBuffer = "";
      proc.stderr.setEncoding("utf8");
      proc.stderr.on("data", (chunk) => {
        errBuffer += chunk;
        const lines = errBuffer.split(/\r?\n/);
        errBuffer = lines.pop() || "";
        for (const line of lines) {
          if (!line.trim()) continue;
          this.remember(line);
          this.log(`[engine] ${line}`);
        }
      });
      proc.on("error", (err) => {
        this.log(`Engine process error: ${err.message}`);
        finish(new Error(err.code === "ENOENT" ? `Python wasn't found (${where.python}). Reinstalling ReelDistill fixes this.` : err.message));
      });
      proc.on("exit", (code, signal) => {
        if (errBuffer.trim()) {
          this.remember(errBuffer);
          this.log(`[engine] ${errBuffer}`);
          errBuffer = "";
        }
        this.log(`Engine exited (code ${code}, signal ${signal || "none"})`);
        if (this.proc === proc) this.proc = null;
        finish(new Error(`The engine stopped while starting (exit code ${code}).`));
        if (ready && !this.quitting && this.onExit) this.onExit(code, signal);
      });
    });
  }

  async request(method, apiPath, body, { timeoutMs = 60000 } = {}) {
    if (!this.url) throw new Error("The engine isn't running.");
    const res = await fetch(new URL(apiPath, this.url), {
      method,
      headers: { Authorization: `Bearer ${this.token}`, ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: AbortSignal.timeout(timeoutMs),
    });
    const text = await res.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = text;
    }
    if (!res.ok) throw new Error((data && data.detail) || `HTTP ${res.status}`);
    return data;
  }

  /** Ask the engine to stop its runs and exit; kill it if it doesn't. */
  async stop() {
    this.quitting = true;
    const proc = this.proc;
    if (!proc) return;
    const exited = new Promise((resolve) => proc.once("exit", resolve));
    try {
      await Promise.race([this.request("POST", "/api/shutdown"), new Promise((r) => setTimeout(r, 2500))]);
    } catch {
      /* already gone */
    }
    const done = await Promise.race([exited.then(() => true), new Promise((r) => setTimeout(() => r(false), 5000))]);
    if (!done) await killTree(proc.pid, this.log);
  }
}

function killTree(pid, log) {
  return new Promise((resolve) => {
    if (!pid) return resolve();
    if (process.platform === "win32") {
      execFile("taskkill", ["/PID", String(pid), "/T", "/F"], { windowsHide: true }, (err) => {
        if (err) log(`taskkill: ${err.message}`);
        resolve();
      });
    } else {
      try {
        process.kill(pid, "SIGTERM");
      } catch {
        /* gone */
      }
      setTimeout(resolve, 500);
    }
  });
}

module.exports = { Backend, locate };
