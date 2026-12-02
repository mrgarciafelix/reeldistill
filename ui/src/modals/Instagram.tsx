import { Instagram as InstagramIcon, LogIn, LogOut, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { api, type InstagramStatus } from "../api";
import { Button, Callout, Field, Modal } from "../components/ui";
import { desktop } from "../desktop";
import { refreshSetup, toast, useStore } from "../store";

export async function connectInstagram(): Promise<boolean> {
  if (!desktop) return false;
  let res;
  try {
    res = await desktop.instagramLogin();
  } catch (e: any) {
    toast(e.message || String(e), "error");
    return false;
  }
  await refreshSetup();
  if (res.ok) toast(res.username ? `Instagram connected as @${res.username}.` : "Instagram connected.", "success");
  else if (res.error) toast(res.error, "error");
  return res.ok;
}

export function InstagramStatusLine({ st }: { st: InstagramStatus }) {
  if (st.mode === "firefox") return <span>Using your Firefox login</span>;
  if (st.mode === "file") return <span>Using the cookies file {st.file}</span>;
  if (st.connected) return <span>Connected{st.username ? ` as @${st.username}` : ""}</span>;
  if (st.expired) return <span>The login expired: connect again</span>;
  return <span>Not connected</span>;
}

export default function InstagramModal({ onClose }: { onClose: () => void }) {
  const st = useStore((s) => s.setup?.instagram);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [file, setFile] = useState(st?.file || "");

  if (!st) return null;

  const login = async () => {
    setBusy(true);
    setError("");
    try {
      const ok = await connectInstagram();
      if (ok) onClose();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const logout = async () => {
    setBusy(true);
    try {
      if (desktop) await desktop.instagramLogout();
      await api.del("/api/instagram");
      await refreshSetup();
      toast("Logged out of Instagram in ReelDistill.");
    } catch (e: any) {
      setError(e.message || String(e));
    } finally {
      setBusy(false);
    }
  };

  const setMode = async (mode: string) => {
    setBusy(true);
    setError("");
    try {
      await api.put("/api/instagram/mode", { mode, cookies_file: file, browser: "firefox" });
      await refreshSetup();
      onClose();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title="Connect Instagram" onClose={onClose} width={560}>
      <div className="col gap-lg">
        <div className="row" style={{ alignItems: "flex-start", gap: 14 }}>
          <div className="empty-icon" style={{ width: 48, height: 48, borderRadius: 14, flexShrink: 0 }}>
            <InstagramIcon size={24} />
          </div>
          <div>
            <p style={{ margin: 0 }}>
              ReelDistill downloads your <b>own saved collections</b>, so it needs to be logged in as you. Instagram has
              no official way to do this, so the app logs in the way a browser does.
            </p>
            <p className="muted small" style={{ marginTop: 6 }}>
              <ShieldCheck size={13} style={{ verticalAlign: -2 }} /> You type your password into Instagram's own page.
              ReelDistill only keeps the login session on this computer. Downloads go slowly on purpose to keep your
              account safe.
            </p>
          </div>
        </div>
        {error && <Callout tone="bad">{error}</Callout>}

        {st.mode === "app" && st.connected ? (
          <Callout
            tone="good"
            title={<InstagramStatusLine st={st} />}
            actions={
              <>
                {desktop && (
                  <Button size="sm" icon={<LogIn size={15} />} onClick={login} busy={busy}>
                    Log in again
                  </Button>
                )}
                <Button size="sm" kind="danger" icon={<LogOut size={15} />} onClick={logout} busy={busy}>
                  Log out
                </Button>
              </>
            }
          >
            Use the account that owns the collection: other accounts can't see your saved posts.
          </Callout>
        ) : desktop ? (
          <div className="col">
            {st.expired && <Callout tone="warn" title="Your Instagram login expired" />}
            <Button kind="primary" size="lg" icon={<LogIn size={18} />} onClick={login} busy={busy}>
              Log in to Instagram
            </Button>
            <span className="muted small">A window with Instagram's login page opens. It closes by itself once you're in.</span>
          </div>
        ) : (
          <Callout tone="info" title="You're using ReelDistill in a browser">
            The built-in login window is part of the desktop app. In a browser, use one of the options below.
          </Callout>
        )}

        <details>
          <summary className="muted" style={{ cursor: "pointer" }}>
            Other ways to log in
          </summary>
          <div className="col mt">
            <div className="card" style={{ marginTop: 0 }}>
              <b>Use your Firefox login</b>
              <p className="muted small">
                Log in to instagram.com in Firefox, then close Firefox. (Chrome and Edge can't be read on Windows.)
              </p>
              <Button size="sm" onClick={() => setMode("firefox")} busy={busy}>
                Use Firefox
              </Button>
            </div>
            <div className="card">
              <b>Use a cookies.txt file</b>
              <p className="muted small">Exported with a browser extension while logged in to Instagram.</p>
              <Field label="File">
                <div className="input-row">
                  <input type="text" value={file} onChange={(e) => setFile(e.target.value)} placeholder="C:\Users\you\cookies.txt" />
                  {desktop && (
                    <Button
                      size="sm"
                      onClick={async () => {
                        const p = await desktop!.pickFile({ title: "Choose cookies.txt", filters: [{ name: "Cookies", extensions: ["txt"] }] });
                        if (p) setFile(p);
                      }}
                    >
                      Browse
                    </Button>
                  )}
                </div>
              </Field>
              <Button size="sm" onClick={() => setMode("file")} disabled={!file} busy={busy}>
                Use this file
              </Button>
            </div>
            {st.mode !== "app" && desktop && (
              <Button size="sm" kind="ghost" onClick={() => setMode("app")}>
                Go back to the built-in login
              </Button>
            )}
          </div>
        </details>
      </div>
    </Modal>
  );
}
