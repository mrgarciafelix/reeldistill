import { useSyncExternalStore } from "react";
import { api, token, type Job, type LogLine, type SetupStatus } from "./api";

// A tiny global store: setup status, live jobs (from Server-Sent Events) and toasts.

export interface Toast {
  id: number;
  kind: "info" | "success" | "error";
  text: string;
}

interface State {
  setup: SetupStatus | null;
  setupError: string;
  connected: boolean;
  jobs: Record<string, Job>;
  logs: Record<string, LogLine[]>;
  toasts: Toast[];
  version: number; // bumps when collections may have changed (a run finished, etc.)
}

let state: State = {
  setup: null,
  setupError: "",
  connected: false,
  jobs: {},
  logs: {},
  toasts: [],
  version: 0,
};

const listeners = new Set<() => void>();

function set(patch: Partial<State> | ((s: State) => Partial<State>)) {
  const p = typeof patch === "function" ? patch(state) : patch;
  state = { ...state, ...p };
  listeners.forEach((l) => l());
}

export function useStore<T>(select: (s: State) => T): T {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => select(state),
  );
}

export function getState(): State {
  return state;
}

// ---------------------------------------------------------------------------
// setup status
// ---------------------------------------------------------------------------

export async function refreshSetup(): Promise<SetupStatus | null> {
  try {
    const setup = await api.get<SetupStatus>("/api/setup");
    set({ setup, setupError: "" });
    return setup;
  } catch (e: any) {
    set({ setupError: e.message || String(e) });
    return null;
  }
}

export function bumpVersion() {
  set((s) => ({ version: s.version + 1 }));
}

// ---------------------------------------------------------------------------
// toasts
// ---------------------------------------------------------------------------

let toastId = 0;
export function toast(text: string, kind: Toast["kind"] = "info", ms = 4500) {
  const id = ++toastId;
  set((s) => ({ toasts: [...s.toasts, { id, kind, text }] }));
  window.setTimeout(() => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })), ms);
}

export function dismissToast(id: number) {
  set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) }));
}

// ---------------------------------------------------------------------------
// live events
// ---------------------------------------------------------------------------

type JobListener = (job: Job, previous: Job | undefined) => void;
const jobListeners = new Set<JobListener>();

export function onJobChange(fn: JobListener): () => void {
  jobListeners.add(fn);
  return () => jobListeners.delete(fn);
}

function upsertJob(job: Job) {
  const previous = state.jobs[job.id];
  const logs = state.logs[job.id];
  const patch: Partial<State> = { jobs: { ...state.jobs, [job.id]: job } };
  if (!logs && job.log?.length) patch.logs = { ...state.logs, [job.id]: job.log };
  set(patch);
  const finished = previous && previous.status !== job.status && !["queued", "running"].includes(job.status);
  if (finished) {
    bumpVersion();
    if (["speech_download", "gpu_download", "ollama_pull", "ollama_install"].includes(job.kind)) refreshSetup();
  }
  jobListeners.forEach((l) => l(job, previous));
}

function appendLog(jobId: string, line: LogLine) {
  const current = state.logs[jobId] || [];
  const next = current.length > 1500 ? [...current.slice(-1000), line] : [...current, line];
  set({ logs: { ...state.logs, [jobId]: next } });
}

let source: EventSource | null = null;
let retry = 1000;

export function connectEvents() {
  if (source) source.close();
  source = new EventSource(`/api/events?token=${encodeURIComponent(token)}`);
  source.onopen = () => {
    retry = 1000;
    set({ connected: true });
  };
  source.onmessage = (e) => {
    let ev: any;
    try {
      ev = JSON.parse(e.data);
    } catch {
      return;
    }
    if (ev.type === "hello") {
      const jobs: Record<string, Job> = {};
      for (const j of ev.jobs as Job[]) jobs[j.id] = j;
      // After a reconnect, anything may have finished (or the engine restarted): refresh what depends on jobs.
      const changed =
        Object.keys(state.jobs).length > 0 &&
        (Object.values(state.jobs).some((old) => !jobs[old.id] || jobs[old.id].status !== old.status) ||
          Object.keys(jobs).some((id) => !state.jobs[id]));
      set({ jobs });
      if (changed) {
        bumpVersion();
        refreshSetup();
      }
    } else if (ev.type === "job") {
      upsertJob(ev.job as Job);
    } else if (ev.type === "log") {
      appendLog(ev.job_id, ev.line as LogLine);
    }
  };
  source.onerror = () => {
    set({ connected: false });
    source?.close();
    source = null;
    window.setTimeout(connectEvents, retry);
    retry = Math.min(retry * 2, 10000);
  };
}

export async function loadJobLog(jobId: string) {
  try {
    const job = await api.get<Job>(`/api/jobs/${jobId}`);
    set({ logs: { ...state.logs, [jobId]: job.log }, jobs: { ...state.jobs, [jobId]: job } });
  } catch {
    /* the job may be gone after a restart */
  }
}

export function isActive(job?: Job | null): boolean {
  return !!job && (job.status === "running" || job.status === "queued");
}

export function useJob(jobId?: string | null): Job | undefined {
  return useStore((s) => (jobId ? s.jobs[jobId] : undefined));
}

export function useActiveJob(predicate: (j: Job) => boolean): Job | undefined {
  return useStore((s) => Object.values(s.jobs).find((j) => isActive(j) && predicate(j)));
}

export function useLatestJob(predicate: (j: Job) => boolean): Job | undefined {
  return useStore((s) => {
    const list = Object.values(s.jobs).filter(predicate);
    list.sort((a, b) => (a.created_at < b.created_at ? 1 : -1));
    return list[0];
  });
}
