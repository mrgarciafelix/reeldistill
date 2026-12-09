// End-to-end checks used by the build: start the real app, run the sample reels with the offline mock AI, and save
// screenshots plus a JSON report. Run with --smoke-test=<folder> (and REELDISTILL_DATA_DIR pointing at a scratch dir).
//
// With REELDISTILL_SMOKE_UPDATE=install|verify it checks an update instead (see runUpdate).

"use strict";

const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(win, expression, timeoutMs = 30000) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    try {
      if (await win.webContents.executeJavaScript(`Boolean(${expression})`, true)) return true;
    } catch {
      /* page is navigating */
    }
    await sleep(300);
  }
  return false;
}

async function shot(win, dir, name) {
  try {
    const image = await win.webContents.capturePage();
    fs.writeFileSync(path.join(dir, `${name}.png`), image.toPNG());
  } catch (err) {
    fs.writeFileSync(path.join(dir, `${name}.error.txt`), String(err && err.stack));
  }
}

async function run({ win, backend, dir, log }) {
  fs.mkdirSync(dir, { recursive: true });
  const report = { ok: false, steps: [] };
  const step = (name, data = {}) => {
    report.steps.push({ name, at: new Date().toISOString(), ...data });
    log(`[smoke] ${name} ${JSON.stringify(data)}`);
  };
  try {
    step("ui-loaded", { wizard: await waitFor(win, "document.querySelector('.wizard, .app')", 60000) });
    await sleep(800);
    await shot(win, dir, "01-start");

    const setup = await backend.request("GET", "/api/setup");
    report.tools = setup.tools;
    report.environment = setup.environment;
    // Everything the installer ships must load, speech recognition and the on-screen text reader included
    // (they need native libraries).
    const broken = setup.tools.filter((t) => t.ok !== true).map((t) => `${t.id}: ${t.detail}`);
    report.tools_ok = broken.length === 0;
    step("tools", { ok: report.tools_ok, broken });

    // The key store: save a dummy key, read it back, forget it.
    const saved = await backend.request("POST", "/api/ai/key", { provider: "gemini", key: "AIza-smoke-test-not-a-real-key-0000000000", force: true });
    const ai = await backend.request("GET", "/api/ai");
    await backend.request("DELETE", "/api/ai/key/gemini");
    const forgotten = await backend.request("GET", "/api/ai");
    report.keystore = { backend: ai.keystore, saved: !!(saved.status && ai.keys.gemini.configured), forgotten: !forgotten.keys.gemini.configured };
    report.keystore.ok = report.keystore.saved && report.keystore.forgotten && (process.platform !== "win32" || ai.keystore === "Windows Credential Manager");
    step("keystore", report.keystore);

    await backend.request("PUT", "/api/ai", { provider: "mock", model: "mock" });
    await backend.request("PUT", "/api/settings", { setup_done: true });
    const created = await backend.request("POST", "/api/collections", { name: "Sample reels", language: "English", source: { kind: "samples" }, start: "full" });
    const cid = created.collection.id;
    const jid = created.job && created.job.id;
    step("run-started", { cid, jid });
    // The interface read the settings at start-up: reload it so it leaves the setup wizard.
    await win.webContents.executeJavaScript(`location.hash = "#/c/${cid}/run"; location.reload();`, true).catch(() => undefined);
    await sleep(1000);
    step("interface-reloaded", { app: await waitFor(win, "document.querySelector('.app .stepper, .app .card')", 30000) });
    await sleep(2500);
    await shot(win, dir, "02-running");

    let job = null;
    const end = Date.now() + 15 * 60 * 1000;
    while (Date.now() < end) {
      job = await backend.request("GET", `/api/jobs/${jid}`);
      if (!["queued", "running"].includes(job.status)) break;
      await sleep(1500);
    }
    report.job = { status: job && job.status, message: job && job.message, problems: job && job.problems, failed_items: job && job.failed_items, counters: job && job.counters };
    report.log_tail = ((job && job.log) || []).slice(-80).map((l) => `${l.level}: ${l.text}`);
    step("run-finished", { status: job && job.status });
    await sleep(1500);
    await shot(win, dir, "03-run-finished");

    const summary = await backend.request("GET", `/api/collections/${cid}`);
    report.collection = { counts: summary.counts, handbook: summary.handbook, outputs: summary.outputs };
    await win.webContents.executeJavaScript(`location.hash = "#/c/${cid}/handbook"`, true);
    const hb = await waitFor(win, "document.querySelector('.hb-section')", 20000);
    await sleep(1000);
    await shot(win, dir, "04-handbook");

    await win.webContents.executeJavaScript(`location.hash = "#/c/${cid}/reels"`, true);
    await waitFor(win, "document.querySelector('.reel')", 20000);
    await sleep(1500);
    await shot(win, dir, "05-reels");

    // "Check everything": the button on the run screen opens the checks, which really test the tools, the disk,
    // speech recognition and the AI (the mock one here) in a separate process.
    await win.webContents.executeJavaScript(`location.hash = "#/c/${cid}/run"`, true);
    await waitFor(win, "document.querySelector('.run-actions')", 20000);
    await win.webContents.executeJavaScript(
      `[...document.querySelectorAll('.run-actions button')].find((b) => b.textContent.includes('Check everything')).click()`,
      true,
    );
    const checked = await waitFor(win, "document.querySelector('[data-preflight=\"done\"]')", 5 * 60000);
    await sleep(800);
    await shot(win, dir, "06-check-everything");
    const pf = (await backend.request("GET", "/api/jobs")).find((j) => j.kind === "preflight");
    const checks = ((pf && pf.result && pf.result.checks) || []).map((c) => ({ id: c.id, status: c.status, detail: c.detail }));
    const byId = Object.fromEntries(checks.map((c) => [c.id, c.status]));
    report.preflight = { shown: checked, status: pf && pf.status, message: pf && pf.message, checks };
    report.preflight.ok = !!checked && checks.length === 6 && checks.every((c) => !["pending", "running"].includes(c.status)) && byId.tools === "ok" && byId.ai === "ok";
    step("check-everything", { ok: report.preflight.ok, statuses: byId });

    report.ok = !!(job && job.status === "done" && hb && summary.handbook && summary.handbook.points > 0 && report.tools_ok && report.keystore.ok && report.preflight.ok);
    step("done", { ok: report.ok });
  } catch (err) {
    report.error = String(err && err.stack);
    step("error", { error: String(err && err.message) });
    await shot(win, dir, "99-error");
  }
  report.engine_tail = backend.tail.slice(-60);
  fs.writeFileSync(path.join(dir, "smoke.json"), JSON.stringify(report, null, 2));
  return report.ok;
}

// The update check, in two starts of the installed app:
//   install  leaves an Instagram login (stand-in cookies in the app's Instagram session), an AI key and settings
//            behind, waits for the update banner (REELDISTILL_UPDATE_API serves a newer version) and presses
//            "Restart and update". The app quits; Setup replaces it and opens it again.
//   verify   (a later start) checks that the login, the key and the settings are all still there, then removes them.
async function runUpdate({ win, backend, dir, log, phase, instagram, version }) {
  const { session } = require("electron");
  fs.mkdirSync(dir, { recursive: true });
  const report = { phase, version, ok: false, steps: [] };
  const save = () => fs.writeFileSync(path.join(dir, `update-${phase}.json`), JSON.stringify(report, null, 2));
  const step = (name, data = {}) => {
    report.steps.push({ name, at: new Date().toISOString(), ...data });
    log(`[smoke:update] ${name} ${JSON.stringify(data)}`);
  };
  const expectedFile = path.join(dir, "update-expected.json");
  const ig = session.fromPartition("persist:instagram");
  try {
    step("ui-loaded", { ok: await waitFor(win, "document.querySelector('.wizard, .app')", 60000) });
    if (phase === "install") {
      const expected = { sessionid: `update-test-${crypto.randomBytes(8).toString("hex")}`, ds_user_id: "1234567890", username: "update_check" };
      const expirationDate = Math.floor(Date.now() / 1000) + 365 * 86400;
      for (const [name, value] of [["sessionid", expected.sessionid], ["ds_user_id", expected.ds_user_id], ["csrftoken", "update-test-csrf"]]) {
        await ig.cookies.set({ url: "https://www.instagram.com/", domain: ".instagram.com", path: "/", name, value, secure: true, httpOnly: name !== "csrftoken", expirationDate });
      }
      await ig.cookies.flushStore();
      const status = await instagram.syncToEngine(backend, expected.username);
      step("instagram-login", { connected: !!(status && status.connected), username: status && status.username });
      await backend.request("POST", "/api/ai/key", { provider: "gemini", key: "AIza-update-test-not-a-real-key-000000000", force: true });
      await backend.request("PUT", "/api/ai", { provider: "gemini" });
      await backend.request("PUT", "/api/settings", { setup_done: true, default_language: "Spanish" });
      fs.writeFileSync(expectedFile, JSON.stringify(expected));
      step("left-behind", expected);
      await win.webContents.executeJavaScript(`location.hash = "#/"; location.reload();`, true).catch(() => undefined);
      await sleep(1000);
      const banner = await waitFor(win, "document.querySelector('[data-update=\"ready\"] .update-install')", 10 * 60000);
      step("banner", { shown: banner });
      await sleep(800);
      await shot(win, dir, "update-1-banner");
      if (!banner) throw new Error("The update banner didn't appear.");
      report.ok = true;
      save();
      // From here the app quits for the update: this only returns if it doesn't.
      await win.webContents.executeJavaScript(`document.querySelector('[data-update="ready"] .update-install').click()`, true);
      step("pressed-update");
      await sleep(90000);
      throw new Error("The app didn't close for the update.");
    }

    // verify
    const expected = JSON.parse(fs.readFileSync(expectedFile, "utf8"));
    const cookies = await ig.cookies.get({});
    const cookie = (name) => cookies.find((c) => c.name === name && (c.domain || "").includes("instagram.com"));
    report.instagram_cookies = {
      sessionid: !!cookie("sessionid") && cookie("sessionid").value === expected.sessionid,
      ds_user_id: !!cookie("ds_user_id") && cookie("ds_user_id").value === expected.ds_user_id,
    };
    const status = await backend.request("GET", "/api/instagram");
    report.instagram_engine = { connected: status.connected, username: status.username };
    const ai = await backend.request("GET", "/api/ai");
    report.ai = { provider: ai.provider, key_saved: !!(ai.keys && ai.keys.gemini && ai.keys.gemini.configured) };
    const settings = (await backend.request("GET", "/api/settings")).settings || {};
    report.settings = { setup_done: settings.setup_done, default_language: settings.default_language };
    step("checked", { cookies: report.instagram_cookies, engine: report.instagram_engine, ai: report.ai, settings: report.settings });
    await win.webContents.executeJavaScript(`location.hash = "#/settings/instagram"; location.reload();`, true).catch(() => undefined);
    await waitFor(win, "document.querySelector('.app .card')", 30000);
    await sleep(1500);
    await shot(win, dir, "update-2-still-logged-in");
    report.ok =
      report.instagram_cookies.sessionid &&
      report.instagram_cookies.ds_user_id &&
      status.connected === true &&
      status.username === expected.username &&
      report.ai.provider === "gemini" &&
      report.ai.key_saved &&
      settings.setup_done === true &&
      settings.default_language === "Spanish";
    step("done", { ok: report.ok });
    // Leave nothing behind.
    await backend.request("DELETE", "/api/ai/key/gemini").catch(() => undefined);
    await backend.request("DELETE", "/api/instagram").catch(() => undefined);
    await instagram.logout().catch(() => undefined);
  } catch (err) {
    report.ok = false;
    report.error = String(err && err.stack);
    step("error", { error: String(err && err.message) });
    await shot(win, dir, `update-${phase}-error`);
  }
  report.engine_tail = backend.tail.slice(-40);
  save();
  return report.ok;
}

module.exports = { run, runUpdate };
