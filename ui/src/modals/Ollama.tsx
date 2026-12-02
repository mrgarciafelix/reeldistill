import { Download, ExternalLink, Play, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { Badge, Button, Callout, Modal, Progress, Spinner } from "../components/ui";
import { openExternal } from "../desktop";
import { isActive, refreshSetup, toast, useJob, useLatestJob } from "../store";
import { fmtBytes } from "../util";

interface OllamaStatus {
  installed: boolean;
  running: boolean;
  models: { name: string; size: number }[];
  can_install: boolean;
  download_page: string;
  recommended: { id: string; label: string; size_gb: number; note: string }[];
}

const VISION = ["vl", "vision", "llava", "gemma3", "minicpm-v", "moondream"];

export default function OllamaModal({ onClose }: { onClose: () => void }) {
  const [st, setSt] = useState<OllamaStatus | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const installJob = useLatestJob((j) => j.kind === "ollama_install");
  const pullJob = useLatestJob((j) => j.kind === "ollama_pull");
  const liveInstall = useJob(installJob?.id);
  const livePull = useJob(pullJob?.id);

  const load = useCallback(async () => {
    try {
      setSt(await api.get<OllamaStatus>("/api/ollama"));
    } catch (e: any) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    if (liveInstall && !isActive(liveInstall)) load();
  }, [liveInstall?.status, load]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (livePull && !isActive(livePull)) load();
  }, [livePull?.status, load]); // eslint-disable-line react-hooks/exhaustive-deps

  const act = async (name: string, fn: () => Promise<unknown>) => {
    setBusy(name);
    setError("");
    try {
      await fn();
      await load();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };

  const use = (model: string) =>
    act("use:" + model, async () => {
      await api.put("/api/ai", { provider: "ollama", model });
      await refreshSetup();
      toast(`Using ${model} on this computer.`, "success");
      onClose();
    });

  const installed = new Set(st?.models.map((m) => m.name));

  return (
    <Modal title="Run the AI on this computer (Ollama)" onClose={onClose} width={620}>
      {!st ? (
        <div className="row muted">
          <Spinner /> Checking for Ollama…
        </div>
      ) : (
        <div className="col gap-lg">
          <p className="muted" style={{ margin: 0 }}>
            Ollama runs AI models privately on your computer. It's free, but it needs a graphics card with 8 GB or
            more and a 3–6 GB download. Without one, Gemini is much faster.
          </p>
          {error && <Callout tone="bad">{error}</Callout>}
          {[liveInstall, livePull].map(
            (j) =>
              j &&
              j.status === "failed" && (
                <Callout key={j.id} tone="bad" title={`${j.title}: didn't finish`}>
                  {j.message || "See the logs folder for details."}
                </Callout>
              ),
          )}

          {liveInstall && isActive(liveInstall) ? (
            <div className="card">
              <b>{liveInstall.progress.label || "Installing Ollama"}</b>
              <div className="mt">
                <Progress value={liveInstall.progress.percent} />
              </div>
            </div>
          ) : !st.installed ? (
            <Callout
              tone="info"
              title="Ollama isn't installed yet"
              actions={
                st.can_install ? (
                  <Button
                    kind="primary"
                    icon={<Download size={16} />}
                    busy={busy === "install"}
                    onClick={() => act("install", () => api.post("/api/ollama/install"))}
                  >
                    Install Ollama for me
                  </Button>
                ) : (
                  <>
                    <Button icon={<ExternalLink size={16} />} onClick={() => openExternal(st.download_page)}>
                      Download Ollama
                    </Button>
                    <Button icon={<RefreshCw size={16} />} onClick={load}>
                      I've installed it
                    </Button>
                  </>
                )
              }
            >
              {st.can_install
                ? "The app downloads the official installer (about 1 GB) and installs it for your user. No admin rights needed."
                : "Install it from ollama.com, then come back."}
            </Callout>
          ) : !st.running ? (
            <Callout
              tone="warn"
              title="Ollama is installed but not running"
              actions={
                <Button
                  kind="primary"
                  icon={<Play size={16} />}
                  busy={busy === "start"}
                  onClick={() => act("start", () => api.post("/api/ollama/start"))}
                >
                  Start Ollama
                </Button>
              }
            />
          ) : (
            <Callout tone="good" title="Ollama is running" />
          )}

          {st.running && (
            <div>
              <div className="section-title" style={{ marginTop: 0 }}>
                Models
              </div>
              {livePull && isActive(livePull) && (
                <div className="card mb">
                  <b>{livePull.title}</b>
                  <div className="muted small">
                    {livePull.progress.label}
                    {livePull.progress.total ? ` · ${fmtBytes(livePull.progress.done || 0)} of ${fmtBytes(livePull.progress.total)}` : ""}
                  </div>
                  <div className="mt">
                    <Progress value={livePull.progress.percent} />
                  </div>
                </div>
              )}
              <div className="col">
                {st.recommended.map((r) => (
                  <div key={r.id} className="card row between" style={{ marginTop: 0 }}>
                    <div>
                      <b>{r.label}</b> <Badge>{r.size_gb} GB</Badge>
                      <div className="muted small">{r.note}</div>
                    </div>
                    {installed.has(r.id) ? (
                      <Button kind="primary" busy={busy === "use:" + r.id} onClick={() => use(r.id)}>
                        Use this
                      </Button>
                    ) : (
                      <Button
                        icon={<Download size={16} />}
                        disabled={!!(livePull && isActive(livePull))}
                        onClick={() => act("pull", () => api.post("/api/ollama/pull", { model: r.id }))}
                      >
                        Download
                      </Button>
                    )}
                  </div>
                ))}
                {st.models
                  .filter((m) => !st.recommended.some((r) => r.id === m.name))
                  .map((m) => {
                    const vision = VISION.some((v) => m.name.toLowerCase().includes(v));
                    return (
                      <div key={m.name} className="row between" style={{ padding: "6px 4px" }}>
                        <span>
                          {m.name} <span className="muted small">{fmtBytes(m.size)}</span>{" "}
                          {!vision && <Badge tone="warn">can't see images</Badge>}
                        </span>
                        <Button size="sm" busy={busy === "use:" + m.name} onClick={() => use(m.name)}>
                          Use
                        </Button>
                      </div>
                    );
                  })}
              </div>
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}
