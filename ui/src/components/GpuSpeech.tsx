import { CheckCircle2, Cpu, Download } from "lucide-react";
import { useState } from "react";
import { api, type SpeechStatus } from "../api";
import { isActive, refreshSetup, toast, useLatestJob } from "../store";
import { fmtBytes } from "../util";
import { Button, Callout, Progress } from "./ui";

/** Speech on an NVIDIA graphics card: one download of NVIDIA's cuBLAS library (engine: reeldistill/gpu.py). */
export default function GpuSpeech({ speech }: { speech: SpeechStatus }) {
  const job = useLatestJob((j) => j.kind === "gpu_download");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const gpu = speech.gpu;
  if (!gpu || !gpu.supported || !gpu.cards.length) return null;
  const card = gpu.cards[0];
  const downloading = isActive(job);

  const download = async () => {
    setError("");
    try {
      await api.post("/api/speech/gpu");
    } catch (e: any) {
      setError(e.message);
    }
  };
  const remove = async () => {
    setBusy(true);
    try {
      await api.del("/api/speech/gpu");
      await refreshSetup();
      toast("Removed. Speech runs on the processor.");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="choice mt" style={{ cursor: "default" }} data-gpu-speech={gpu.installed ? "installed" : downloading ? "downloading" : "available"}>
      <div className="row between">
        <div className="choice-title">
          <Cpu size={17} /> Use the graphics card
          {gpu.installed && (
            <span className="row small" style={{ color: "var(--good)", fontWeight: 550 }}>
              <CheckCircle2 size={15} /> Ready
            </span>
          )}
        </div>
        {!downloading &&
          (gpu.installed ? (
            <Button size="sm" kind="ghost" busy={busy} onClick={remove}>
              Remove
            </Button>
          ) : (
            <Button size="sm" kind="primary" icon={<Download size={15} />} onClick={download}>
              Download · {gpu.download_mb} MB
            </Button>
          ))}
      </div>
      <div className="choice-text">
        {gpu.installed
          ? `Speech runs on your ${card.name}, several times faster than on the processor. (NVIDIA cuBLAS ${gpu.version}, ${fmtBytes(gpu.bytes)}.)`
          : `Your ${card.name} can run speech recognition several times faster than the processor, which matters most with Most accurate. It needs one library from NVIDIA that its driver doesn't include.`}
      </div>
      {downloading && job && (
        <div style={{ marginTop: 6 }}>
          <Progress value={job.progress.percent} />
          <div className="muted small" style={{ marginTop: 4 }}>
            Downloading from NVIDIA's package… {fmtBytes(job.progress.done || 0)}
            {job.progress.total ? ` of ${fmtBytes(job.progress.total)}` : ""}
          </div>
        </div>
      )}
      {job && job.status === "failed" && (
        <Callout tone="bad" title="The download didn't finish" actions={<Button size="sm" onClick={download}>Try again</Button>}>
          {job.message}
        </Callout>
      )}
      {error && <Callout tone="bad">{error}</Callout>}
    </div>
  );
}
