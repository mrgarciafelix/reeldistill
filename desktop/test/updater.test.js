// Tests for lib/updater.js against a local stand-in for GitHub's release API. Run with: npm test (node --test test/)

"use strict";

const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { test, beforeEach, afterEach } = require("node:test");

const { Updater, newer, whatsNew, cleanEnv } = require("../lib/updater");

const REPO = "owner/reeldistill";
const INSTALLER = crypto.randomBytes(300_000); // stands in for the installer

let server;
let api;
let dir;
let release; // what /releases/latest answers (null: 404)
let requests;
let downloadBody; // what the download sends (default: INSTALLER)
let stallAfter; // send this many bytes, then nothing

function sha(buf) {
  return crypto.createHash("sha256").update(buf).digest("hex");
}

function makeRelease(version, overrides = {}) {
  const name = `ReelDistill-Setup-${version}.exe`;
  return {
    tag_name: `v${version}`,
    draft: false,
    prerelease: false,
    html_url: `https://github.com/${REPO}/releases/tag/v${version}`,
    body: `### What's new in ${version}\n\n- **Speech** works again.\n- Faster \`Ollama\`.\n\n## ReelDistill for Windows\n\nLong intro.`,
    assets: [
      { name: `ReelDistill-${version}-win-x64.zip`, size: 5, digest: `sha256:${"0".repeat(64)}`, browser_download_url: `${api}/download/zip` },
      { name, size: INSTALLER.length, digest: `sha256:${sha(INSTALLER)}`, browser_download_url: `${api}/download/${name}`, state: "uploaded" },
    ],
    ...overrides,
  };
}

beforeEach(async () => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), "rd-update-test-"));
  requests = [];
  downloadBody = INSTALLER;
  stallAfter = 0;
  server = http.createServer((req, res) => {
    requests.push(req.url);
    if (req.url === `/repos/${REPO}/releases/latest`) {
      if (!release) return res.writeHead(404).end("{}");
      res.writeHead(200, { "Content-Type": "application/json" });
      return res.end(JSON.stringify(release));
    }
    if (req.url.startsWith("/download/")) {
      res.writeHead(200, { "Content-Type": "application/octet-stream", "Content-Length": String(downloadBody.length) });
      if (stallAfter) {
        res.write(downloadBody.subarray(0, stallAfter)); // then nothing more
        return;
      }
      return res.end(downloadBody);
    }
    res.writeHead(404).end();
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  api = `http://127.0.0.1:${server.address().port}`;
  release = makeRelease("0.3.0");
});

afterEach(async () => {
  server.closeAllConnections();
  await new Promise((r) => server.close(r));
  fs.rmSync(dir, { recursive: true, force: true });
});

function makeUpdater(extra = {}) {
  const states = [];
  const u = new Updater({
    repo: REPO,
    version: "0.2.1",
    dir,
    api,
    fetch: (url, init) => fetch(url, init),
    canInstall: true,
    onState: (s) => states.push(s),
    pid: 4242,
    ...extra,
  });
  return { u, states };
}

test("versions compare like releases do", () => {
  assert.equal(newer("0.2.1", "0.2.0"), true);
  assert.equal(newer("v0.10.0", "0.9.9"), true);
  assert.equal(newer("1.0.0", "1.0.0"), false);
  assert.equal(newer("0.2.0", "0.2.1"), false);
  assert.equal(newer("1.0.0", "1.0.0-beta.2"), true);
  assert.equal(newer("1.0.0-beta.10", "1.0.0-beta.2"), true);
  assert.equal(newer("1.0.0-beta", "1.0.0"), false);
  assert.equal(newer("garbage", "0.1.0"), false);
  assert.equal(newer("0.3.0", ""), false);
});

test("release notes: only the What's new part, as plain text", () => {
  assert.equal(whatsNew(makeRelease("0.3.0").body), "- Speech works again.\n- Faster Ollama.");
  assert.equal(whatsNew("Just a line."), "Just a line.");
  assert.equal(whatsNew("## What’s new\n- One\n"), "- One");
});

test("a newer release is downloaded, checked and offered", async () => {
  const { u, states } = makeUpdater();
  const state = await u.check();
  assert.equal(state.status, "ready");
  assert.equal(state.version, "0.3.0");
  assert.equal(state.notes, "- Speech works again.\n- Faster Ollama.");
  assert.equal(state.page, `https://github.com/${REPO}/releases/tag/v0.3.0`);
  assert.equal(state.canInstall, true);
  const file = path.join(dir, "ReelDistill-Setup-0.3.0.exe");
  assert.deepEqual(fs.readFileSync(file), INSTALLER);
  assert.deepEqual(fs.readdirSync(dir), ["ReelDistill-Setup-0.3.0.exe"]);
  assert.ok(states.some((s) => s.status === "downloading"));
  assert.equal(requests.filter((r) => r.startsWith("/download/")).length, 1);
  // The next check finds it already downloaded.
  const again = await u.check();
  assert.equal(again.status, "ready");
  assert.equal(requests.filter((r) => r.startsWith("/download/")).length, 1);
  // So does a fresh start of the app.
  const { u: u2 } = makeUpdater();
  assert.equal((await u2.check()).status, "ready");
  assert.equal(requests.filter((r) => r.startsWith("/download/")).length, 1);
});

test("the same or an older version is not offered, and old downloads are removed", async () => {
  fs.writeFileSync(path.join(dir, "ReelDistill-Setup-0.2.1.exe"), "old");
  fs.writeFileSync(path.join(dir, "ReelDistill-Setup-0.3.0.exe.part"), "partial");
  release = makeRelease("0.2.1");
  const { u } = makeUpdater();
  const state = await u.check();
  assert.equal(state.status, "latest");
  assert.equal(state.version, undefined);
  assert.ok(state.checkedAt > 0);
  assert.deepEqual(fs.readdirSync(dir), []);
  assert.equal(requests.filter((r) => r.startsWith("/download/")).length, 0);
});

test("no release yet, or one whose installer isn't uploaded yet, is not an error", async () => {
  release = null;
  const { u } = makeUpdater();
  assert.equal((await u.check()).status, "latest");
  release = makeRelease("0.3.0", { assets: [] });
  assert.equal((await u.check()).status, "latest");
});

test("a damaged download is thrown away", async () => {
  downloadBody = Buffer.from(INSTALLER);
  downloadBody[1000] ^= 0xff;
  const { u } = makeUpdater();
  const state = await u.check();
  assert.equal(state.status, "error");
  assert.match(state.error, /damaged/);
  assert.deepEqual(fs.readdirSync(dir), []);
});

test("a cut-off download is thrown away", async () => {
  downloadBody = INSTALLER.subarray(0, 1000);
  const { u } = makeUpdater();
  const state = await u.check();
  assert.equal(state.status, "error");
  assert.match(state.error, /cut off/);
  assert.deepEqual(fs.readdirSync(dir), []);
});

test("a download that stops sending data gives up", async () => {
  stallAfter = 4096;
  const { u } = makeUpdater({ stallMs: 300 });
  const state = await u.check();
  assert.equal(state.status, "error");
  assert.match(state.error, /stopped sending data/);
  assert.deepEqual(fs.readdirSync(dir), []);
});

test("installers only come from the repository's releases", async () => {
  release = makeRelease("0.3.0");
  release.assets[1].browser_download_url = "https://example.com/ReelDistill-Setup-0.3.0.exe";
  const { u } = makeUpdater();
  const state = await u.check();
  assert.equal(state.status, "error");
  assert.match(state.error, /isn't one of ReelDistill's releases/);
  // Against GitHub itself, only github.com/<repo>/releases/download/ is allowed.
  const real = new Updater({ repo: REPO, version: "0.2.1", dir, fetch });
  assert.deepEqual(real.allowed, [`https://github.com/${REPO}/releases/download/`]);
});

test("GitHub being busy or unreachable is reported, then retried", async () => {
  const { u } = makeUpdater({ fetch: async () => new Response("{}", { status: 403 }) });
  let state = await u.check();
  assert.equal(state.status, "error");
  assert.match(state.error, /GitHub asked to wait/);
  const offline = makeUpdater({
    fetch: async () => {
      throw new TypeError("fetch failed");
    },
  }).u;
  state = await offline.check();
  assert.equal(state.status, "error");
  assert.match(state.error, /Couldn't reach GitHub/);
});

test("checks don't overlap", async () => {
  const { u } = makeUpdater();
  const [a, b] = await Promise.all([u.check(), u.check()]);
  assert.equal(a.status, "ready");
  assert.equal(b.status, "ready");
  assert.equal(requests.filter((r) => r.endsWith("/releases/latest")).length, 1);
});

test("install starts Setup in update mode, detached, and waits for it to start", async () => {
  const calls = [];
  const fakeSpawn = (file, args, opts) => {
    calls.push({ file, args, opts });
    const child = new EventEmitter();
    child.unref = () => (child.unrefed = true);
    setImmediate(() => child.emit("spawn"));
    calls.child = child;
    return child;
  };
  const { u } = makeUpdater({ spawn: fakeSpawn });
  await assert.rejects(u.install(), /No update is ready/);
  await u.check();
  await Promise.all([u.install(), u.install()]); // a double click starts Setup once
  assert.equal(calls.length, 1);
  await assert.rejects(u.install(), /No update is ready/); // and not again once it's installing
  assert.equal(calls[0].file, path.join(dir, "ReelDistill-Setup-0.3.0.exe"));
  assert.deepEqual(calls[0].args, ["/UPDATE", "/PID=4242"]);
  assert.equal(calls[0].opts.detached, true);
  assert.equal(calls[0].opts.stdio, "ignore");
  assert.equal(calls.child.unrefed, true);
  assert.equal(u.state.status, "installing");
  // While installing, checks change nothing.
  assert.equal((await u.check()).status, "installing");
});

test("install refuses a file that changed after the check, and copies that can't update themselves", async () => {
  const { u } = makeUpdater({ spawn: () => assert.fail("must not start") });
  await u.check();
  fs.writeFileSync(path.join(dir, "ReelDistill-Setup-0.3.0.exe"), "tampered");
  await assert.rejects(u.install(), /changed on disk/);
  assert.equal(u.state.status, "error");

  const portable = makeUpdater({ canInstall: false, spawn: () => assert.fail("must not start") }).u;
  await portable.check();
  assert.equal(portable.state.status, "ready");
  assert.equal(portable.state.canInstall, false);
  await assert.rejects(portable.install(), /can't update itself/);
});

test("a failed start of Setup is reported", async () => {
  const failingSpawn = () => {
    const child = new EventEmitter();
    child.unref = () => undefined;
    setImmediate(() => child.emit("error", Object.assign(new Error("spawn EACCES"), { code: "EACCES" })));
    return child;
  };
  const { u } = makeUpdater({ spawn: failingSpawn });
  await u.check();
  await assert.rejects(u.install(), /EACCES/);
  assert.equal(u.state.status, "ready");
});

test("Setup gets the environment without this process's Electron markers", () => {
  const env = cleanEnv({ PATH: "x", ELECTRON_RUN_AS_NODE: "1", NODE_OPTIONS: "--inspect", CHROME_CRASHPAD_PIPE_NAME: "p", REELDISTILL_UPDATE_API: "y" });
  assert.deepEqual(env, { PATH: "x", REELDISTILL_UPDATE_API: "y" });
});
