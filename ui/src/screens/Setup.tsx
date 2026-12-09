import { ArrowLeft, ArrowRight, Bot, Cpu, FlaskConical, Instagram, LogIn, PartyPopper, Sparkles } from "lucide-react";
import { useState } from "react";
import { api, type Provider } from "../api";
import GpuSpeech from "../components/GpuSpeech";
import SpeechPicker from "../components/SpeechPicker";
import { Badge, Button, Callout, StatusIcon } from "../components/ui";
import { desktop } from "../desktop";
import AIKeyModal from "../modals/AIConnect";
import InstagramModal, { connectInstagram, InstagramStatusLine } from "../modals/Instagram";
import OllamaModal from "../modals/Ollama";
import { refreshSetup, toast, useStore } from "../store";
import { classes, go } from "../util";

const STEPS = ["welcome", "tools", "ai", "speech", "instagram", "done"] as const;
type Step = (typeof STEPS)[number];

export const TOOL_LABELS: Record<string, string> = {
  ffmpeg: "Video tools (ffmpeg)",
  ffprobe: "Video inspector (ffprobe)",
  "gallery-dl": "Instagram downloader",
  "yt-dlp": "High-quality video downloader",
  "faster-whisper": "Speech recognition",
  ocr: "On-screen text reader",
};

export default function Setup() {
  const setup = useStore((s) => s.setup)!;
  const [step, setStep] = useState<Step>(setup.setup_done ? "ai" : "welcome");
  const index = STEPS.indexOf(step);
  const next = () => setStep(STEPS[Math.min(STEPS.length - 1, index + 1)]);
  const back = () => setStep(STEPS[Math.max(0, index - 1)]);

  const finish = async (then: "samples" | "new" | "home") => {
    try {
      await api.put("/api/settings", { setup_done: true });
    } catch (e: any) {
      toast(e.message, "error");
      return false;
    }
    await refreshSetup();
    if (then === "samples") {
      try {
        const res = await api.post("/api/collections", {
          name: "Sample reels",
          language: setup.default_language,
          source: { kind: "samples" },
          start: "full",
        });
        go(`c/${res.collection.id}/run`);
      } catch (e: any) {
        toast(e.message, "error");
        go("");
      }
    } else go(then === "new" ? "?new=1" : "");
    return true;
  };

  return (
    <div className="wizard">
      <div className="wizard-card">
        <div className="row between">
          <div className="row">
            <div className="brand-mark">
              <Sparkles size={17} />
            </div>
            <b style={{ fontSize: 16 }}>ReelDistill</b>
          </div>
          {setup.setup_done && (
            <button className="link-btn small" onClick={() => go("settings/about")}>
              Back to the app
            </button>
          )}
        </div>
        <div className="wizard-steps">
          {STEPS.map((s, i) => (
            <div key={s} className={classes("wizard-step", i < index && "done", i === index && "current")} />
          ))}
        </div>
        <div className="card" style={{ padding: "28px 30px" }}>
          {step === "welcome" && <Welcome />}
          {step === "tools" && <Tools />}
          {step === "ai" && <AIStep />}
          {step === "speech" && <SpeechStep />}
          {step === "instagram" && <InstagramStep />}
          {step === "done" && <Done finish={finish} />}
          {step !== "done" && (
            <div className="wizard-foot">
              {index > 0 ? (
                <Button kind="ghost" icon={<ArrowLeft size={16} />} onClick={back}>
                  Back
                </Button>
              ) : (
                <span />
              )}
              <NextButton step={step} next={next} />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function NextButton({ step, next }: { step: Step; next: () => void }) {
  const setup = useStore((s) => s.setup)!;
  if (step === "welcome")
    return (
      <Button kind="primary" size="lg" onClick={next} icon={<ArrowRight size={18} />}>
        Get started
      </Button>
    );
  if (step === "ai" && !setup.ai.ready)
    return (
      <Button kind="ghost" onClick={next}>
        Skip for now
      </Button>
    );
  if (step === "instagram" && !setup.instagram.connected)
    return (
      <Button kind="ghost" onClick={next}>
        Skip: I'll use sample reels or a folder
      </Button>
    );
  return (
    <Button kind="primary" onClick={next} icon={<ArrowRight size={16} />}>
      Continue
    </Button>
  );
}

function Welcome() {
  return (
    <>
      <h1>Let's get you set up</h1>
      <p className="lead">
        ReelDistill turns a saved Instagram collection into one handbook: every idea once, with its sources, a
        fact-check and the places where creators disagree. Setup takes about three minutes and you won't need a
        terminal.
      </p>
      <ol className="step-list">
        <li>
          <span className="step-num">1</span>
          <span>
            <b>Check the built-in tools.</b> They come with the app; nothing to install.
          </span>
        </li>
        <li>
          <span className="step-num">2</span>
          <span>
            <b>Connect an AI.</b> Google Gemini is free: you paste a key, we test it.
          </span>
        </li>
        <li>
          <span className="step-num">3</span>
          <span>
            <b>Download speech recognition.</b> One download, then it works offline.
          </span>
        </li>
        <li>
          <span className="step-num">4</span>
          <span>
            <b>Log in to Instagram.</b> In a window of its own, so the app can fetch your saved posts.
          </span>
        </li>
      </ol>
    </>
  );
}

function Tools() {
  const setup = useStore((s) => s.setup)!;
  return (
    <>
      <h1>Built-in tools</h1>
      <p className="lead">These come with ReelDistill. If everything is green, there's nothing to do here.</p>
      <div className="check-list mt-lg">
        {setup.tools.map((t) => (
          <div key={t.id} className="check-row">
            <StatusIcon ok={t.ok === null ? null : t.ok} />
            <div className="grow">
              <div>{TOOL_LABELS[t.id] || t.label}</div>
              <div className="detail">{t.ok === false ? t.fix : t.detail}</div>
            </div>
          </div>
        ))}
      </div>
      {!setup.tools_ok && (
        <Callout tone="bad" title="Something that should come with the app is missing">
          Reinstalling ReelDistill usually fixes this.
        </Callout>
      )}
    </>
  );
}

export function AIChooser() {
  const setup = useStore((s) => s.setup)!;
  const [modal, setModal] = useState<Provider | "ollama" | null>(null);
  const ai = setup.ai;
  const providers = ai.providers;
  const gemini = providers.find((p) => p.id === "gemini")!;
  const others = providers.filter((p) => p.id === "anthropic" || p.id === "openai");
  const current = providers.find((p) => p.id === ai.provider);

  return (
    <>
      {ai.ready && current && (
        <Callout tone="good" title={`Connected: ${current.label}`}>
          Model <b>{ai.model}</b>
          {ai.keys[ai.provider]?.source === "environment" && " · using the key already set on this computer"}
        </Callout>
      )}
      <div className="grid grid-2 mt">
        <button className={classes("choice", ai.provider === "gemini" && ai.ready && "selected")} onClick={() => setModal(gemini)}>
          <span className="choice-title">
            <Bot size={18} /> Google Gemini <Badge tone="good">Free</Badge> <Badge tone="accent">Recommended</Badge>
          </span>
          <span className="choice-text">{gemini.about}</span>
          <span className="choice-text">
            <b>{ai.keys.gemini?.configured ? "Change key" : "Connect →"}</b>
          </span>
        </button>
        <button className={classes("choice", ai.provider === "ollama" && "selected")} onClick={() => setModal("ollama")}>
          <span className="choice-title">
            <Cpu size={18} /> On this computer (Ollama) <Badge tone="good">Free</Badge>
          </span>
          <span className="choice-text">{providers.find((p) => p.id === "ollama")?.about}</span>
          <span className="choice-text">
            <b>Set up →</b>
          </span>
        </button>
      </div>
      <details className="mt">
        <summary className="muted" style={{ cursor: "pointer" }}>
          Other providers (paid)
        </summary>
        <div className="grid grid-2 mt">
          {others.map((p) => (
            <button key={p.id} className={classes("choice", ai.provider === p.id && ai.ready && "selected")} onClick={() => setModal(p)}>
              <span className="choice-title">{p.label}</span>
              <span className="choice-text">{p.about}</span>
            </button>
          ))}
        </div>
      </details>
      {modal === "ollama" && <OllamaModal onClose={() => setModal(null)} />}
      {modal && modal !== "ollama" && <AIKeyModal provider={modal} onClose={() => setModal(null)} />}
    </>
  );
}

function AIStep() {
  return (
    <>
      <h1>Connect an AI</h1>
      <p className="lead">
        The AI watches each reel's frames, reads its transcript and caption, and writes down what it teaches. Then it
        merges the collection and fact-checks every point.
      </p>
      <div className="mt-lg">
        <AIChooser />
      </div>
    </>
  );
}

function SpeechStep() {
  const setup = useStore((s) => s.setup)!;
  return (
    <>
      <h1>Speech recognition</h1>
      <p className="lead">
        Turns what creators say into text, on your computer. It's a one-time download, and you can keep going while
        it finishes.
      </p>
      <div className="mt-lg">
        <SpeechPicker speech={setup.speech} autoStart />
        <GpuSpeech speech={setup.speech} />
      </div>
    </>
  );
}

function InstagramStep() {
  const setup = useStore((s) => s.setup)!;
  const [busy, setBusy] = useState(false);
  const [modal, setModal] = useState(false);
  const st = setup.instagram;
  return (
    <>
      <h1>Log in to Instagram</h1>
      <p className="lead">
        So the app can download your saved collections. You log in on Instagram's own page, in a window of its own.
      </p>
      <div className="mt-lg col">
        {st.connected ? (
          <Callout tone="good" title={<InstagramStatusLine st={st} />}>
            Use the account that owns the collection.
          </Callout>
        ) : desktop ? (
          <Button
            kind="primary"
            size="lg"
            icon={<LogIn size={18} />}
            busy={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await connectInstagram();
              } finally {
                setBusy(false);
              }
            }}
          >
            Log in to Instagram
          </Button>
        ) : (
          <Button kind="primary" onClick={() => setModal(true)}>
            Choose how to log in
          </Button>
        )}
        <p className="muted small">
          ReelDistill never sees your password and keeps the session only on this computer. Downloads go slowly on
          purpose to keep your account safe.
        </p>
        {st.connected && (
          <Button kind="ghost" size="sm" onClick={() => setModal(true)}>
            Login options
          </Button>
        )}
      </div>
      {modal && <InstagramModal onClose={() => setModal(false)} />}
    </>
  );
}

function Done({ finish }: { finish: (then: "samples" | "new" | "home") => Promise<boolean> }) {
  const setup = useStore((s) => s.setup)!;
  const [busy, setBusy] = useState("");
  const run = async (what: "samples" | "new" | "home") => {
    setBusy(what);
    if (!(await finish(what))) setBusy("");
  };
  return (
    <>
      <div className="empty-icon" style={{ marginBottom: 14 }}>
        <PartyPopper size={30} />
      </div>
      <h1>You're all set</h1>
      <p className="lead">Pick how you'd like to start.</p>
      {!setup.ai.ready && (
        <Callout tone="warn" title="The AI isn't connected yet">
          You can explore the app, but runs need an AI. Connect one in Settings.
        </Callout>
      )}
      <div className="grid grid-2 mt-lg">
        <button className="choice" onClick={() => run("new")} disabled={!!busy}>
          <span className="choice-title">
            <Instagram size={18} /> Distill one of my collections
          </span>
          <span className="choice-text">Pick a saved collection on Instagram. We start with a quick test on 5 reels.</span>
        </button>
        <button className="choice" onClick={() => run("samples")} disabled={!!busy || !setup.ai.ready}>
          <span className="choice-title">
            <FlaskConical size={18} /> Try it with sample reels
          </span>
          <span className="choice-text">Seven made-up developer reels, no Instagram needed. Takes about a minute.</span>
        </button>
      </div>
      <div className="wizard-foot">
        <span />
        <Button kind="ghost" onClick={() => run("home")} busy={busy === "home"}>
          Just open the app
        </Button>
      </div>
    </>
  );
}
