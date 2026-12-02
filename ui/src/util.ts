import { useEffect, useState } from "react";

// ---------------------------------------------------------------------------
// hash routing: #/ , #/c/<id>/<tab> , #/settings/<section>
// ---------------------------------------------------------------------------

export function useRoute(): string[] {
  const parse = () => location.hash.replace(/^#\/?/, "").split("?")[0].split("/").filter(Boolean);
  const [route, setRoute] = useState<string[]>(parse);
  useEffect(() => {
    const onHash = () => setRoute(parse());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  return route;
}

export function go(path: string) {
  const target = "#/" + path.replace(/^\/+/, "");
  if (location.hash !== target) location.hash = target;
}

// ---------------------------------------------------------------------------
// formatting
// ---------------------------------------------------------------------------

export function fmtTime(t: number | null | undefined): string {
  if (t === null || t === undefined) return "";
  const s = Math.max(0, Math.round(t));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function fmtBytes(n: number): string {
  if (!n) return "0 MB";
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)} GB`;
  return `${Math.round(n / 1e6)} MB`;
}

export function ago(iso?: string): string {
  if (!iso) return "";
  const t = new Date(iso).getTime();
  if (isNaN(t)) return iso;
  const s = Math.round((Date.now() - t) / 1000);
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  const d = Math.round(s / 86400);
  if (d < 30) return `${d} day${d === 1 ? "" : "s"} ago`;
  return new Date(iso).toLocaleDateString();
}

export function plural(n: number, one: string, many = one + "s"): string {
  return `${n.toLocaleString()} ${n === 1 ? one : many}`;
}

/** When Gemini's free daily quota resets: midnight in America/Los_Angeles, shown in local time. */
export function quotaResetLocal(): string {
  try {
    const now = new Date();
    const la = new Date(now.toLocaleString("en-US", { timeZone: "America/Los_Angeles" }));
    const offset = now.getTime() - la.getTime();
    const next = new Date(la);
    next.setHours(24, 0, 0, 0);
    const local = new Date(next.getTime() + offset);
    return local.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  } catch {
    return "midnight Pacific time";
  }
}

// ---------------------------------------------------------------------------
// labels
// ---------------------------------------------------------------------------

export const STATUS: Record<string, { label: string; emoji: string; tone: string; help: string }> = {
  verified: { label: "Verified", emoji: "✅", tone: "good", help: "The fact-check agrees with it." },
  context_dependent: { label: "True with conditions", emoji: "🟨", tone: "warn", help: "Right in some situations." },
  opinion: { label: "Opinion", emoji: "💬", tone: "neutral", help: "A preference, not a fact." },
  unverified: { label: "Unverified", emoji: "❓", tone: "neutral", help: "Couldn't be confirmed either way." },
  outdated: { label: "Outdated", emoji: "🕰️", tone: "bad", help: "Was true once, isn't anymore." },
  disputed: { label: "Incorrect", emoji: "❌", tone: "bad", help: "The fact-check says it's wrong." },
};
export const STATUS_ORDER = ["verified", "context_dependent", "opinion", "unverified", "outdated", "disputed"];

export const KINDS: Record<string, { label: string; emoji: string }> = {
  do: { label: "Do", emoji: "👍" },
  dont: { label: "Don't", emoji: "👎" },
  warning: { label: "Pitfalls", emoji: "⚠️" },
  fact: { label: "How it works", emoji: "💡" },
  tip: { label: "Tips & tricks", emoji: "🛠️" },
  tool: { label: "Tools & resources", emoji: "🧰" },
  opinion: { label: "Opinions", emoji: "💬" },
};
export const KIND_ORDER = ["do", "dont", "warning", "fact", "tip", "tool", "opinion"];

export const METHOD: Record<string, string> = {
  ai_model_knowledge: "Checked by AI from its own knowledge",
  ai_web_grounded: "Checked by AI with a Google search",
  human: "Reviewed by you",
  none: "Not fact-checked yet",
};

export const FLAGS: Record<string, string> = {
  single_source: "Single source",
  promotional_sources: "From promotional reels",
  overgeneralized: "Stated too absolutely",
  contested: "Sources disagree",
};

export const MODALITY: Record<string, { label: string; emoji: string }> = {
  audio: { label: "Said", emoji: "🔊" },
  visual: { label: "Shown", emoji: "👁️" },
  caption: { label: "Caption", emoji: "📝" },
};

export const STAGE_LABELS: Record<string, string> = {
  fetch: "Download",
  extract: "Read",
  understand: "Understand",
  synthesize: "Merge & fact-check",
  render: "Write",
};

export function classes(...names: (string | false | null | undefined)[]): string {
  return names.filter(Boolean).join(" ");
}
