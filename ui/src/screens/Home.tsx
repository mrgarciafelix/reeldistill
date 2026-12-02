import { AlertTriangle, BookOpen, FlaskConical, FolderOpen, Instagram, Plus, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, type CollectionSummary } from "../api";
import { Badge, Button, Callout, Empty, Progress, Spinner } from "../components/ui";
import NewCollection from "../modals/NewCollection";
import { isActive, toast, useStore } from "../store";
import { ago, go, plural } from "../util";

export function sourceLabel(c: CollectionSummary): JSX.Element {
  const s = c.source || { kind: "none", value: "" };
  if (s.kind === "instagram")
    return (
      <>
        <Instagram size={14} /> {s.username ? `@${s.username} · ` : ""}Instagram collection
      </>
    );
  if (s.kind === "folder")
    return (
      <>
        <FolderOpen size={14} /> {s.value}
      </>
    );
  if (s.kind === "export")
    return (
      <>
        <BookOpen size={14} /> Export · {s.collection || "all saved posts"}
      </>
    );
  if (s.kind === "samples")
    return (
      <>
        <FlaskConical size={14} /> Sample reels
      </>
    );
  return <>{c.path}</>;
}

export function RunStatusBadge({ c }: { c: CollectionSummary }) {
  const job = useStore((s) => (c.active_job ? s.jobs[c.active_job.id] : undefined)) || c.active_job;
  if (job && isActive(job)) return <Badge tone="accent">Running · {Math.round(job.progress.percent || 0)}%</Badge>;
  const lr = c.last_run;
  if (!lr?.status) return c.handbook ? <Badge tone="good">Ready</Badge> : <Badge>Not run yet</Badge>;
  if (lr.status === "done") return <Badge tone="good">Done</Badge>;
  if (lr.status === "stopped") return <Badge tone="warn">Stopped</Badge>;
  return <Badge tone="bad">Needs attention</Badge>;
}

export default function Home() {
  const setup = useStore((s) => s.setup)!;
  const version = useStore((s) => s.version);
  const jobs = useStore((s) => s.jobs);
  const [rows, setRows] = useState<CollectionSummary[] | null>(null);
  const [showNew, setShowNew] = useState(location.hash.includes("new=1"));
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setRows(await api.get<CollectionSummary[]>("/api/collections"));
    } catch (e: any) {
      toast(e.message, "error");
    }
  }, []);

  useEffect(() => {
    load();
  }, [load, version]);

  const trySamples = async () => {
    setBusy(true);
    try {
      const res = await api.post("/api/collections", { name: "Sample reels", language: setup.default_language, source: { kind: "samples" }, start: setup.ai.ready ? "full" : null });
      go(`c/${res.collection.id}/run`);
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
    }
  };

  const anyActive = Object.values(jobs).some((j) => isActive(j) && j.kind === "run");

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Your collections</h1>
          <p>Each collection becomes one handbook. Run it again any time to add newly saved reels.</p>
        </div>
        <Button kind="primary" icon={<Plus size={17} />} onClick={() => setShowNew(true)}>
          New collection
        </Button>
      </div>

      {!setup.ai.ready && (
        <Callout tone="warn" title="Connect an AI to start distilling" actions={<Button size="sm" kind="primary" onClick={() => go("settings/ai")}>Connect an AI</Button>}>
          Google Gemini is free and takes a minute to set up.
        </Callout>
      )}
      {setup.instagram.mode === "app" && setup.instagram.expired && (
        <Callout tone="warn" title="Your Instagram login expired" actions={<Button size="sm" onClick={() => go("settings/instagram")}>Log in again</Button>}>
          Downloads from Instagram need a fresh login. Reels already downloaded still work.
        </Callout>
      )}
      {!setup.speech.downloaded && (
        <Callout tone="info" title="Speech recognition isn't downloaded yet" actions={<Button size="sm" onClick={() => go("settings/speech")}>Download it</Button>}>
          Without it, what creators say out loud isn't read (frames and captions still are).
        </Callout>
      )}

      <div className="mt-lg">
        {rows === null ? (
          <div className="row muted">
            <Spinner /> Loading…
          </div>
        ) : rows.length === 0 ? (
          <div className="card">
            <Empty icon={<BookOpen size={30} />} title="No collections yet">
              <p className="muted" style={{ maxWidth: 440 }}>
                Pick a saved collection on Instagram, or try the app with seven sample reels first.
              </p>
              <div className="row">
                <Button kind="primary" icon={<Plus size={16} />} onClick={() => setShowNew(true)}>
                  New collection
                </Button>
                <Button icon={<FlaskConical size={16} />} onClick={trySamples} busy={busy} disabled={!setup.ai.ready}>
                  Try sample reels
                </Button>
              </div>
            </Empty>
          </div>
        ) : (
          <div className="grid grid-2">
            {rows.map((c) => (
              <CollectionCard key={c.id} c={c} />
            ))}
          </div>
        )}
      </div>
      {rows && rows.length > 0 && !anyActive && (
        <div className="row mt-lg muted small">
          <RefreshCw size={14} /> Collections update when you run them again: only new reels are downloaded and analysed.
        </div>
      )}
      {showNew && (
        <NewCollection
          onClose={() => {
            setShowNew(false);
            if (location.hash.includes("new=1")) go("");
          }}
          onCreated={(c) => {
            setShowNew(false);
            go(`c/${c.id}/run`);
          }}
        />
      )}
    </div>
  );
}

function CollectionCard({ c }: { c: CollectionSummary }) {
  const live = useStore((s) => (c.active_job ? s.jobs[c.active_job.id] : undefined));
  const job = live || c.active_job;
  const running = isActive(job);
  return (
    <div className="card clickable coll-card" onClick={() => go(`c/${c.id}/${c.handbook ? "handbook" : "run"}`)}>
      <div className="row between">
        <h3 className="truncate">{c.name}</h3>
        <RunStatusBadge c={c} />
      </div>
      <div className="coll-source truncate">{sourceLabel(c)}</div>
      {!c.exists && (
        <div className="row small" style={{ color: "var(--warn)" }}>
          <AlertTriangle size={14} /> Folder not found: {c.path}
        </div>
      )}
      <div className="stats">
        <div className="stat">
          <b>{c.counts.items}</b>
          <span>reels</span>
        </div>
        <div className="stat">
          <b>{c.handbook?.points ?? "–"}</b>
          <span>unique points</span>
        </div>
        <div className="stat">
          <b>{c.handbook?.sections ?? "–"}</b>
          <span>chapters</span>
        </div>
      </div>
      {running && job && (
        <div>
          <div className="small muted truncate">{job.progress.label || job.title}</div>
          <Progress value={job.progress.percent} />
        </div>
      )}
      <div className="coll-foot">
        <span>
          {c.last_run?.ended_at ? `Last run ${ago(c.last_run.ended_at)}` : `Created ${ago(c.created_at)}`}
          {c.counts.items > 0 && c.counts.understood < c.counts.items && !running
            ? ` · ${plural(c.counts.items - c.counts.understood, "reel")} to analyse`
            : ""}
        </span>
        <span>{c.language}</span>
      </div>
    </div>
  );
}
