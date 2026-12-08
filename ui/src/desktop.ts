// The bridge the desktop app (Electron) exposes as window.desktop. In a plain browser it's missing, and the UI falls
// back to typed paths and browser logins.

export interface PickResult {
  ok: boolean;
  url?: string;
  title?: string;
  username?: string;
  cancelled?: boolean;
  error?: string;
}

/** The app's update status (see desktop/lib/updater.js). */
export interface UpdateState {
  status: "off" | "idle" | "checking" | "latest" | "downloading" | "ready" | "installing" | "error";
  current: string;
  version?: string;
  notes?: string;
  page?: string;
  percent?: number;
  error?: string;
  checkedAt?: number;
  canInstall?: boolean;
  /** Set on the first start after an update: the version it replaced. */
  updatedFrom?: string;
}

export interface DesktopBridge {
  platform: string;
  version: string;
  locale: string;
  instagramLogin(): Promise<PickResult>;
  instagramPickCollection(opts: { username?: string }): Promise<PickResult>;
  instagramLogout(): Promise<void>;
  instagramSyncCookies(): Promise<boolean>;
  openExternal(url: string): Promise<void>;
  showItemInFolder(path: string): Promise<void>;
  pickFolder(opts?: { title?: string; defaultPath?: string }): Promise<string | null>;
  pickFile(opts?: { title?: string; filters?: { name: string; extensions: string[] }[] }): Promise<string | null>;
  readClipboard(): Promise<string>;
  onWindowFocus(cb: () => void): () => void;
  relaunch(): void;
  updateState?(): Promise<UpdateState>;
  updateCheck?(): Promise<UpdateState>;
  updateInstall?(): Promise<{ ok: boolean; error?: string; cancelled?: boolean }>;
  onUpdate?(cb: (state: UpdateState) => void): () => void;
}

declare global {
  interface Window {
    desktop?: DesktopBridge;
  }
}

export const desktop: DesktopBridge | undefined = window.desktop;
export const isDesktop = !!desktop;

export async function openExternal(url: string) {
  if (desktop) return desktop.openExternal(url);
  window.open(url, "_blank", "noopener,noreferrer");
}

export async function readClipboard(): Promise<string> {
  try {
    if (desktop) return await desktop.readClipboard();
    return await navigator.clipboard.readText();
  } catch {
    return "";
  }
}
