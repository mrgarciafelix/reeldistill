import { CheckCircle2, ExternalLink, Eye, EyeOff, KeyRound } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type AIStatus, type Provider } from "../api";
import { Button, Callout, Field, Modal } from "../components/ui";
import { desktop, openExternal, readClipboard } from "../desktop";
import { refreshSetup, toast, useStore } from "../store";

const KEY_PATTERNS: Record<string, RegExp> = {
  gemini: /AIza[0-9A-Za-z_-]{30,}/,
  anthropic: /sk-ant-[0-9A-Za-z_-]{20,}/,
  openai: /sk-[0-9A-Za-z_-]{20,}/,
};

const STEPS: Record<string, string[]> = {
  gemini: [
    "Click the button below. Google AI Studio opens in your browser.",
    "Sign in with any Google account and click “Create API key”. It's free; no card needed.",
    "Copy the key and come back here. It's pasted for you if it's on your clipboard.",
  ],
  anthropic: [
    "Open the Anthropic Console and sign in.",
    "Create a key under API keys (the API is paid; add credit first).",
    "Copy the key and come back here.",
  ],
  openai: [
    "Open your provider's API keys page and sign in.",
    "Create a key and copy it.",
    "Come back here and paste it. Local servers (LM Studio, Ollama's OpenAI mode) may not need a key.",
  ],
};

export default function AIKeyModal({
  provider,
  onClose,
  onDone,
}: {
  provider: Provider;
  onClose: () => void;
  onDone?: (status: AIStatus) => void;
}) {
  const [key, setKey] = useState("");
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [canForce, setCanForce] = useState(false);
  const [fromClipboard, setFromClipboard] = useState(false);
  const [done, setDone] = useState<string>("");
  const [baseUrl, setBaseUrl] = useState("");
  const pattern = KEY_PATTERNS[provider.id];
  const keystore = useStore((s) => s.setup?.ai.keystore) || "your computer's credential manager";

  useEffect(() => {
    if (provider.id === "openai") {
      api.get<AIStatus>("/api/ai").then((s) => setBaseUrl(s.openai_base_url || "https://api.openai.com/v1"));
    }
  }, [provider.id]);

  // Paste the key automatically when the user comes back with it on the clipboard.
  useEffect(() => {
    const tryClipboard = async () => {
      if (key || !pattern) return;
      const text = (await readClipboard()).trim();
      const m = text.match(pattern);
      if (m) {
        setKey(m[0]);
        setFromClipboard(true);
        setError("");
      }
    };
    tryClipboard();
    if (desktop) return desktop.onWindowFocus(tryClipboard);
    window.addEventListener("focus", tryClipboard);
    return () => window.removeEventListener("focus", tryClipboard);
  }, [key, pattern]);

  const save = async (force = false) => {
    setBusy(true);
    setError("");
    try {
      if (provider.id === "openai" && baseUrl) await api.put("/api/ai", { openai_base_url: baseUrl });
      const res = await api.post("/api/ai/key", { provider: provider.id, key, force });
      if (!res.ok && !force) {
        setError(res.error || "That key didn't work.");
        setCanForce(/reach|internet|rate-limiting|error \(HTTP 5/i.test(res.error || ""));
        return;
      }
      const status = (res.status || (await api.get("/api/ai"))) as AIStatus;
      setDone(status.model);
      await refreshSetup();
      toast(`${provider.label} connected.`, "success");
      window.setTimeout(() => {
        onDone?.(status);
        onClose();
      }, 900);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title={`Connect ${provider.label}`}
      onClose={onClose}
      width={560}
      footer={
        <>
          <Button kind="ghost" onClick={onClose}>
            Cancel
          </Button>
          {canForce && (
            <Button onClick={() => save(true)} busy={busy}>
              Save anyway
            </Button>
          )}
          <Button kind="primary" onClick={() => save(false)} busy={busy} disabled={!key.trim() || !!done}>
            Connect
          </Button>
        </>
      }
    >
      {done ? (
        <Callout tone="good" title="Connected">
          The AI is ready{done ? ` (model ${done})` : ""}.
        </Callout>
      ) : (
        <>
          <ol className="step-list" style={{ marginTop: 0 }}>
            {(STEPS[provider.id] || STEPS.openai).map((text, i) => (
              <li key={i}>
                <span className="step-num">{i + 1}</span>
                <span>{text}</span>
              </li>
            ))}
          </ol>
          {provider.key_url && (
            <div className="mt">
              <Button icon={<ExternalLink size={16} />} onClick={() => openExternal(provider.key_url!)}>
                {provider.id === "gemini" ? "Open Google AI Studio" : "Open the API keys page"}
              </Button>
            </div>
          )}
          <div className="mt-lg">
            {provider.id === "openai" && (
              <Field label="Server address" help="Leave as is for OpenAI. Groq, OpenRouter and LM Studio have their own.">
                <input type="text" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} />
              </Field>
            )}
            <Field
              label="Your API key"
              help={
                fromClipboard ? (
                  <span className="row" style={{ color: "var(--good)" }}>
                    <CheckCircle2 size={14} /> Found a key on your clipboard and pasted it.
                  </span>
                ) : (
                  `${provider.key_hint ? provider.key_hint + ". " : ""}It's kept in ${keystore}, never in a collection's files.`
                )
              }
              error={error}
            >
              <div className="input-row">
                <input
                  type={show ? "text" : "password"}
                  value={key}
                  placeholder={provider.id === "gemini" ? "AIza…" : "Paste the key here"}
                  onChange={(e) => {
                    setKey(e.target.value);
                    setFromClipboard(false);
                    setError("");
                    setCanForce(false);
                  }}
                  onKeyDown={(e) => e.key === "Enter" && key.trim() && save(false)}
                  autoComplete="off"
                  spellCheck={false}
                />
                <button className="icon-btn" onClick={() => setShow(!show)} title={show ? "Hide" : "Show"}>
                  {show ? <EyeOff size={18} /> : <Eye size={18} />}
                </button>
              </div>
            </Field>
          </div>
          {provider.id === "gemini" && (
            <p className="muted small">
              <KeyRound size={13} style={{ verticalAlign: -2 }} /> On the free tier Google may use what you send to
              improve its products. Choose Ollama in Settings if your collection is private.
            </p>
          )}
        </>
      )}
    </Modal>
  );
}
