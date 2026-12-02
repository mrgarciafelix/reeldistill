// End-to-end check used by the build: start the real app, run the sample reels with the offline mock AI, and save
// screenshots plus a JSON report. Run with --smoke-test=<folder> (and REELDISTILL_DATA_DIR pointing at a scratch dir).

"use strict";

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

    report.ok = !!(job && job.status === "done" && hb && summary.handbook && summary.handbook.points > 0 && report.tools_ok && report.keystore.ok);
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

module.exports = { run };
