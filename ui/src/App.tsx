import { FolderHeart, Loader2, Settings as SettingsIcon, Sparkles } from "lucide-react";
import { useEffect } from "react";
import { token } from "./api";
import { Button, Progress, Toasts } from "./components/ui";
import UpdateBanner from "./components/UpdateBanner";
import CollectionPage from "./screens/Collection";
import Home from "./screens/Home";
import Settings from "./screens/Settings";
import Setup from "./screens/Setup";
import { connectEvents, isActive, refreshSetup, useStore } from "./store";
import { classes, go, useRoute } from "./util";

export default function App() {
  const setup = useStore((s) => s.setup);
  const setupError = useStore((s) => s.setupError);
  const route = useRoute();

  useEffect(() => {
    refreshSetup();
    connectEvents();
  }, []);

  if (!token) {
    return (
      <div className="center-screen">
        <div className="card" style={{ maxWidth: 460 }}>
          <h2>Open ReelDistill from the app</h2>
          <p className="muted mt">
            This page needs the link the app opens for you. Start ReelDistill again, or run <code>reeldistill ui</code>.
          </p>
        </div>
      </div>
    );
  }

  if (!setup) {
    return (
      <div className="center-screen">
        {setupError ? (
          <div className="card" style={{ maxWidth: 460 }}>
            <h2>Can't reach the ReelDistill engine</h2>
            <p className="muted mt">{setupError}</p>
            <Button kind="primary" onClick={() => refreshSetup()}>
              Try again
            </Button>
          </div>
        ) : (
          <div className="row muted">
            <Loader2 className="spin" size={18} /> Starting…
          </div>
        )}
        <Toasts />
      </div>
    );
  }

  if (!setup.setup_done || route[0] === "setup") {
    return (
      <>
        <Setup />
        <Toasts />
      </>
    );
  }

  return (
    <div className="app">
      <Sidebar route={route} />
      <main className="main">
        <Connection />
        <UpdateBanner />
        {route[0] === "c" && route[1] ? (
          <CollectionPage key={route[1]} cid={route[1]} tab={route[2] || "run"} />
        ) : route[0] === "settings" ? (
          <Settings section={route[1] || "ai"} />
        ) : (
          <Home />
        )}
      </main>
      <Toasts />
    </div>
  );
}

function Connection() {
  const connected = useStore((s) => s.connected);
  if (connected) return null;
  return <div className="offline-bar">Reconnecting to the engine… live progress will resume in a moment.</div>;
}

function Sidebar({ route }: { route: string[] }) {
  const jobs = useStore((s) => s.jobs);
  const active = Object.values(jobs).filter(isActive);
  return (
    <nav className="sidebar">
      <div className="brand">
        <div className="brand-mark">
          <Sparkles size={17} />
        </div>
        <span>ReelDistill</span>
      </div>
      <button className={classes("nav-item", route[0] !== "settings" && "active")} onClick={() => go("")}>
        <FolderHeart size={18} />
        <span className="label">Collections</span>
      </button>
      <button className={classes("nav-item", route[0] === "settings" && "active")} onClick={() => go("settings")}>
        <SettingsIcon size={18} />
        <span className="label">Settings</span>
      </button>
      <div className="sidebar-foot">
        {active.map((job) => (
          <div
            key={job.id}
            className="mini-job"
            onClick={() => (job.collection_id ? go(`c/${job.collection_id}/run`) : go("settings"))}
            title={job.title}
          >
            <div className="truncate" style={{ fontWeight: 600 }}>
              {job.meta?.collection || job.title}
            </div>
            <div className="truncate muted">{job.progress.label || job.title}</div>
            <div className="mt" style={{ marginTop: 6 }}>
              <Progress value={job.progress.percent} />
            </div>
          </div>
        ))}
      </div>
    </nav>
  );
}
