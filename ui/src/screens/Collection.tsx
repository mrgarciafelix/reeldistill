import { ArrowLeft, FolderOpen, Play, RefreshCw, Square } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type CollectionSummary } from "../api";
import { Button, Empty, Spinner, Tabs } from "../components/ui";
import { toast, useStore } from "../store";
import { go } from "../util";
import CollectionSettings from "./collection/CollectionSettings";
import HandbookTab from "./collection/Handbook";
import ReelsTab from "./collection/Reels";
import ReviewTab from "./collection/Review";
import RunTab, { startRun, stopRun, useCollectionRun } from "./collection/Run";
import { RunStatusBadge, sourceLabel } from "./Home";

type Tab = "run" | "reels" | "handbook" | "review" | "settings";
const TABS: Tab[] = ["run", "reels", "handbook", "review", "settings"];

export default function CollectionPage({ cid, tab }: { cid: string; tab: string }) {
  const version = useStore((s) => s.version);
  const [c, setC] = useState<CollectionSummary | null>(null);
  const [notFound, setNotFound] = useState(false);

  const load = useCallback(async () => {
    try {
      setC(await api.get<CollectionSummary>(`/api/collections/${cid}`));
    } catch (e: any) {
      if (e instanceof ApiError && e.status === 404) setNotFound(true);
      else toast(e.message, "error");
    }
  }, [cid]);

  useEffect(() => {
    load();
  }, [load, version]);

  if (notFound)
    return (
      <div className="page">
        <Empty title="This collection isn't in the app anymore">
          <Button onClick={() => go("")}>Back to your collections</Button>
        </Empty>
      </div>
    );
  if (!c)
    return (
      <div className="page">
        <div className="row muted">
          <Spinner /> Loading…
        </div>
      </div>
    );

  const current: Tab = (TABS as string[]).includes(tab) ? (tab as Tab) : "run";

  return (
    <div className="page wide">
      <button className="back" onClick={() => go("")}>
        <ArrowLeft size={14} /> Collections
      </button>
      <div className="coll-head">
        <div style={{ minWidth: 0 }}>
          <div className="row">
            <h1 className="truncate">{c.name}</h1>
            <RunStatusBadge c={c} />
          </div>
          <div className="coll-source">
            {sourceLabel(c)} · {c.language}
          </div>
        </div>
        <HeaderActions c={c} />
      </div>
      <Tabs<Tab>
        value={current}
        onChange={(t) => go(`c/${cid}/${t}`)}
        tabs={[
          { id: "run", label: "Run" },
          { id: "reels", label: "Reels", count: c.counts.items || null },
          { id: "handbook", label: "Handbook", count: c.handbook?.points ?? null },
          { id: "review", label: "Review" },
          { id: "settings", label: "Settings" },
        ]}
      />
      <div className="tab-body">
        {current === "run" && <RunTab c={c} onChanged={load} />}
        {current === "reels" && <ReelsTab c={c} />}
        {current === "handbook" && <HandbookTab c={c} />}
        {current === "review" && <ReviewTab c={c} />}
        {current === "settings" && <CollectionSettings c={c} onChanged={load} />}
      </div>
    </div>
  );
}

function HeaderActions({ c }: { c: CollectionSummary }) {
  const { job, active } = useCollectionRun(c);
  const setup = useStore((s) => s.setup)!;
  const [busy, setBusy] = useState(false);
  const fetchable = !!c.source && c.source.kind !== "none";

  return (
    <div className="row">
      <Button kind="ghost" size="sm" icon={<FolderOpen size={15} />} title="Open the collection's folder" onClick={() => api.post(`/api/collections/${c.id}/open`, { target: "folder" }).catch((e) => toast(e.message, "error"))}>
        Folder
      </Button>
      {active ? (
        <Button
          kind="danger"
          icon={<Square size={15} />}
          busy={busy || !!job?.progress?.stopping}
          onClick={async () => {
            setBusy(true);
            await stopRun(c.id);
            setBusy(false);
          }}
        >
          Stop
        </Button>
      ) : job ? (
        <Button
          kind="primary"
          icon={<RefreshCw size={16} />}
          busy={busy}
          disabled={!setup.ai.ready}
          title={fetchable ? "Downloads newly saved reels and updates the handbook. Reels already done are skipped." : "Processes anything new in the folder."}
          onClick={async () => {
            setBusy(true);
            const started = await startRun(c.id, { mode: fetchable ? "full" : "process" });
            setBusy(false);
            if (started) go(`c/${c.id}/run`);
          }}
        >
          {fetchable ? "Check for new reels" : "Run again"}
        </Button>
      ) : (
        <Button kind="primary" icon={<Play size={16} />} onClick={() => go(`c/${c.id}/run`)}>
          Start
        </Button>
      )}
    </div>
  );
}
