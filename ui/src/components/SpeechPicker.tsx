import { CheckCircle2, Download } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type SpeechStatus } from "../api";
import { refreshSetup, toast, useLatestJob, isActive } from "../store";
import { classes, fmtBytes } from "../util";
import { Badge, Button, Callout, Progress } from "./ui";

/** Choose and download the speech recognition model. */
export default function SpeechPicker({ speech, autoStart = false }: { speech: SpeechStatus; autoStart?: boolean }) {
  const job = useLatestJob((j) => j.kind === "speech_download");
  const [error, setError] = useState("");
  const [started, setStarted] = useState(false);
  const downloading = isActive(job);

  const download = async (model: string) => {
    setError("");
    try {
      await api.post("/api/speech/download", { model });
    } catch (e: any) {
      setError(e.message);
    }
  };

  const choose = async (model: string) => {
    const entry = speech.catalog.find((m) => m.id === model);
    if (entry?.downloaded) {
      await api.put("/api/speech", { model });
      await refreshSetup();
      toast(`Speech recognition: ${entry.label}.`);
    } else {
      await download(model);
    }
  };

  useEffect(() => {
    if (autoStart && !started && !speech.downloaded && !downloading && !job) {
      setStarted(true);
      download(speech.model);
    }
  }, [autoStart, started, speech.downloaded, downloading, job]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="col">
      {speech.catalog.map((m) => {
        const current = m.id === speech.model;
        const thisJob = downloading && job?.meta?.model === m.id ? job : undefined;
        return (
          <div key={m.id} className={classes("choice", current && m.downloaded && "selected")} style={{ cursor: "default" }}>
            <div className="row between">
              <div className="choice-title">
                {m.label}
                {m.recommended && <Badge tone="accent">Recommended</Badge>}
                {current && m.downloaded && (
                  <span className="row small" style={{ color: "var(--good)", fontWeight: 550 }}>
                    <CheckCircle2 size={15} /> In use
                  </span>
                )}
              </div>
              {!thisJob &&
                (m.downloaded ? (
                  !current && (
                    <Button size="sm" onClick={() => choose(m.id)}>
                      Use this
                    </Button>
                  )
                ) : (
                  <Button size="sm" icon={<Download size={15} />} disabled={downloading} onClick={() => choose(m.id)}>
                    Download · {m.size_mb >= 1000 ? `${(m.size_mb / 1000).toFixed(1)} GB` : `${m.size_mb} MB`}
                  </Button>
                ))}
            </div>
            <div className="choice-text">{m.note}</div>
            {thisJob && (
              <div className="mt" style={{ marginTop: 6 }}>
                <Progress value={thisJob.progress.percent} />
                <div className="muted small" style={{ marginTop: 4 }}>
                  Downloading… {fmtBytes(thisJob.progress.done || 0)}
                  {thisJob.progress.total ? ` of ${fmtBytes(thisJob.progress.total)}` : ""}
                </div>
              </div>
            )}
          </div>
        );
      })}
      {job && job.status === "failed" && (
        <Callout tone="bad" title="The download didn't finish" actions={<Button size="sm" onClick={() => download(job.meta.model)}>Try again</Button>}>
          {job.message}
        </Callout>
      )}
      {error && <Callout tone="bad">{error}</Callout>}
    </div>
  );
}
