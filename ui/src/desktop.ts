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

export interface DesktopBridge {
  platform: string;
  version: string;
  locale: string;
  instagramLogin(): Promise<PickResult>;
  instagramPickCollection(opts: { username?: string }): Promise<PickResult>;
  instagramLogout(): Promise<void>;
  instagramSyncCookies(): Promise<boolean>;
  openExternal(url: string): Promise<void>;
  openPath(path: string): Promise<string>;
  showItemInFolder(path: string): Promise<void>;
  pickFolder(opts?: { title?: string; defaultPath?: string }): Promise<string | null>;
  pickFile(opts?: { title?: string; filters?: { name: string; extensions: string[] }[] }): Promise<string | null>;
  readClipboard(): Promise<string>;
  onWindowFocus(cb: () => void): () => void;
  relaunch(): void;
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
