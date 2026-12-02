import { Bot, CircleDashed, Globe, UserCheck } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type Handbook, type Point, type Verification } from "../../api";
import { Badge } from "../../components/ui";
import { useStore } from "../../store";
import { KINDS, METHOD, STATUS } from "../../util";

/** Loads the handbook (kb.json with reviews applied) and reloads it when a run finishes. */
export function useHandbook(cid: string) {
  const version = useStore((s) => s.version);
  const [hb, setHb] = useState<Handbook | null>(null);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const reload = useCallback(async () => {
    try {
      const data = await api.get<Handbook>(`/api/collections/${cid}/handbook`);
      setHb(data);
      setMissing(false);
      setError("");
    } catch (e: any) {
      if (e instanceof ApiError && e.status === 404) {
        setMissing(true);
        setHb(null);
      } else setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [cid]);

  useEffect(() => {
    reload();
  }, [reload, version]);

  return { hb, missing, error, loading, reload, setHb };
}

const METHOD_ICON: Record<string, JSX.Element> = {
  human: <UserCheck size={13} />,
  ai_web_grounded: <Globe size={13} />,
  ai_model_knowledge: <Bot size={13} />,
  none: <CircleDashed size={13} />,
};

/** A verdict is never shown without the method that produced it. */
export function Verdict({ v, compact = false }: { v?: Verification; compact?: boolean }) {
  const status = STATUS[v?.status || "unverified"] || STATUS.unverified;
  const method = v?.method || "none";
  const label = METHOD[method] || method;
  return (
    <span className="verdict">
      <Badge tone={status.tone} title={status.help}>
        {status.emoji} {status.label}
      </Badge>
      <span className="method" title={label}>
        {METHOD_ICON[method] || METHOD_ICON.none}
        {compact ? shortMethod(method) : label}
      </span>
    </span>
  );
}

function shortMethod(method: string): string {
  if (method === "human") return "you";
  if (method === "ai_web_grounded") return "AI + search";
  if (method === "ai_model_knowledge") return "AI";
  return "not checked";
}

export function kindLabel(kind: string): string {
  const k = KINDS[kind];
  return k ? `${k.emoji} ${k.label}` : kind;
}

export function isDemoted(p: Point): boolean {
  const s = p.verification?.status;
  return s === "disputed" || s === "outdated";
}

/** Points that most need a human look come first. */
export function reviewPriority(p: Point): number {
  const s = p.verification?.status || "unverified";
  let score = 0;
  if (s === "disputed" || s === "outdated") score += 100;
  if (s === "unverified") score += 60;
  if (s === "context_dependent") score += 30;
  if (p.flags.includes("contested")) score += 40;
  if (p.flags.includes("promotional_sources")) score += 20;
  if (p.flags.includes("overgeneralized")) score += 15;
  if (p.flags.includes("single_source")) score += 10;
  score += Math.round((1 - (p.verification?.confidence ?? 0.5)) * 10);
  return score;
}

export function needsLook(p: Point): boolean {
  const s = p.verification?.status || "unverified";
  return s !== "verified" || p.flags.includes("contested") || p.flags.includes("promotional_sources");
}

export function voicesLabel(p: Point): string {
  const n = p.authors?.length || p.voices || 1;
  return n === 1 ? "1 creator" : `${n} creators`;
}
