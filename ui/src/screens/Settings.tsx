import { ArrowUpCircle, Bot, FolderInput, FolderOpen, Info, Instagram, KeyRound, Library, LogIn, LogOut, Mic, RefreshCw, RotateCcw, Wand2 } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { api, type AIStatus, type Job } from "../api";
import GpuSpeech from "../components/GpuSpeech";
import SpeechPicker from "../components/SpeechPicker";
import { Badge, Button, Callout, Field, Progress, StatusIcon, Tabs } from "../components/ui";
import { desktop, isDesktop, openExternal } from "../desktop";
import InstagramModal, { connectInstagram, InstagramStatusLine } from "../modals/Instagram";
import { LANGUAGES } from "../modals/NewCollection";
import { bumpVersion, isActive, refreshSetup, toast, useJob, useStore } from "../store";
import { checkForUpdates, installUpdate, useUpdate } from "../update";
import { ago, go } from "../util";
import { AIChooser, TOOL_LABELS } from "./Setup";

type Section = "ai" | "speech" | "instagram" | "library" | "about";
const SECTIONS: Section[] = ["ai", "speech", "instagram", "library", "about"];

export default function Settings({ section }: { section: string }) {
  const current: Section = (SECTIONS as string[]).includes(section) ? (section as Section) : "ai";
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Settings</h1>
          <p>These apply to every collection. Each collection's own options are in its Settings tab.</p>
        </div>
      </div>
      <Tabs<Section>
        value={current}
        onChange={(s) => go(`settings/${s}`)}
        tabs={[
          { id: "ai", label: <span className="row" style={{ gap: 6 }}><Bot size={15} /> AI</span> },
          { id: "speech", label: <span className="row" style={{ gap: 6 }}><Mic size={15} /> Speech</span> },
          { id: "instagram", label: <span className="row" style={{ gap: 6 }}><Instagram size={15} /> Instagram</span> },
          { id: "library", label: <span className="row" style={{ gap: 6 }}><Library size={15} /> Library</span> },
          { id: "about", label: <span className="row" style={{ gap: 6 }}><Info size={15} /> About</span> },
        ]}
      />
      <div className="tab-body" style={{ maxWidth: 820 }}>
        {current === "ai" && <AISection />}
        {current === "speech" && <SpeechSection />}
        {current === "instagram" && <InstagramSection />}
        {current === "library" && <LibrarySection />}
        {current === "about" && <AboutSection />}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// AI
// ---------------------------------------------------------------------------

function AISection() {
  const setup = useStore((s) => s.setup)!;
  const ai = setup.ai;
  return (
    <div className="col gap-lg">
      <div className="card">
        <h3>Which AI reads your reels</h3>
        <AIChooser />
        <p className="small muted mt">
          <KeyRound size={13} style={{ verticalAlign: "-2px" }} /> Keys are kept in {ai.keystore || "this computer's credential store"}, never in a
          collection's files, and are only sent to the provider you chose.
        </p>
      </div>
      {ai.ready && <AIAdvanced ai={ai} />}
    </div>
  );
}

function AIAdvanced({ ai }: { ai: AIStatus }) {
  const [models, setModels] = useState<string[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [ollamaUrl, setOllamaUrl] = useState(ai.ollama_url);

  const loadModels = async () => {
    setLoading(true);
    setError("");
    try {
      const r = await api.post<{ ok: boolean; models: string[]; error?: string }>("/api/ai/check", { provider: ai.provider });
      if (r.ok) setModels(r.models);
      else setError(r.error || "Couldn't list the models.");
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (ai.provider !== "mock") loadModels();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ai.provider]);

  const update = async (patch: Partial<AIStatus>) => {
    try {
      await api.put("/api/ai", patch);
      await refreshSetup();
      toast("Saved. It applies from the next run.", "success");
    } catch (e: any) {
      toast(e.message, "error");
    }
  };

  const list = models ? (models.includes(ai.model) || !ai.model ? models : [ai.model, ...models]) : [ai.model];

  return (
    <div className="card">
      <h3>Advanced</h3>
      <div className="col mt">
        <Field label="Model" help={error || "The default is chosen for you. A bigger model is more accurate but slower, and uses more of a free quota."}>
          <div className="input-row">
            <select value={ai.model} onChange={(e) => update({ model: e.target.value })}>
              {list.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
            <Button kind="ghost" icon={<RefreshCw size={14} />} busy={loading} onClick={loadModels} title="Refresh the list">
              Refresh
            </Button>
          </div>
        </Field>
        <Field label="Model for merging and fact-checking" help="Optional. A stronger model here improves the handbook without making every reel more expensive.">
          <select value={ai.synth_model} onChange={(e) => update({ synth_model: e.target.value })}>
            <option value="">Same as above</option>
            {(models || []).map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        </Field>
        {ai.provider === "gemini" && (
          <>
            <Field label="What the AI watches" help="Sending the whole video catches more, but uses much more of the free quota.">
              <select value={ai.video_mode} onChange={(e) => update({ video_mode: e.target.value })}>
                <option value="frames">Key frames, transcript and caption (recommended)</option>
                <option value="native">The whole video</option>
              </select>
            </Field>
            <label className="check">
              <input type="checkbox" checked={ai.grounded_verification} onChange={(e) => update({ grounded_verification: e.target.checked })} />
              <span>
                <span style={{ fontWeight: 550 }}>Fact-check with Google Search</span>
                <span className="field-help" style={{ display: "block" }}>
                  The AI searches the web before judging each point, and the handbook lists the pages it found. Better for recent topics; slower,
                  and it has its own daily limit.
                </span>
              </span>
            </label>
          </>
        )}
        {ai.provider === "ollama" && (
          <Field label="Ollama address" help="Change it only if Ollama runs on another computer.">
            <div className="input-row">
              <input type="text" value={ollamaUrl} onChange={(e) => setOllamaUrl(e.target.value)} />
              <Button onClick={() => update({ ollama_url: ollamaUrl })} disabled={ollamaUrl === ai.ollama_url}>
                Save
              </Button>
            </div>
          </Field>
        )}
        {!ai.vision && (
          <Callout tone="warn" title="This model can't see images">
            It only reads the transcript, captions and on-screen text. Pick a vision model (one with “vl” or “vision” in its name) for better results.
          </Callout>
        )}
        {ai.keys[ai.provider]?.configured && ai.keys[ai.provider]?.source !== "environment" && (
          <div className="row">
            <Button
              kind="ghost"
              size="sm"
              onClick={async () => {
                await api.del(`/api/ai/key/${ai.provider}`);
                await refreshSetup();
                toast("The key was removed from this computer.");
              }}
            >
              Forget the {ai.provider === "gemini" ? "Gemini" : ai.provider === "anthropic" ? "Anthropic" : "OpenAI"} key ({ai.keys[ai.provider].masked})
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// speech
// ---------------------------------------------------------------------------

function SpeechSection() {
  const setup = useStore((s) => s.setup)!;
  return (
    <div className="card">
      <h3>Speech recognition</h3>
      <p className="muted mt">Turns what creators say into text. It runs on this computer: the audio never leaves it.</p>
      <div className="mt">
        <SpeechPicker speech={setup.speech} />
        <GpuSpeech speech={setup.speech} />
      </div>
      <div className="row mt">
        <Button kind="ghost" size="sm" icon={<FolderOpen size={14} />} onClick={() => api.post("/api/open-folder", { target: "models" })}>
          Open the models folder
        </Button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Instagram
// ---------------------------------------------------------------------------

function InstagramSection() {
  const setup = useStore((s) => s.setup)!;
  const st = setup.instagram;
  const [modal, setModal] = useState(false);
  const [busy, setBusy] = useState("");
  const [url, setUrl] = useState("");
  const [checkId, setCheckId] = useState<string | null>(null);
  const check = useJob(checkId);

  const login = async () => {
    setBusy("login");
    try {
      if (desktop) await connectInstagram();
      else setModal(true);
    } finally {
      setBusy("");
    }
  };

  const logout = async () => {
    setBusy("logout");
    try {
      if (desktop) await desktop.instagramLogout();
      await api.del("/api/instagram");
      await refreshSetup();
      toast("Logged out of Instagram in ReelDistill.");
    } finally {
      setBusy("");
    }
  };

  const runCheck = async () => {
    try {
      const job = await api.post<Job>("/api/instagram/check", { url });
      setCheckId(job.id);
    } catch (e: any) {
      toast(e.message, "error");
    }
  };

  return (
    <div className="col gap-lg">
      <div className="card">
        <div className="row between wrap">
          <div className="row">
            <StatusIcon ok={st.connected && !st.expired ? true : st.expired ? false : null} />
            <div>
              <h3>
                <InstagramStatusLine st={st} />
              </h3>
              {st.mode === "app" && st.session_expires && st.connected && (
                <div className="small muted">The login lasts until about {new Date(st.session_expires * 1000).toLocaleDateString()}.</div>
              )}
            </div>
          </div>
          <div className="row">
            {st.mode === "app" &&
              (st.connected ? (
                <Button kind="ghost" icon={<LogOut size={15} />} busy={busy === "logout"} onClick={logout}>
                  Log out
                </Button>
              ) : (
                <Button kind="primary" icon={<LogIn size={15} />} busy={busy === "login"} onClick={login}>
                  {st.expired ? "Log in again" : "Log in to Instagram"}
                </Button>
              ))}
            <Button kind="ghost" onClick={() => setModal(true)}>
              Login options
            </Button>
          </div>
        </div>
        <ul className="small muted mt">
          <li>Use the account that owns the collections: saved collections are private.</li>
          <li>You log in on Instagram's own page. ReelDistill never sees your password, and the session stays on this computer.</li>
          <li>Downloads pause between posts on purpose. This can't be sped up: going faster gets accounts flagged.</li>
        </ul>
      </div>

      <div className="card">
        <h3>Check that the app can see a collection</h3>
        <p className="small muted mt">Paste a collection's link. The app asks Instagram for its first post, without downloading anything.</p>
        <div className="input-row mt">
          <input type="text" placeholder="https://www.instagram.com/you/saved/collection-name/1234567890/" value={url} onChange={(e) => setUrl(e.target.value)} />
          <Button onClick={runCheck} disabled={!url || isActive(check)} busy={isActive(check)}>
            Check
          </Button>
        </div>
        {check && (
          <div className="mt">
            {isActive(check) ? (
              <>
                <div className="small muted">{check.progress.label || "Checking…"}</div>
                <Progress value={null} />
              </>
            ) : check.status === "done" ? (
              <Callout tone="good" title={check.message || "The app can see your collection."}>
                {check.result?.sample ? `First post: ${check.result.sample}` : null}
              </Callout>
            ) : (
              <Callout tone="bad" title={check.message || "Instagram didn't return any post."}>
                {check.problems?.[0]?.message || "Check that you're logged in with the account that owns the collection."}
              </Callout>
            )}
          </div>
        )}
      </div>
      {modal && <InstagramModal onClose={() => setModal(false)} />}
    </div>
  );
}

// ---------------------------------------------------------------------------
// library
// ---------------------------------------------------------------------------

function LibrarySection() {
  const setup = useStore((s) => s.setup)!;
  const [dir, setDir] = useState(setup.library_dir);
  const [busy, setBusy] = useState("");
  const [importPath, setImportPath] = useState("");

  const save = async (patch: Record<string, unknown>) => {
    setBusy(Object.keys(patch)[0]);
    try {
      await api.put("/api/settings", patch);
      await refreshSetup();
      toast("Saved.", "success");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy("");
    }
  };

  const doImport = async (path: string) => {
    setBusy("import");
    try {
      const c = await api.post("/api/collections/import", { path });
      bumpVersion();
      toast(`Added ${c.name}.`, "success");
      go(`c/${c.id}/handbook`);
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy("");
    }
  };

  return (
    <div className="col gap-lg">
      <div className="card">
        <h3>Where collections are saved</h3>
        <p className="small muted mt">New collections get a folder here with the downloaded reels and the handbook. Existing collections stay where they are.</p>
        <div className="input-row mt">
          <input type="text" value={dir} onChange={(e) => setDir(e.target.value)} />
          {desktop && (
            <Button
              onClick={async () => {
                const p = await desktop!.pickFolder({ title: "Where should new collections go?", defaultPath: dir });
                if (p) {
                  setDir(p);
                  save({ library_dir: p });
                }
              }}
            >
              Browse…
            </Button>
          )}
          <Button kind="primary" disabled={dir === setup.library_dir} busy={busy === "library_dir"} onClick={() => save({ library_dir: dir })}>
            Save
          </Button>
        </div>
        <div className="row mt">
          <Button kind="ghost" size="sm" icon={<FolderOpen size={14} />} onClick={() => api.post("/api/open-folder", { target: "library" })}>
            Open the folder
          </Button>
        </div>
      </div>

      <div className="card">
        <h3>Language of new handbooks</h3>
        <p className="small muted mt">Each collection can use its own language too (in its Settings tab).</p>
        <select className="mt" value={setup.default_language} onChange={(e) => save({ default_language: e.target.value })} style={{ maxWidth: 260 }}>
          {[...LANGUAGES, ...(LANGUAGES.includes(setup.default_language) ? [] : [setup.default_language])].map((l) => (
            <option key={l}>{l}</option>
          ))}
        </select>
      </div>

      <div className="card">
        <h3>Add a collection made earlier</h3>
        <p className="small muted mt">A folder with a reeldistill.toml in it, for example from the command-line version or another computer.</p>
        <div className="input-row mt">
          <input type="text" placeholder="Folder path" value={importPath} onChange={(e) => setImportPath(e.target.value)} />
          {desktop && (
            <Button
              icon={<FolderInput size={15} />}
              onClick={async () => {
                const p = await desktop!.pickFolder({ title: "Choose a collection folder" });
                if (p) doImport(p);
              }}
            >
              Browse…
            </Button>
          )}
          <Button disabled={!importPath} busy={busy === "import"} onClick={() => doImport(importPath)}>
            Add
          </Button>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// about
// ---------------------------------------------------------------------------

function UpdatesCard() {
  const u = useUpdate();
  const [installing, setInstalling] = useState(false);
  if (!u || u.status === "off") return null;
  const busy = u.status === "checking" || u.status === "downloading";
  let line: ReactNode;
  switch (u.status) {
    case "checking":
      line = "Looking for a new version…";
      break;
    case "downloading":
      line = `Downloading ReelDistill ${u.version} in the background… ${u.percent ?? 0}%`;
      break;
    case "ready":
      line = u.canInstall
        ? `ReelDistill ${u.version} is downloaded and ready to install.`
        : `ReelDistill ${u.version} is out. This copy can't update itself: get it from the release page.`;
      break;
    case "installing":
      line = `Closing ReelDistill to install ${u.version}…`;
      break;
    case "latest":
      line = `You have the latest version.${u.checkedAt ? ` Checked ${ago(new Date(u.checkedAt).toISOString())}.` : ""}`;
      break;
    case "error":
      line = `Couldn't check for a new version: ${u.error}`;
      break;
    default:
      line = "ReelDistill looks for new versions when it starts and every few hours.";
  }
  return (
    <div className="card">
      <div className="row between wrap">
        <div className="grow">
          <h3 className="row" style={{ gap: 8 }}>
            <ArrowUpCircle size={17} /> Updates
          </h3>
          <div className="small muted mt" style={{ marginTop: 4 }}>
            {line}
          </div>
        </div>
        <div className="row">
          {u.status === "ready" && u.canInstall ? (
            <Button
              kind="primary"
              className="update-install"
              busy={installing}
              onClick={async () => {
                setInstalling(true);
                await installUpdate();
                setInstalling(false);
              }}
            >
              Restart and update
            </Button>
          ) : u.status === "ready" && u.page ? (
            <Button kind="primary" onClick={() => openExternal(u.page!)}>
              Open the download page
            </Button>
          ) : (
            <Button icon={<RefreshCw size={15} />} busy={busy} disabled={u.status === "installing"} onClick={() => checkForUpdates()}>
              Check for updates
            </Button>
          )}
        </div>
      </div>
      {u.status === "downloading" && (
        <div className="mt">
          <Progress value={u.percent ?? 0} />
        </div>
      )}
      {u.notes && (u.status === "ready" || u.status === "downloading") && (
        <div className="mt">
          <div className="small" style={{ fontWeight: 600 }}>
            What's new in {u.version}
          </div>
          <div className="small muted" style={{ whiteSpace: "pre-wrap", marginTop: 4, lineHeight: 1.5 }}>
            {u.notes}
          </div>
        </div>
      )}
      <p className="small muted mt">
        An update replaces only the program files. Your Instagram login, AI keys, settings, speech model and collections stay as they are.
      </p>
    </div>
  );
}

function AboutSection() {
  const setup = useStore((s) => s.setup)!;
  const [busy, setBusy] = useState(false);
  return (
    <div className="col gap-lg">
      <div className="card">
        <div className="row between wrap">
          <div>
            <h3>ReelDistill {setup.version}</h3>
            <div className="small muted">{isDesktop ? `Desktop app ${desktop!.version}` : "Running in a browser"}</div>
          </div>
          <div className="row">
            <Button icon={<Wand2 size={15} />} onClick={() => go("setup")}>
              Run the setup again
            </Button>
            {desktop && (
              <Button kind="ghost" icon={<RotateCcw size={15} />} onClick={() => desktop!.relaunch()}>
                Restart
              </Button>
            )}
          </div>
        </div>
        <dl className="kv mt">
          {Object.entries(setup.environment || {}).map(([k, v]) => (
            <div key={k} style={{ display: "contents" }}>
              <dt>{k}</dt>
              <dd style={{ wordBreak: "break-all" }}>{v}</dd>
            </div>
          ))}
          <dt>App data</dt>
          <dd style={{ wordBreak: "break-all" }}>{setup.data_dir}</dd>
        </dl>
      </div>

      <UpdatesCard />

      <div className="card">
        <div className="row between">
          <h3>Built-in tools</h3>
          <Button
            size="sm"
            kind="ghost"
            icon={<RefreshCw size={14} />}
            busy={busy}
            onClick={async () => {
              setBusy(true);
              await refreshSetup();
              setBusy(false);
            }}
          >
            Check again
          </Button>
        </div>
        <div className="check-list mt">
          {setup.tools.map((t) => (
            <div key={t.id} className="check-row">
              <StatusIcon ok={t.ok} />
              <div className="grow">
                <div style={{ fontWeight: 550 }}>
                  {TOOL_LABELS[t.id] || t.label} {t.ok === null && <Badge>optional</Badge>}
                </div>
                <div className="detail">{t.ok === false && t.fix ? t.fix : t.detail}</div>
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <h3>When something goes wrong</h3>
        <p className="small muted mt">The logs say what happened. They contain no keys or passwords.</p>
        <div className="row mt">
          <Button size="sm" icon={<FolderOpen size={14} />} onClick={() => api.post("/api/open-folder", { target: "logs" })}>
            Open the logs folder
          </Button>
          <Button size="sm" kind="ghost" icon={<FolderOpen size={14} />} onClick={() => api.post("/api/open-folder", { target: "data" })}>
            Open the app data folder
          </Button>
        </div>
      </div>
    </div>
  );
}
