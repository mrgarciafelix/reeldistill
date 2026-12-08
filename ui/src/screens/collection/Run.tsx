import {
  AlertTriangle,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  CircleSlash,
  Clock,
  FlaskConical,
  Hourglass,
  Loader2,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Square,
  Wrench,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, type CollectionSummary, type Job, type LogLine, type Problem } from "../../api";
import { Badge, Button, Callout, Drawer, Progress, Spinner } from "../../components/ui";
import { desktop } from "../../desktop";
import InstagramModal, { connectInstagram } from "../../modals/Instagram";
import { isActive, loadJobLog, refreshSetup, toast, useLatestJob, useStore } from "../../store";
import { ago, classes, go, plural, quotaResetLocal, STAGE_LABELS } from "../../util";

export interface RunRequest {
  mode: "test" | "full" | "process" | "stage" | "redo_item";
  stage?: string;
  only?: string[];
  force?: boolean;
  retaxonomy?: boolean;
}

export async function startRun(cid: string, body: RunRequest): Promise<Job | null> {
  try {
    return await api.post<Job>(`/api/collections/${cid}/run`, body);
  } catch (e: any) {
    toast(e.message, "error", 7000);
    return null;
  }
}

export async function stopRun(cid: string) {
  try {
    await api.post(`/api/collections/${cid}/stop`);
  } catch (e: any) {
    toast(e.message, "error");
  }
}

export function duration(start?: string, end?: string): string {
  if (!start) return "";
  const a = new Date(start).getTime();
  const b = end ? new Date(end).getTime() : Date.now();
  if (isNaN(a) || isNaN(b)) return "";
  const s = Math.max(0, Math.round((b - a) / 1000));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ${s % 60} s`;
  return `${Math.floor(m / 60)} h ${m % 60} min`;
}

/** The newest run of this collection: live from the event stream, or the last one saved on disk. */
export function useCollectionRun(c: CollectionSummary) {
  const live = useLatestJob((j) => j.collection_id === c.id && j.kind === "run");
  const job: Partial<Job> | undefined = live || (c.last_run?.status ? c.last_run : undefined);
  return { job, live, active: isActive(live) };
}

export default function RunTab({ c, onChanged }: { c: CollectionSummary; onChanged: () => void }) {
  const { job, live, active } = useCollectionRun(c);
  const setup = useStore((s) => s.setup)!;

  return (
    <div className="col gap-lg">
      {!job ? (
        <StartCard c={c} />
      ) : (
        <RunCard c={c} job={job} live={live} active={active} onChanged={onChanged} />
      )}
      {job && !active && setup.ai.ready && <NextSteps c={c} job={job} />}
      <MoreRuns c={c} disabled={active} />
      <History c={c} />
    </div>
  );
}

// ---------------------------------------------------------------------------
// first run
// ---------------------------------------------------------------------------

function Prerequisites({ c }: { c: CollectionSummary }) {
  const setup = useStore((s) => s.setup)!;
  const [igModal, setIgModal] = useState(false);
  const needsInstagram = c.source?.kind === "instagram" || c.source?.kind === "export";
  const ig = setup.instagram;
  const igOk = ig.connected && !ig.expired;
  return (
    <>
      {!setup.ai.ready && (
        <Callout
          tone="warn"
          title="Connect an AI first"
          actions={
            <Button size="sm" kind="primary" onClick={() => go("settings/ai")}>
              Connect an AI
            </Button>
          }
        >
          Google Gemini is free and takes a minute.
        </Callout>
      )}
      {needsInstagram && !igOk && (
        <Callout
          tone="warn"
          title={ig.expired ? "Your Instagram login expired" : "Log in to Instagram first"}
          actions={
            <Button
              size="sm"
              kind="primary"
              onClick={async () => {
                if (desktop) await connectInstagram();
                else setIgModal(true);
              }}
            >
              Log in to Instagram
            </Button>
          }
        >
          The app downloads the reels with your own login. Use the account that owns the collection.
        </Callout>
      )}
      {!setup.speech.downloaded && (
        <Callout tone="info" title="Speech recognition isn't ready" actions={<Button size="sm" onClick={() => go("settings/speech")}>Set it up</Button>}>
          You can still run: frames, on-screen text and captions are read, but not what's said out loud.
        </Callout>
      )}
      {igModal && <InstagramModal onClose={() => setIgModal(false)} />}
    </>
  );
}

function StartCard({ c }: { c: CollectionSummary }) {
  const setup = useStore((s) => s.setup)!;
  const [busy, setBusy] = useState("");
  const samples = c.source?.kind === "samples";
  const noSource = !c.source || c.source.kind === "none";
  const run = async (mode: RunRequest["mode"]) => {
    setBusy(mode);
    await startRun(c.id, { mode });
    setBusy("");
  };
  return (
    <div className="card">
      <h2>Ready when you are</h2>
      <p className="muted mt">
        ReelDistill downloads the reels, reads each one on this computer (what's said, what's shown, the caption), asks
        the AI what it teaches, then merges everything into one handbook and fact-checks every point.
      </p>
      <div className="col mt">
        <Prerequisites c={c} />
      </div>
      {samples || noSource ? (
        <div className="row mt-lg">
          <Button kind="primary" size="lg" icon={<Play size={18} />} busy={busy !== ""} disabled={!setup.ai.ready} onClick={() => run(noSource ? "process" : "full")}>
            {noSource ? "Process the reels in this folder" : "Run the sample reels"}
          </Button>
        </div>
      ) : (
        <div className="grid grid-2 mt-lg">
          <button className="choice" disabled={!setup.ai.ready || busy !== ""} onClick={() => run("test")}>
            <span className="choice-title">
              {busy === "test" ? <Loader2 className="spin" size={18} /> : <FlaskConical size={18} />} Try 5 reels first{" "}
              <Badge tone="accent">Recommended</Badge>
            </span>
            <span className="choice-text">
              Takes a few minutes. Check that the handbook looks right before using your daily AI quota on the whole
              collection.
            </span>
          </button>
          <button className="choice" disabled={!setup.ai.ready || busy !== ""} onClick={() => run("full")}>
            <span className="choice-title">
              {busy === "full" ? <Loader2 className="spin" size={18} /> : <Play size={18} />} Run everything
            </span>
            <span className="choice-text">
              Every reel in the collection. Large collections can take hours; you can stop any time and continue later
              without losing anything.
            </span>
          </button>
        </div>
      )}
      {c.source?.kind === "instagram" && (
        <p className="small muted mt">
          Downloads from Instagram go slowly on purpose (a pause between posts) so your account isn't flagged.
        </p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// the current or last run
// ---------------------------------------------------------------------------

export function Stepper({ job, active }: { job: Partial<Job>; active: boolean }) {
  const stages = job.progress?.stages || [];
  const states = job.progress?.stage_states || {};
  if (!stages.length) return null;
  return (
    <div className="stepper">
      {stages.map((s, i) => {
        let st = states[s] || "pending";
        if (!active && st === "running") st = job.status === "failed" ? "failed" : "paused";
        return (
          <div key={s} className={classes("stepper-item", st)}>
            <div className="stepper-dot">
              {st === "done" || st === "skipped" ? (
                <Check size={15} />
              ) : st === "failed" ? (
                <X size={15} />
              ) : st === "running" ? (
                <Loader2 className="spin" size={15} />
              ) : st === "paused" ? (
                <Pause size={13} />
              ) : (
                i + 1
              )}
            </div>
            <span>{STAGE_LABELS[s] || s}</span>
          </div>
        );
      })}
    </div>
  );
}

function Waiting({ w }: { w: { seconds: number; since: number; reason: string } }) {
  const [now, setNow] = useState(Date.now() / 1000);
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => window.clearInterval(t);
  }, []);
  const left = Math.max(0, Math.round(w.seconds - (now - w.since)));
  return (
    <div className="row small muted" title={w.reason}>
      <Hourglass size={14} /> {waitingReason(w.reason)} Trying again {left > 0 ? `in ${left} s` : "now"}… nothing to do on your
      side.
    </div>
  );
}

/** Why the app is waiting, from the retry's technical reason: a rate limit, a slow answer, or anything else. */
export function waitingReason(reason: string): string {
  if (/HTTP 429|quota|rate.?limit|resource.?exhausted/i.test(reason || "")) return "The AI asked us to slow down.";
  if (/timeout|timed out|sent nothing/i.test(reason || "")) return "The AI took too long to answer.";
  return "The AI had a hiccup.";
}

function counterLine(job: Partial<Job>): string {
  const c = job.counters || {};
  const parts: string[] = [];
  if (c.downloaded) parts.push(`${plural(c.downloaded, "new file")} downloaded`);
  if (c.skipped) parts.push(`${plural(c.skipped, "file")} already here`);
  if (c.items) parts.push(plural(c.items, "reel"));
  const calls = (c.understand_calls || 0) + (c.synthesize_calls || 0);
  if (calls) parts.push(plural(calls, "AI call"));
  if (c.points) parts.push(`${plural(c.points, "point")} in the handbook`);
  return parts.join(" · ");
}

function statusBadge(job: Partial<Job>, active: boolean) {
  if (active) return job.progress?.stopping ? <Badge tone="warn">Stopping…</Badge> : <Badge tone="accent">Running</Badge>;
  if (job.status === "done") return <Badge tone="good">Finished</Badge>;
  if (job.status === "stopped") return <Badge tone="warn">Stopped</Badge>;
  if (job.status === "failed") return <Badge tone="bad">Didn't finish</Badge>;
  return <Badge>{job.status}</Badge>;
}

function RunCard({
  c,
  job,
  live,
  active,
  onChanged,
}: {
  c: CollectionSummary;
  job: Partial<Job>;
  live?: Job;
  active: boolean;
  onChanged: () => void;
}) {
  const [stopping, setStopping] = useState(false);
  const [busy, setBusy] = useState("");
  const p = job.progress || {};
  const mode = job.meta?.mode;
  const failedItems = job.failed_items || [];

  useEffect(() => {
    if (!active) setStopping(false);
  }, [active]);

  const again = async (body: RunRequest) => {
    setBusy(body.mode);
    await startRun(c.id, body);
    setBusy("");
    onChanged();
  };

  return (
    <div className="card">
      <div className="row between wrap">
        <div className="row">
          <h2>{job.title || "Run"}</h2>
          {statusBadge(job, active)}
        </div>
        <span className="small muted row">
          <Clock size={14} />
          {active ? `Started ${ago(job.started_at)} · ${duration(job.started_at)}` : `${ago(job.ended_at)} · took ${duration(job.started_at, job.ended_at)}`}
        </span>
      </div>

      <Stepper job={job} active={active} />

      {active && (
        <div className="col mt">
          <div className="row between">
            <span className="truncate" style={{ fontWeight: 550 }}>
              {p.stopping ? "Stopping after the current reel…" : p.label || "Starting…"}
            </span>
            <span className="small muted nowrap">{p.percent != null ? `${Math.round(p.percent)}%` : ""}</span>
          </div>
          <Progress value={p.percent} />
          {p.waiting && <Waiting w={p.waiting} />}
        </div>
      )}

      {counterLine(job) && <div className="small muted mt">{counterLine(job)}</div>}

      {!active && job.message && (
        <p className="mt" style={{ fontWeight: 500 }}>
          {job.message}
        </p>
      )}

      {(job.problems || []).length > 0 && (
        <div className="col mt">
          {job.problems!.map((pr, i) => (
            <ProblemCallout key={i} problem={pr} c={c} />
          ))}
        </div>
      )}

      {failedItems.length > 0 && <FailedItems c={c} items={failedItems} disabled={active} />}

      <div className="run-actions mt-lg">
        {active ? (
          <Button
            kind="danger"
            icon={<Square size={15} />}
            busy={stopping || !!p.stopping}
            onClick={async () => {
              setStopping(true);
              await stopRun(c.id);
            }}
          >
            Stop
          </Button>
        ) : job.status === "done" ? (
          <>
            {c.handbook && (
              <Button kind="primary" icon={<BookOpen size={16} />} onClick={() => go(`c/${c.id}/handbook`)}>
                Open the handbook
              </Button>
            )}
            {mode === "test" ? (
              <Button icon={<Play size={16} />} busy={busy === "full"} onClick={() => again({ mode: "full" })}>
                Run the whole collection
              </Button>
            ) : (
              <Button icon={<RefreshCw size={16} />} busy={busy === "full"} onClick={() => again({ mode: c.source?.kind && c.source.kind !== "none" ? "full" : "process" })}>
                Run again
              </Button>
            )}
          </>
        ) : (
          <>
            <Button
              kind="primary"
              icon={<RotateCcw size={16} />}
              busy={busy !== ""}
              onClick={() => again({ mode: mode === "test" ? "test" : c.source?.kind && c.source.kind !== "none" ? "full" : "process" })}
            >
              {job.status === "stopped" ? "Continue" : "Try again"}
            </Button>
            {c.handbook && (
              <Button icon={<BookOpen size={16} />} onClick={() => go(`c/${c.id}/handbook`)}>
                Open the handbook
              </Button>
            )}
          </>
        )}
        <span className="small muted">
          {active
            ? "You can leave this screen: the run keeps going. Stopping (or quitting the app) keeps everything finished so far."
            : job.status !== "done"
              ? "Finished reels are kept: continuing picks up where it stopped."
              : ""}
        </span>
      </div>

      <RunLog jobId={live?.id} active={active} />
    </div>
  );
}

const ACTION_LABEL: Record<string, string> = {
  connect_instagram: "Log in to Instagram",
  setup_ai: "Enter the key again",
  choose_model: "Choose a model",
  setup_speech: "Speech settings",
  start_ollama: "Start Ollama",
  edit_source: "Change the link",
  retry_item: "See the reel",
};

export function ProblemCallout({ problem, c }: { problem: Problem; c: CollectionSummary }) {
  const [busy, setBusy] = useState(false);
  const [igModal, setIgModal] = useState(false);
  const tone = problem.level === "error" ? "bad" : problem.level === "warning" ? "warn" : "info";

  const act = async () => {
    setBusy(true);
    try {
      switch (problem.action) {
        case "connect_instagram":
          if (desktop) await connectInstagram();
          else setIgModal(true);
          break;
        case "setup_ai":
        case "choose_model":
          go("settings/ai");
          break;
        case "setup_speech":
          go("settings/speech");
          break;
        case "start_ollama":
          await api.post("/api/ollama/start");
          await refreshSetup();
          toast("Ollama is running.", "success");
          break;
        case "edit_source":
          go(`c/${c.id}/settings`);
          break;
        case "retry_item":
          go(`c/${c.id}/reels?filter=failed`);
          break;
      }
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
    }
  };

  const label = ACTION_LABEL[problem.action];
  return (
    <>
      <Callout
        tone={tone}
        title={problem.title}
        actions={
          label ? (
            <Button size="sm" kind={tone === "bad" ? "primary" : "secondary"} busy={busy} onClick={act}>
              {label}
            </Button>
          ) : undefined
        }
      >
        {problem.message}
        {problem.action === "resume_later" && <> The limit resets at {quotaResetLocal()} your time.</>}
        {problem.text && (
          <details className="mt">
            <summary className="small muted" style={{ cursor: "pointer" }}>
              Technical details
            </summary>
            <code className="small" style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
              {problem.text}
            </code>
          </details>
        )}
      </Callout>
      {igModal && <InstagramModal onClose={() => setIgModal(false)} />}
    </>
  );
}

function FailedItems({ c, items, disabled }: { c: CollectionSummary; items: { stage: string; item: string; detail: string }[]; disabled: boolean }) {
  const [busy, setBusy] = useState("");
  const [all, setAll] = useState(false);
  const shown = all ? items : items.slice(0, 5);
  return (
    <div className="mt">
      <div className="section-title">
        <AlertTriangle size={13} /> {plural(items.length, "reel")} had a problem
      </div>
      <div className="col" style={{ gap: 0 }}>
        {shown.map((f, i) => (
          <div key={`${f.item}-${i}`} className="history-row">
            <span className="badge">{STAGE_LABELS[f.stage] || f.stage}</span>
            <button className="link-btn truncate" onClick={() => go(`c/${c.id}/reels?item=${encodeURIComponent(f.item)}`)}>
              {f.item}
            </button>
            <span className="grow small muted truncate" title={f.detail}>
              {f.detail}
            </span>
            <Button
              size="sm"
              kind="ghost"
              icon={<RotateCcw size={14} />}
              disabled={disabled}
              busy={busy === f.item}
              onClick={async () => {
                setBusy(f.item);
                await startRun(c.id, { mode: "redo_item", only: [f.item] });
                setBusy("");
              }}
            >
              Redo
            </Button>
          </div>
        ))}
      </div>
      {items.length > 5 && (
        <button className="link-btn small" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${items.length}`}
        </button>
      )}
    </div>
  );
}

export function LogView({ lines }: { lines: LogLine[] }) {
  const ref = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  useEffect(() => {
    const el = ref.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [lines.length]);
  return (
    <div
      className="log"
      ref={ref}
      onScroll={(e) => {
        const el = e.currentTarget;
        stick.current = el.scrollTop + el.clientHeight >= el.scrollHeight - 30;
      }}
    >
      {lines.length === 0 ? (
        <span className="l-info">Nothing yet.</span>
      ) : (
        lines.map((l, i) => (
          <div key={i} className={`l-${l.level}`}>
            {l.text}
          </div>
        ))
      )}
    </div>
  );
}

function RunLog({ jobId, active }: { jobId?: string; active: boolean }) {
  const [open, setOpen] = useState(false);
  const lines = useStore((s) => (jobId ? s.logs[jobId] : undefined));
  useEffect(() => {
    if (open && jobId) loadJobLog(jobId);
  }, [open, jobId]);
  if (!jobId) return null;
  return (
    <div className="mt">
      <button className="link-btn small row" onClick={() => setOpen(!open)} style={{ gap: 4 }}>
        {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        {active ? "Show what's happening" : "Show the details"}
      </button>
      {open && (
        <div className="mt">
          <LogView lines={lines || []} />
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// after a run
// ---------------------------------------------------------------------------

function NextSteps({ c, job }: { c: CollectionSummary; job: Partial<Job> }) {
  const [busy, setBusy] = useState(false);
  if (job.status !== "done" || job.meta?.mode !== "test" || !c.handbook) return null;
  return (
    <Callout
      tone="good"
      title="The test run worked"
      actions={
        <>
          <Button size="sm" kind="primary" icon={<BookOpen size={15} />} onClick={() => go(`c/${c.id}/handbook`)}>
            Look at the handbook
          </Button>
          <Button
            size="sm"
            icon={<Play size={15} />}
            busy={busy}
            onClick={async () => {
              setBusy(true);
              await startRun(c.id, { mode: "full" });
              setBusy(false);
            }}
          >
            Run the whole collection
          </Button>
        </>
      }
    >
      The handbook below was made from the first 5 reels. If it looks right, run the whole collection: these 5 aren't
      downloaded or analysed again.
    </Callout>
  );
}

const MORE: { id: string; label: string; help: string; body: RunRequest; needsSource?: boolean; ai?: boolean }[] = [
  { id: "fetch", label: "Download new reels only", help: "Gets reels saved since the last run, without analysing them yet.", body: { mode: "stage", stage: "fetch" }, needsSource: true },
  { id: "process", label: "Analyse what's downloaded", help: "Everything except downloading. Reels already done are skipped.", body: { mode: "process" }, ai: true },
  { id: "synthesize", label: "Rebuild the handbook", help: "Merges and fact-checks again from the reels already analysed. Earlier fact-checks are reused.", body: { mode: "stage", stage: "synthesize" }, ai: true },
  { id: "retaxonomy", label: "Rebuild the table of contents", help: "Picks the chapters again from scratch, then rebuilds the handbook.", body: { mode: "stage", stage: "synthesize", retaxonomy: true }, ai: true },
  { id: "extract", label: "Read every reel again", help: "Speech, frames and on-screen text, on this computer. Slow, but uses no AI.", body: { mode: "stage", stage: "extract", force: true } },
  { id: "understand", label: "Ask the AI about every reel again", help: "One AI call per reel. Useful after switching to a better model.", body: { mode: "stage", stage: "understand", force: true }, ai: true },
  { id: "render", label: "Rewrite the handbook files", help: "Writes the Markdown and JSON files again. Instant, no AI.", body: { mode: "stage", stage: "render" } },
];

function MoreRuns({ c, disabled }: { c: CollectionSummary; disabled: boolean }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState("");
  const fetchable = !!c.source && c.source.kind !== "none";
  return (
    <div className="card">
      <button className="link-btn row" style={{ gap: 6, fontWeight: 600 }} onClick={() => setOpen(!open)}>
        {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
        <Wrench size={16} /> More ways to run
      </button>
      {open && (
        <div className="mt">
          {MORE.filter((m) => fetchable || !m.needsSource).map((m) => (
            <div key={m.id} className="history-row">
              <div className="grow">
                <div style={{ fontWeight: 550 }}>
                  {m.label} {m.ai && <Badge>uses AI</Badge>}
                </div>
                <div className="small muted">{m.help}</div>
              </div>
              <Button
                size="sm"
                disabled={disabled}
                busy={busy === m.id}
                onClick={async () => {
                  setBusy(m.id);
                  await startRun(c.id, m.body);
                  setBusy("");
                }}
              >
                Run
              </Button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// history
// ---------------------------------------------------------------------------

interface RunRecord extends Partial<Job> {
  file: string;
}

function History({ c }: { c: CollectionSummary }) {
  const version = useStore((s) => s.version);
  const [rows, setRows] = useState<RunRecord[] | null>(null);
  const [open, setOpen] = useState<RunRecord | null>(null);

  useEffect(() => {
    api
      .get<RunRecord[]>(`/api/collections/${c.id}/runs`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [c.id, version]);

  if (!rows || rows.length === 0) return null;
  return (
    <div className="card">
      <h3>Earlier runs</h3>
      <div className="mt">
        {rows.slice(0, 12).map((r) => (
          <div key={r.file} className="history-row clickable-row" onClick={() => setOpen(r)} style={{ cursor: "pointer" }}>
            {r.status === "done" ? (
              <Check size={16} className="icon-good" />
            ) : r.status === "stopped" ? (
              <CircleSlash size={16} className="icon-muted" />
            ) : (
              <X size={16} className="icon-bad" />
            )}
            <span style={{ fontWeight: 550 }}>{r.title}</span>
            <span className="grow small muted truncate">{r.message}</span>
            <span className="small muted nowrap">
              {ago(r.started_at)} · {duration(r.started_at, r.ended_at)}
            </span>
          </div>
        ))}
      </div>
      {open && <RunDrawer c={c} record={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

function RunDrawer({ c, record, onClose }: { c: CollectionSummary; record: RunRecord; onClose: () => void }) {
  const [full, setFull] = useState<Job | null>(null);
  useEffect(() => {
    api
      .get<Job>(`/api/collections/${c.id}/runs/${encodeURIComponent(record.file)}`)
      .then(setFull)
      .catch((e) => toast(e.message, "error"));
  }, [c.id, record.file]);
  const job = full || record;
  return (
    <Drawer onClose={onClose} width={720}>
      <div className="row">
        <h2>{job.title}</h2>
        {statusBadge(job, false)}
      </div>
      <p className="small muted mt">
        {job.started_at && new Date(job.started_at).toLocaleString()} · took {duration(job.started_at, job.ended_at)}
      </p>
      <Stepper job={job} active={false} />
      {job.message && <p className="mt">{job.message}</p>}
      {counterLine(job) && <p className="small muted mt">{counterLine(job)}</p>}
      {(job.problems || []).map((pr, i) => (
        <div className="mt" key={i}>
          <ProblemCallout problem={pr} c={c} />
        </div>
      ))}
      <div className="section-title">Details</div>
      {full ? <LogView lines={full.log || []} /> : <Spinner />}
    </Drawer>
  );
}
