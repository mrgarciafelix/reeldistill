import { AlertTriangle, CheckCircle2, CircleDashed, Info, ListChecks, Loader2, MinusCircle, RefreshCw, XCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, type CollectionSummary, type Job } from "../../api";
import FixButton from "../../components/FixButton";
import { Button, Callout, Modal, Progress } from "../../components/ui";
import { isActive, useLatestJob, useStore } from "../../store";

/** One line of the "Check everything" results (engine: reeldistill/preflight.py). */
export interface Check {
  id: string;
  label: string;
  status: "pending" | "running" | "ok" | "warning" | "error" | "info" | "skipped";
  detail: string;
  fix: string;
  action: string;
  seconds?: number;
  text?: string;
}

function Glyph({ status }: { status: Check["status"] }) {
  switch (status) {
    case "running":
      return <Loader2 className="spin icon-muted" size={20} />;
    case "ok":
      return <CheckCircle2 className="icon-good" size={20} />;
    case "warning":
      return <AlertTriangle className="icon-warn" size={20} />;
    case "error":
      return <XCircle className="icon-bad" size={20} />;
    case "info":
      return <Info className="icon-muted" size={20} />;
    case "skipped":
      return <MinusCircle className="icon-muted" size={20} />;
    default:
      return <CircleDashed className="icon-muted" size={20} />;
  }
}

export async function startPreflight(cid: string): Promise<Job> {
  return api.post<Job>(`/api/collections/${cid}/preflight`);
}

/** Runs every check a run needs (Instagram, speech, the AI, the graphics card…) and shows each result with its fix. */
export default function PreflightModal({ c, onClose }: { c: CollectionSummary; onClose: () => void }) {
  const latest = useLatestJob((j) => j.kind === "preflight" && j.collection_id === c.id);
  const [jobId, setJobId] = useState("");
  const [first, setFirst] = useState<Job | undefined>();
  const [error, setError] = useState("");
  const [starting, setStarting] = useState(false);
  const live = useStore((s) => (jobId ? s.jobs[jobId] : undefined));
  const job = live || first;
  const opened = useRef(false);

  const start = async () => {
    setError("");
    setStarting(true);
    try {
      const j = await startPreflight(c.id);
      setFirst(j);
      setJobId(j.id);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setStarting(false);
    }
  };

  useEffect(() => {
    if (opened.current) return;
    opened.current = true;
    if (latest && isActive(latest)) {
      setJobId(latest.id); // already checking: follow it
    } else {
      start();
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const active = isActive(job);
  const checks: Check[] = (job?.result?.checks as Check[]) || [];
  const finished = checks.filter((x) => x.status !== "pending" && x.status !== "running").length;
  const errors = checks.filter((x) => x.status === "error").length;
  const warnings = checks.filter((x) => x.status === "warning").length;
  const p = job?.progress || {};

  return (
    <Modal
      title={
        <span className="row" style={{ gap: 8 }}>
          <ListChecks size={20} /> Check everything
        </span>
      }
      onClose={onClose}
      width={680}
      footer={
        <>
          {active ? (
            <Button kind="ghost" onClick={() => job && api.post(`/api/jobs/${job.id}/stop`).catch(() => undefined)}>
              Stop checking
            </Button>
          ) : (
            <Button icon={<RefreshCw size={15} />} busy={starting} onClick={start}>
              Check again
            </Button>
          )}
          <Button kind={active ? "secondary" : "primary"} onClick={onClose}>
            {active ? "Hide" : "Done"}
          </Button>
        </>
      }
    >
      <p className="muted small" style={{ marginTop: 0 }}>
        A real test of everything a run uses: Instagram, speech recognition, the AI and the graphics card. Nothing is
        downloaded or analysed, and the run doesn't start.
      </p>

      {error && <Callout tone="bad">{error}</Callout>}

      {active && (
        <div className="col" style={{ gap: 4, margin: "10px 0" }}>
          <div className="small" style={{ fontWeight: 550 }}>
            {p.label || "Starting the checks…"}
          </div>
          <Progress value={checks.length ? (100 * finished) / checks.length : null} />
        </div>
      )}

      {!active && job && checks.length > 0 && (
        <Callout tone={errors ? "bad" : warnings ? "warn" : "good"} title={job.message || (errors ? "Some things need fixing" : "Ready to run")}>
          {errors
            ? "Fix the problems marked below, then check again. Everything else is fine."
            : warnings
              ? "You can run now. The suggestions below make runs faster or better."
              : "Everything a run needs works."}
        </Callout>
      )}

      <div className="preflight-list" data-preflight={active ? "running" : job ? job.status : "starting"}>
        {checks.map((chk) => (
          <div key={chk.id} className={`preflight-row status-${chk.status}`} data-check={chk.id} data-status={chk.status}>
            <Glyph status={chk.status} />
            <div className="grow" style={{ minWidth: 0 }}>
              <div className="row between">
                <span style={{ fontWeight: 600 }}>{chk.label}</span>
                {chk.seconds && chk.seconds >= 1 ? <span className="small muted nowrap">{Math.round(chk.seconds)} s</span> : null}
              </div>
              {chk.status === "running" && <div className="small muted">Checking…</div>}
              {chk.detail && <div className="small">{chk.detail}</div>}
              {chk.fix && (chk.status === "error" || chk.status === "warning") && <div className="small muted" style={{ marginTop: 2 }}>{chk.fix}</div>}
              {(chk.status === "error" || chk.status === "warning") && chk.action && chk.action !== "none" && (
                <div style={{ marginTop: 6 }}>
                  <FixButton action={chk.action} c={c} kind={chk.status === "error" ? "primary" : "secondary"} />
                </div>
              )}
              {chk.text && (
                <details style={{ marginTop: 4 }}>
                  <summary className="small muted" style={{ cursor: "pointer" }}>
                    Technical details
                  </summary>
                  <code className="small" style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
                    {chk.text}
                  </code>
                </details>
              )}
            </div>
          </div>
        ))}
        {!checks.length && (active || starting) && (
          <div className="row muted small" style={{ padding: "12px 0" }}>
            <Loader2 className="spin" size={16} /> Starting…
          </div>
        )}
      </div>
    </Modal>
  );
}
