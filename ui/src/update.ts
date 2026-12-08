// The desktop app's update status, shared by the update banner and Settings → About.

import { useEffect, useState } from "react";
import { desktop, type UpdateState } from "./desktop";
import { toast } from "./store";

let current: UpdateState | null = null;
const listeners = new Set<(state: UpdateState) => void>();
let started = false;

function publish(state: UpdateState) {
  current = state;
  listeners.forEach((listener) => listener(state));
}

function start() {
  if (started || !desktop?.updateState) return;
  started = true;
  desktop.onUpdate?.(publish);
  desktop
    .updateState()
    .then(publish)
    .catch(() => undefined);
}

export function useUpdate(): UpdateState | null {
  const [state, setState] = useState(current);
  useEffect(() => {
    start();
    listeners.add(setState);
    if (current) setState(current);
    return () => {
      listeners.delete(setState);
    };
  }, []);
  return state;
}

export async function checkForUpdates() {
  if (!desktop?.updateCheck) return;
  try {
    publish(await desktop.updateCheck());
  } catch (e: any) {
    toast(e?.message || "Couldn't check for updates.", "error");
  }
}

export async function installUpdate() {
  if (!desktop?.updateInstall) return;
  try {
    const r = await desktop.updateInstall();
    if (!r.ok && !r.cancelled) toast(r.error || "The update didn't start.", "error", 9000);
  } catch (e: any) {
    toast(e?.message || "The update didn't start.", "error", 9000);
  }
}
