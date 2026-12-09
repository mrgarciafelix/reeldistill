// Talks to the local ReelDistill server. The token arrives in the URL hash (#token=…) and is kept per tab.

export type Json = Record<string, any>;

function readToken(): string {
  const m = location.hash.match(/token=([^&]+)/);
  if (m) {
    sessionStorage.setItem("rd-token", decodeURIComponent(m[1]));
    history.replaceState(null, "", location.pathname + location.search + location.hash.replace(/[#&]?token=[^&]+/, ""));
  }
  return sessionStorage.getItem("rd-token") || "";
}

export const token = readToken();

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function request<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = data && typeof data === "object" ? data.detail : data;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((d: any) => d.msg).join("; ")
          : `Something went wrong (HTTP ${res.status}).`;
    throw new ApiError(message, res.status);
  }
  return data as T;
}

export const api = {
  get: <T = any>(p: string) => request<T>("GET", p),
  post: <T = any>(p: string, body: unknown = {}) => request<T>("POST", p, body),
  put: <T = any>(p: string, body: unknown = {}) => request<T>("PUT", p, body),
  patch: <T = any>(p: string, body: unknown = {}) => request<T>("PATCH", p, body),
  del: <T = any>(p: string) => request<T>("DELETE", p),
};

export function fileUrl(cid: string, rel: string): string {
  return `/api/collections/${cid}/file?path=${encodeURIComponent(rel)}&token=${encodeURIComponent(token)}`;
}

// ---------------------------------------------------------------------------
// shapes
// ---------------------------------------------------------------------------

export interface Check {
  id: string;
  label: string;
  ok: boolean | null;
  detail: string;
  fix: string;
}

export interface Provider {
  id: string;
  label: string;
  needs_key: boolean;
  free: boolean;
  key_url?: string;
  key_hint?: string;
  about: string;
}

export interface AIStatus {
  provider: string;
  model: string;
  synth_model: string;
  video_mode: string;
  grounded_verification: boolean;
  ollama_url: string;
  openai_base_url: string;
  keys: Record<string, { configured: boolean; source: string; masked: string }>;
  ready: boolean;
  providers: Provider[];
  keystore: string;
  vision: boolean;
}

export interface SpeechModel {
  id: string;
  label: string;
  size_mb: number;
  note: string;
  recommended?: boolean;
  downloaded: boolean;
  bytes: number;
}

export interface SpeechStatus {
  model: string;
  downloaded: boolean;
  catalog: SpeechModel[];
  models_dir: string;
  gpu?: {
    installed: boolean;
    version: string;
    bytes: number;
    download_mb: number;
    supported: boolean;
    cards: { name: string; memory_gb: number; used_gb: number; driver: string }[];
  };
}

export interface InstagramStatus {
  connected: boolean;
  expired: boolean;
  username: string;
  user_id: string;
  session_expires: number | null;
  user_agent: string;
  cookies_file: string;
  mode: "app" | "firefox" | "file";
  browser: string;
  file: string;
}

export interface SetupStatus {
  version: string;
  desktop: boolean;
  environment: Record<string, string>;
  tools: Check[];
  tools_ok: boolean;
  ai: AIStatus;
  speech: SpeechStatus;
  instagram: InstagramStatus;
  library_dir: string;
  data_dir: string;
  setup_done: boolean;
  default_language: string;
  ready: boolean;
}

export interface Problem {
  title: string;
  message: string;
  action: string;
  level: "error" | "warning" | "info";
  text: string;
  stage?: string;
}

export interface LogLine {
  t: number;
  level: string;
  text: string;
}

export interface Job {
  id: string;
  kind: string;
  title: string;
  collection_id: string;
  meta: Json;
  status: "queued" | "running" | "done" | "failed" | "stopped";
  created_at: string;
  started_at: string;
  ended_at: string;
  exit_code: number | null;
  message: string;
  progress: {
    label?: string;
    done?: number;
    total?: number;
    percent?: number | null;
    stage?: string;
    stages?: string[];
    stage_states?: Record<string, string>;
    item?: string;
    waiting?: { seconds: number; since: number; reason: string };
    synth_step?: { step: string; index: number; total: number };
    stopping?: boolean;
  };
  counters: Json;
  result: Json;
  problems: Problem[];
  failed_items: { stage: string; item: string; detail: string }[];
  log: LogLine[];
  log_size: number;
}

export interface Source {
  kind: "instagram" | "folder" | "export" | "urls" | "samples" | "none";
  value: string;
  collection?: string;
  title?: string;
  username?: string;
}

export interface CollectionSummary {
  id: string;
  name: string;
  path: string;
  source: Source;
  language: string;
  created_at: string;
  exists: boolean;
  counts: { items: number; extracted: number; understood: number };
  handbook: null | {
    points: number;
    sections: number;
    raw_claims: number;
    authors: number;
    generated_at: string;
    model: string;
    title: string;
    contradictions: number;
  };
  outputs?: { markdown: string; json: string };
  last_run: Partial<Job>;
  active_job: Job | null;
}

export interface ItemRow {
  id: string;
  url: string;
  author: string;
  type: string;
  caption: string;
  posted_at: string;
  status: "downloaded" | "extracted" | "understood" | "failed";
  problem: string;
  thumb: string;
  duration: number | null;
  claims: number | null;
  summary: string;
  promo: boolean;
  warnings: string[];
}

export interface Evidence {
  item: string;
  claim: string;
  author: string;
  url: string;
  modality: "audio" | "visual" | "caption";
  t: number | null;
  slide: number | null;
  quote: string;
}

export interface Verification {
  status: string;
  confidence: number;
  rationale: string;
  correction: string;
  references: string[];
  method: string;
  model?: string;
  checked_on?: string;
  searched?: { title: string; uri: string }[];
}

export interface Point {
  id: string;
  section: string;
  kind: string;
  statement: string;
  conditions: string;
  rationale: string;
  nuance: string;
  members: string[];
  items: string[];
  authors: string[];
  evidence: Evidence[];
  code: { code: string; item: string }[];
  phrasings: { claim: string; statement: string }[];
  contradicts: { point: string; explanation: string }[];
  verification: Verification;
  ai_verification?: Verification;
  voices: number;
  flags: string[];
  confidence: { score: number; label: string };
}

export interface Handbook {
  collection: string;
  generated_at: string;
  model: string;
  output_language: string;
  stats: Json;
  overview: { tldr: string[]; themes: string; cautions: string[] };
  sections: { id: string; title: string; description: string; summary: string; points: string[] }[];
  points: Record<string, Point>;
  contradictions: { a: string; b: string; explanation: string }[];
  items: {
    id: string;
    url: string;
    author: string;
    type: string;
    summary: string;
    claims: number;
    has_knowledge: boolean;
    promo: boolean;
    promo_signals: string[];
  }[];
  creators: {
    author: string;
    items: number;
    points: number;
    verified_share: number;
    wrong_share: number;
    promo_items: number;
    absolutist_share: number;
    evidence_share: number;
  }[];
  reposts: string[][];
  reviews: Record<string, { status?: string; note?: string; correction?: string }>;
  outputs: { markdown: string; json: string };
}
