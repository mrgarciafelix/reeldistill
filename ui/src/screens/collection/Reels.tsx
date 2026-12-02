import { AlertTriangle, ExternalLink, Film, Image as ImageIcon, Megaphone, RotateCcw, Search } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, fileUrl, type CollectionSummary, type ItemRow, type Json } from "../../api";
import { Badge, Button, Drawer, Empty, Spinner } from "../../components/ui";
import { openExternal } from "../../desktop";
import { isActive, toast, useLatestJob, useStore } from "../../store";
import { classes, fmtTime, KINDS, MODALITY, plural } from "../../util";
import { startRun } from "./Run";

type Filter = "all" | "understood" | "pending" | "failed" | "promo";

function hashParam(name: string): string {
  const q = location.hash.split("?")[1] || "";
  return new URLSearchParams(q).get(name) || "";
}

export default function ReelsTab({ c }: { c: CollectionSummary }) {
  const version = useStore((s) => s.version);
  const live = useLatestJob((j) => j.collection_id === c.id && j.kind === "run");
  const running = isActive(live);
  const [rows, setRows] = useState<ItemRow[] | null>(null);
  const [filter, setFilter] = useState<Filter>((hashParam("filter") as Filter) || "all");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(hashParam("item") || null);

  const load = useCallback(async () => {
    try {
      setRows(await api.get<ItemRow[]>(`/api/collections/${c.id}/items`));
    } catch (e: any) {
      toast(e.message, "error");
      setRows([]);
    }
  }, [c.id]);

  useEffect(() => {
    load();
  }, [load, version]);

  // While a run is going, new reels appear and get analysed: refresh now and then.
  useEffect(() => {
    if (!running) return;
    const t = window.setInterval(load, 6000);
    return () => window.clearInterval(t);
  }, [running, load]);

  const counts = useMemo(() => {
    const r = rows || [];
    return {
      all: r.length,
      understood: r.filter((x) => x.status === "understood").length,
      pending: r.filter((x) => x.status === "downloaded" || x.status === "extracted").length,
      failed: r.filter((x) => x.status === "failed").length,
      promo: r.filter((x) => x.promo).length,
    };
  }, [rows]);

  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (rows || []).filter((r) => {
      if (filter === "understood" && r.status !== "understood") return false;
      if (filter === "pending" && !(r.status === "downloaded" || r.status === "extracted")) return false;
      if (filter === "failed" && r.status !== "failed") return false;
      if (filter === "promo" && !r.promo) return false;
      if (!needle) return true;
      return [r.author, r.caption, r.summary, r.id].some((s) => (s || "").toLowerCase().includes(needle));
    });
  }, [rows, filter, q]);

  if (rows === null)
    return (
      <div className="row muted">
        <Spinner /> Loading the reels…
      </div>
    );

  if (rows.length === 0)
    return (
      <div className="card">
        <Empty icon={<Film size={30} />} title="No reels yet">
          <p className="muted">{running ? "They appear here as they're downloaded." : "Run the collection to download them."}</p>
        </Empty>
      </div>
    );

  const chips: { id: Filter; label: string }[] = [
    { id: "all", label: "All" },
    { id: "understood", label: "Analysed" },
    { id: "pending", label: "Not analysed yet" },
    { id: "failed", label: "Had a problem" },
    { id: "promo", label: "Promotional" },
  ];

  return (
    <>
      <div className="row between wrap mb">
        <div className="chips">
          {chips
            .filter((ch) => ch.id === "all" || counts[ch.id] > 0 || filter === ch.id)
            .map((ch) => (
              <button key={ch.id} className={classes("chip", filter === ch.id && "on")} onClick={() => setFilter(ch.id)}>
                {ch.label} <span className="muted">{counts[ch.id]}</span>
              </button>
            ))}
        </div>
        <div className="search">
          <Search size={15} />
          <input type="search" placeholder="Search creators, captions…" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>
      {shown.length === 0 ? (
        <p className="muted">No reels match.</p>
      ) : (
        <div className="reel-grid">
          {shown.map((r) => (
            <ReelCard key={r.id} cid={c.id} r={r} onOpen={() => setOpen(r.id)} />
          ))}
        </div>
      )}
      {open && <ReelDrawer cid={c.id} iid={open} onClose={() => setOpen(null)} />}
    </>
  );
}

function ReelCard({ cid, r, onOpen }: { cid: string; r: ItemRow; onOpen: () => void }) {
  const [broken, setBroken] = useState(false);
  return (
    <div className="reel" onClick={onOpen}>
      <div className="reel-thumb">
        {r.thumb && !broken ? (
          <img src={fileUrl(cid, r.thumb)} alt="" loading="lazy" onError={() => setBroken(true)} />
        ) : r.type === "video" ? (
          <Film size={28} />
        ) : (
          <ImageIcon size={28} />
        )}
        {r.status === "failed" ? (
          <Badge tone="bad">Problem</Badge>
        ) : r.status !== "understood" ? (
          <Badge>Not analysed</Badge>
        ) : r.promo ? (
          <Badge tone="warn">Promo</Badge>
        ) : null}
      </div>
      <div className="reel-body">
        <div className="author truncate">@{r.author || "unknown"}</div>
        <div className="reel-summary">{r.summary || r.caption || r.problem || "—"}</div>
        <div className="small muted mt" style={{ marginTop: 4 }}>
          {r.duration ? fmtTime(r.duration) : r.type}
          {r.claims !== null && ` · ${plural(r.claims, "point")}`}
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// one reel
// ---------------------------------------------------------------------------

interface Detail {
  item: Json;
  extraction: Json | null;
  card: Json | null;
}

interface SeekTarget {
  media?: number | null;
  t?: number | null;
  slide?: number | null;
  nonce: number;
}

export function ReelDrawer({ cid, iid, onClose, at }: { cid: string; iid: string; onClose: () => void; at?: number | null }) {
  const [d, setD] = useState<Detail | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [target, setTarget] = useState<SeekTarget | null>(at != null ? { t: at, nonce: 1 } : null);
  const live = useLatestJob((j) => j.collection_id === cid && j.kind === "run");

  useEffect(() => {
    api
      .get<Detail>(`/api/collections/${cid}/items/${encodeURIComponent(iid)}`)
      .then(setD)
      .catch((e) => setError(e.message));
  }, [cid, iid]);

  const seek = (t: number | null | undefined, media?: number | null, slide?: number | null) =>
    setTarget({ t, media, slide, nonce: Date.now() });

  if (error)
    return (
      <Drawer onClose={onClose}>
        <Empty icon={<AlertTriangle size={28} />} title="Couldn't open this reel">
          <p className="muted">{error}</p>
        </Empty>
      </Drawer>
    );

  if (!d)
    return (
      <Drawer onClose={onClose}>
        <div className="row muted">
          <Spinner /> Loading…
        </div>
      </Drawer>
    );

  const { item, extraction: ex, card } = d;
  const media: { num: number; kind: string; path: string }[] = item.media || [];
  const segments: Json[] = ex?.transcript?.segments || [];
  const frames: Json[] = ex?.visual?.frames || [];
  const ocr = frames.filter((f) => (f.ocr || "").trim());
  const multiVideo = media.filter((m) => m.kind === "video").length > 1;

  return (
    <Drawer onClose={onClose} width={760}>
      <div className="row between wrap" style={{ paddingRight: 36 }}>
        <div>
          <h2>@{item.author || "unknown"}</h2>
          <div className="small muted">
            {item.type}
            {item.posted_at ? ` · posted ${new Date(item.posted_at).toLocaleDateString()}` : ""}
            {ex?.duration ? ` · ${fmtTime(ex.duration)}` : ""}
          </div>
        </div>
        <div className="row">
          {item.url && (
            <Button size="sm" icon={<ExternalLink size={14} />} onClick={() => openExternal(item.url)}>
              Instagram
            </Button>
          )}
          <Button
            size="sm"
            icon={<RotateCcw size={14} />}
            busy={busy}
            disabled={isActive(live)}
            title="Read and analyse this reel again, then update the handbook"
            onClick={async () => {
              setBusy(true);
              const job = await startRun(cid, { mode: "redo_item", only: [iid] });
              setBusy(false);
              if (job) toast("Redoing this reel. The handbook updates when it's done.", "info");
            }}
          >
            Redo
          </Button>
        </div>
      </div>

      {media.length > 0 && <MediaViewer cid={cid} media={media} target={target} />}

      {frames.length > 0 && (
        <>
          <div className="section-title">Frames the AI saw</div>
          <div className="frames">
            {frames.map((f, i) => (
              <div key={i} className="frame" onClick={() => seek(f.t, f.media, f.slide)} title={f.ocr || ""}>
                <img src={fileUrl(cid, f.path)} alt="" loading="lazy" />
                {f.t != null ? <span>{fmtTime(f.t)}</span> : f.slide != null ? <span>#{f.slide}</span> : null}
              </div>
            ))}
          </div>
        </>
      )}

      {card ? (
        <>
          <div className="section-title">What it teaches</div>
          {card.summary && <p>{card.summary}</p>}
          {(card.topics || []).length > 0 && (
            <div className="chips mt">
              {card.topics.map((t: string) => (
                <span key={t} className="chip">
                  {t}
                </span>
              ))}
            </div>
          )}
          {card.promo?.is_promotional && (
            <div className="row small mt" style={{ color: "var(--warn)" }}>
              <Megaphone size={14} /> Promotional{card.promo.signals?.length ? `: ${card.promo.signals.join(", ")}` : ""}
            </div>
          )}
          <div className="mt">
            {(card.claims || []).length === 0 && <p className="muted">The AI found nothing to learn in this reel.</p>}
            {(card.claims || []).map((cl: Json) => (
              <div key={cl.id} className="claim">
                <div className="row" style={{ alignItems: "flex-start" }}>
                  <span title={KINDS[cl.kind]?.label}>{KINDS[cl.kind]?.emoji || "•"}</span>
                  <div className="grow">
                    <div style={{ fontWeight: 550 }}>{cl.statement}</div>
                    {cl.conditions && <div className="small muted">When: {cl.conditions}</div>}
                    {cl.rationale && <div className="small muted">Why: {cl.rationale}</div>}
                    {(cl.evidence || []).map((e: Json, i: number) => (
                      <div key={i} className="row small mt" style={{ marginTop: 4, alignItems: "flex-start" }}>
                        <span className="nowrap">
                          {MODALITY[e.modality]?.emoji} {MODALITY[e.modality]?.label}
                        </span>
                        {e.t != null && (
                          <button className="ts" onClick={() => seek(e.t, e.media)}>
                            {fmtTime(e.t)}
                          </button>
                        )}
                        {e.slide != null && e.t == null && (
                          <button className="ts" onClick={() => seek(null, e.slide, e.slide)}>
                            slide {e.slide}
                          </button>
                        )}
                        {e.quote && <span className="muted">“{e.quote}”</span>}
                      </div>
                    ))}
                    {cl.code && <pre className="code mt">{cl.code}</pre>}
                  </div>
                </div>
              </div>
            ))}
          </div>
          {(card.code_snippets || []).length > 0 && (
            <>
              <div className="section-title">Code shown</div>
              {card.code_snippets.map((sn: Json, i: number) => (
                <div key={i} className="mt">
                  <div className="small muted row">
                    {sn.description || sn.language}
                    {sn.t != null && (
                      <button className="ts" onClick={() => seek(sn.t)}>
                        {fmtTime(sn.t)}
                      </button>
                    )}
                  </div>
                  <pre className="code">{sn.code}</pre>
                </div>
              ))}
            </>
          )}
          {(card.tools_mentioned || []).length > 0 && (
            <>
              <div className="section-title">Tools mentioned</div>
              <ul>
                {card.tools_mentioned.map((t: Json, i: number) => (
                  <li key={i}>
                    <b>{t.name}</b>
                    {t.context ? ` · ${t.context}` : ""}
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      ) : (
        <p className="muted mt">Not analysed by the AI yet.</p>
      )}

      {segments.length > 0 && (
        <>
          <div className="section-title">
            What's said {ex?.transcript?.language ? `(${ex.transcript.language})` : ""}
          </div>
          <div>
            {segments.map((s, i) => (
              <div key={i} className="transcript-line">
                <button className="ts" onClick={() => seek(s.start, s.media)}>
                  {multiVideo ? `${s.media}·` : ""}
                  {fmtTime(s.start)}
                </button>
                <span>{s.text}</span>
              </div>
            ))}
          </div>
        </>
      )}

      {ocr.length > 0 && (
        <>
          <div className="section-title">On-screen text</div>
          {ocr.map((f, i) => (
            <div key={i} className="transcript-line">
              <button className="ts" onClick={() => seek(f.t, f.media, f.slide)}>
                {f.t != null ? fmtTime(f.t) : `#${f.slide ?? ""}`}
              </button>
              <span style={{ whiteSpace: "pre-wrap" }}>{f.ocr}</span>
            </div>
          ))}
        </>
      )}

      {item.caption && (
        <>
          <div className="section-title">Caption</div>
          <p style={{ whiteSpace: "pre-wrap" }}>{item.caption}</p>
        </>
      )}

      {(ex?.warnings || []).length > 0 && (
        <>
          <div className="section-title">Notes from reading it</div>
          <ul className="small muted">
            {ex!.warnings.map((w: string, i: number) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </>
      )}

      {card?.model && (
        <p className="small muted mt-lg">
          Analysed by {card.model}
          {card.inputs ? ` from ${plural(card.inputs.frames || 0, "frame")}, ${plural(card.inputs.transcript_segments || 0, "transcript line")}` : ""}.
        </p>
      )}
    </Drawer>
  );
}

function MediaViewer({ cid, media, target }: { cid: string; media: { num: number; kind: string; path: string }[]; target: SeekTarget | null }) {
  const [current, setCurrent] = useState(media[0]?.num ?? 1);
  const videoRef = useRef<HTMLVideoElement>(null);
  const pending = useRef<number | null>(null);
  const m = media.find((x) => x.num === current) || media[0];

  useEffect(() => {
    if (!target) return;
    let num = current;
    if (target.slide != null && media.some((x) => x.num === target.slide)) num = target.slide;
    else if (target.media != null && media.some((x) => x.num === target.media)) num = target.media;
    else if (target.t != null && m?.kind !== "video") num = media.find((x) => x.kind === "video")?.num ?? num;
    const sameMedia = num === current;
    if (num !== current) setCurrent(num);
    if (target.t != null) {
      const v = videoRef.current;
      if (sameMedia && v && v.readyState >= 1) {
        v.currentTime = Math.max(0, target.t - 0.3);
        v.play().catch(() => undefined);
      } else pending.current = target.t;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target]);

  if (!m) return null;
  return (
    <div className="mt">
      <div className="media-box">
        {m.kind === "video" ? (
          <video
            key={m.path}
            ref={videoRef}
            src={fileUrl(cid, m.path)}
            controls
            preload="metadata"
            onLoadedMetadata={(e) => {
              if (pending.current != null) {
                e.currentTarget.currentTime = Math.max(0, pending.current - 0.3);
                e.currentTarget.play().catch(() => undefined);
                pending.current = null;
              }
            }}
          />
        ) : (
          <img src={fileUrl(cid, m.path)} alt="" />
        )}
      </div>
      {media.length > 1 && (
        <div className="frames mt">
          {media.map((x) => (
            <div key={x.num} className={classes("frame", x.num === current && "on")} onClick={() => setCurrent(x.num)}>
              {x.kind === "video" ? (
                <div className="frame-video">
                  <Film size={20} />
                </div>
              ) : (
                <img src={fileUrl(cid, x.path)} alt="" loading="lazy" />
              )}
              <span>{x.num}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
