import {
  AlertTriangle,
  BookOpen,
  Code2,
  ExternalLink,
  FileText,
  FolderOpen,
  Play,
  Scale,
  Search,
  Users,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, type CollectionSummary, type Handbook, type Point } from "../../api";
import { Badge, Button, Callout, Drawer, Empty, Spinner } from "../../components/ui";
import { desktop, openExternal } from "../../desktop";
import { toast } from "../../store";
import { ago, classes, FLAGS, fmtTime, go, KIND_ORDER, KINDS, MODALITY, plural, STATUS, STATUS_ORDER } from "../../util";
import { ReelDrawer } from "./Reels";
import { isDemoted, kindLabel, useHandbook, Verdict, voicesLabel } from "./shared";

type View = "chapters" | "disagreements" | "myths" | "unverified" | "creators";

export async function openOutput(cid: string, target: "markdown" | "json" | "folder") {
  try {
    await api.post(`/api/collections/${cid}/open`, { target });
  } catch (e: any) {
    toast(e.message, "error");
  }
}

export default function HandbookTab({ c }: { c: CollectionSummary }) {
  const { hb, missing, error, loading, reload } = useHandbook(c.id);
  const [view, setView] = useState<View>("chapters");
  const [q, setQ] = useState("");
  const [statuses, setStatuses] = useState<string[]>([]);
  const [kinds, setKinds] = useState<string[]>([]);
  const [openPoint, setOpenPoint] = useState<string | null>(null);
  const [reel, setReel] = useState<{ iid: string; t?: number | null } | null>(null);
  const mainRef = useRef<HTMLDivElement>(null);

  const matches = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (p: Point) => {
      if (statuses.length && !statuses.includes(p.verification?.status || "unverified")) return false;
      if (kinds.length && !kinds.includes(p.kind)) return false;
      if (!needle) return true;
      return [p.statement, p.conditions, p.rationale, p.nuance, ...(p.authors || [])].some((s) => (s || "").toLowerCase().includes(needle));
    };
  }, [q, statuses, kinds]);

  if (loading && !hb)
    return (
      <div className="row muted">
        <Spinner /> Loading the handbook…
      </div>
    );
  if (missing || !hb)
    return (
      <div className="card">
        <Empty icon={<BookOpen size={30} />} title="No handbook yet">
          <p className="muted">{error || "Run the collection and the handbook appears here."}</p>
          <Button kind="primary" icon={<Play size={16} />} onClick={() => go(`c/${c.id}/run`)}>
            Go to Run
          </Button>
        </Empty>
      </div>
    );

  const points = hb.points;
  const all = Object.values(points);
  const myths = all.filter(isDemoted);
  const unverified = all.filter((p) => (p.verification?.status || "unverified") === "unverified" && (p.authors?.length || p.voices || 1) <= 1);
  const filtering = q.trim() !== "" || statuses.length > 0 || kinds.length > 0;
  const st = hb.stats || {};

  const jump = (target: View, anchor?: string) => {
    setView(target);
    window.setTimeout(() => {
      if (anchor) document.getElementById(anchor)?.scrollIntoView({ behavior: "smooth", block: "start" });
      else mainRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 30);
  };

  const toggle = (list: string[], set: (v: string[]) => void, v: string) => set(list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

  return (
    <div className="hb">
      <nav className="hb-toc">
        <button className={classes(view === "chapters" && "on")} onClick={() => jump("chapters", "hb-overview")}>
          <span>Overview</span>
        </button>
        {hb.sections.map((s) => {
          const n = s.points.filter((pid) => points[pid] && matches(points[pid])).length;
          return (
            <button key={s.id} onClick={() => jump("chapters", `sec-${s.id}`)} className={classes(filtering && n === 0 && "dim")}>
              <span className="truncate">{s.title}</span>
              <span className="count">{n}</span>
            </button>
          );
        })}
        <div className="toc-sep" />
        <button className={classes(view === "disagreements" && "on")} onClick={() => jump("disagreements")}>
          <span>Disagreements</span>
          <span className="count">{hb.contradictions.length}</span>
        </button>
        <button className={classes(view === "myths" && "on")} onClick={() => jump("myths")}>
          <span>Myths & mistakes</span>
          <span className="count">{myths.length}</span>
        </button>
        <button className={classes(view === "unverified" && "on")} onClick={() => jump("unverified")}>
          <span>Unverified</span>
          <span className="count">{unverified.length}</span>
        </button>
        <button className={classes(view === "creators" && "on")} onClick={() => jump("creators")}>
          <span>Creators</span>
          <span className="count">{hb.creators.length}</span>
        </button>
      </nav>

      <div ref={mainRef} style={{ minWidth: 0 }}>
        <div className="row between wrap" style={{ alignItems: "flex-start" }}>
          <div>
            <h1 style={{ fontSize: 24 }}>{hb.collection}</h1>
            <p className="small muted">
              {plural(st.points || all.length, "point")} from {plural(st.items_understood || st.items || 0, "reel")} by{" "}
              {plural(st.authors || hb.creators.length, "creator")}
              {st.merged_duplicates ? ` · ${st.merged_duplicates} repeats merged` : ""} · updated {ago(hb.generated_at)} · {hb.model}
            </p>
          </div>
          <div className="row">
            <Button size="sm" icon={<FileText size={14} />} onClick={() => openOutput(c.id, "markdown")} title="Opens the Markdown file in your default app">
              Open as document
            </Button>
            <Button
              size="sm"
              kind="ghost"
              icon={<FolderOpen size={14} />}
              onClick={() => (desktop && hb.outputs?.markdown ? desktop.showItemInFolder(hb.outputs.markdown) : openOutput(c.id, "folder"))}
            >
              Show file
            </Button>
          </div>
        </div>

        <div className="filters mt">
          <div className="search">
            <Search size={15} />
            <input type="search" placeholder="Search the handbook…" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          <div className="chips">
            {STATUS_ORDER.map((s) => (
              <button key={s} className={classes("chip", statuses.includes(s) && "on")} onClick={() => toggle(statuses, setStatuses, s)} title={STATUS[s].help}>
                {STATUS[s].emoji} {STATUS[s].label}
              </button>
            ))}
          </div>
          <div className="chips">
            {KIND_ORDER.map((k) => (
              <button key={k} className={classes("chip", kinds.includes(k) && "on")} onClick={() => toggle(kinds, setKinds, k)}>
                {KINDS[k].emoji} {KINDS[k].label}
              </button>
            ))}
            {filtering && (
              <button
                className="link-btn small"
                onClick={() => {
                  setQ("");
                  setStatuses([]);
                  setKinds([]);
                }}
              >
                Clear filters
              </button>
            )}
          </div>
        </div>

        {view === "chapters" && (
          <>
            {!filtering && <Overview hb={hb} />}
            {hb.sections.map((s) => {
              const ps = s.points.map((pid) => points[pid]).filter((p) => p && matches(p));
              if (filtering && ps.length === 0) return null;
              return (
                <section key={s.id} id={`sec-${s.id}`} className="hb-section">
                  <h2>{s.title}</h2>
                  {(s.summary || s.description) && <p className="muted">{s.summary || s.description}</p>}
                  {KIND_ORDER.map((k) => {
                    const group = ps.filter((p) => p.kind === k);
                    if (!group.length) return null;
                    return (
                      <div key={k}>
                        <div className="hb-kind">{kindLabel(k)}</div>
                        {group.map((p) => (
                          <PointRow key={p.id} p={p} reviewed={!!hb.reviews[p.id]} onOpen={() => setOpenPoint(p.id)} />
                        ))}
                      </div>
                    );
                  })}
                </section>
              );
            })}
            {filtering && hb.sections.every((s) => !s.points.some((pid) => points[pid] && matches(points[pid]))) && <p className="muted">No points match.</p>}
          </>
        )}

        {view === "disagreements" && (
          <section className="hb-section">
            <h2>Where creators disagree</h2>
            <p className="muted">Pairs of points that contradict each other, with what the fact-check found.</p>
            {hb.contradictions.length === 0 && <p className="muted mt">No contradictions found.</p>}
            {hb.contradictions.map((x, i) => (
              <div key={i} className="card mt">
                <div className="row" style={{ gap: 8 }}>
                  <Scale size={16} className="icon-muted" />
                  <span className="small muted">{x.explanation}</span>
                </div>
                <div className="grid grid-2 mt">
                  {[x.a, x.b].map((pid) =>
                    points[pid] ? <PointRow key={pid} p={points[pid]} reviewed={!!hb.reviews[pid]} onOpen={() => setOpenPoint(pid)} /> : null,
                  )}
                </div>
              </div>
            ))}
          </section>
        )}

        {view === "myths" && (
          <section className="hb-section">
            <h2>Myths & mistakes</h2>
            <p className="muted">Points the fact-check found incorrect or outdated, with the correction.</p>
            {myths.length === 0 && <p className="muted mt">None found.</p>}
            <div className="mt">
              {myths.filter(matches).map((p) => (
                <PointRow key={p.id} p={p} reviewed={!!hb.reviews[p.id]} onOpen={() => setOpenPoint(p.id)} />
              ))}
            </div>
          </section>
        )}

        {view === "unverified" && (
          <section className="hb-section">
            <h2>Unverified, single source</h2>
            <p className="muted">Only one creator said these, and the fact-check couldn't confirm them. Treat them as leads, not facts.</p>
            {unverified.length === 0 && <p className="muted mt">None.</p>}
            <div className="mt">
              {unverified.filter(matches).map((p) => (
                <PointRow key={p.id} p={p} reviewed={!!hb.reviews[p.id]} onOpen={() => setOpenPoint(p.id)} />
              ))}
            </div>
          </section>
        )}

        {view === "creators" && <Creators hb={hb} />}
      </div>

      {openPoint && points[openPoint] && (
        <PointDrawer
          cid={c.id}
          hb={hb}
          p={points[openPoint]}
          onClose={() => setOpenPoint(null)}
          onOpenPoint={setOpenPoint}
          onWatch={(iid, t) => setReel({ iid, t })}
          onReviewed={reload}
        />
      )}
      {reel && <ReelDrawer cid={c.id} iid={reel.iid} at={reel.t} onClose={() => setReel(null)} />}
    </div>
  );
}

function Overview({ hb }: { hb: Handbook }) {
  const o = hb.overview || { tldr: [], themes: "", cautions: [] };
  if (!o.tldr?.length && !o.themes && !o.cautions?.length) return null;
  return (
    <section id="hb-overview" className="hb-section">
      <div className="card">
        {o.tldr?.length > 0 && (
          <>
            <h3>In short</h3>
            <ul className="tldr mt">
              {o.tldr.map((t, i) => (
                <li key={i}>{t}</li>
              ))}
            </ul>
          </>
        )}
        {o.themes && <p className="mt">{o.themes}</p>}
        {o.cautions?.length > 0 && (
          <>
            <h3 className="mt-lg row" style={{ gap: 6 }}>
              <AlertTriangle size={16} style={{ color: "var(--warn)" }} /> Watch out
            </h3>
            <ul className="tldr mt">
              {o.cautions.map((t, i) => (
                <li key={i}>{t}</li>
              ))}
            </ul>
          </>
        )}
      </div>
    </section>
  );
}

export function PointRow({ p, reviewed, onOpen }: { p: Point; reviewed?: boolean; onOpen: () => void }) {
  const v = p.verification;
  return (
    <div className="point" onClick={onOpen}>
      <span className="point-emoji" title={KINDS[p.kind]?.label}>
        {KINDS[p.kind]?.emoji || "•"}
      </span>
      <div className="grow" style={{ minWidth: 0 }}>
        <div className={classes("point-statement", isDemoted(p) && "strike")}>{p.statement}</div>
        {p.conditions && <div className="small muted">When: {p.conditions}</div>}
        {isDemoted(p) && v?.correction && <div className="small correction">→ {v.correction}</div>}
        <div className="point-meta">
          <Verdict v={v} compact />
          <span>· {voicesLabel(p)}</span>
          {p.flags
            .filter((f) => f !== "single_source")
            .map((f) => (
              <Badge key={f} tone="warn">
                {FLAGS[f] || f}
              </Badge>
            ))}
          {p.code?.length > 0 && (
            <span className="row" style={{ gap: 3 }}>
              <Code2 size={13} /> code
            </span>
          )}
          {reviewed && <Badge tone="accent">Reviewed</Badge>}
        </div>
      </div>
    </div>
  );
}

const REVIEW_KEYS = ["verified", "context_dependent", "opinion", "unverified", "outdated", "disputed"];

function PointDrawer({
  cid,
  hb,
  p,
  onClose,
  onOpenPoint,
  onWatch,
  onReviewed,
}: {
  cid: string;
  hb: Handbook;
  p: Point;
  onClose: () => void;
  onOpenPoint: (pid: string) => void;
  onWatch: (iid: string, t?: number | null) => void;
  onReviewed: () => void;
}) {
  const v = p.verification || ({} as Point["verification"]);
  const review = hb.reviews[p.id];
  const section = hb.sections.find((s) => s.id === p.section);
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState(review?.note || "");

  useEffect(() => setNote(review?.note || ""), [p.id, review?.note]);

  const saveReview = async (status: string | null) => {
    setBusy(status || "clear");
    try {
      if (status === null) await api.del(`/api/collections/${cid}/reviews/${p.id}`);
      else await api.put(`/api/collections/${cid}/reviews/${p.id}`, { status, note, correction: review?.correction || "" });
      await api.post(`/api/collections/${cid}/render`).catch(() => undefined);
      onReviewed();
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy("");
    }
  };

  const byItem = new Map<string, typeof p.evidence>();
  for (const e of p.evidence || []) {
    if (!byItem.has(e.item)) byItem.set(e.item, []);
    byItem.get(e.item)!.push(e);
  }
  const itemInfo = new Map(hb.items.map((it) => [it.id, it]));
  const refs = (v.references || []).filter(Boolean);

  return (
    <Drawer onClose={onClose} width={720}>
      <div className="small muted" style={{ paddingRight: 36 }}>
        {section?.title} · {kindLabel(p.kind)}
      </div>
      <h2 className={classes("mt", isDemoted(p) && "strike")} style={{ lineHeight: 1.35 }}>
        {p.statement}
      </h2>
      {p.conditions && (
        <p className="mt">
          <b>When:</b> {p.conditions}
        </p>
      )}
      {p.rationale && (
        <p className="mt">
          <b>Why:</b> {p.rationale}
        </p>
      )}
      {p.nuance && <p className="mt muted">{p.nuance}</p>}

      <div className="section-title">Fact-check</div>
      <div className="card factcheck">
        <div className="row between wrap">
          <Verdict v={v} />
          {v.confidence != null && v.method !== "human" && <span className="small muted">Confidence {Math.round((v.confidence || 0) * 100)}%</span>}
        </div>
        {v.rationale && <p className="mt">{v.rationale}</p>}
        {v.correction && (
          <p className="mt correction">
            <b>Correction:</b> {v.correction}
          </p>
        )}
        {refs.length > 0 && (
          <div className="mt small">
            <b>References</b>
            <ul>
              {refs.map((r, i) => (
                <li key={i}>
                  {/^https?:\/\//.test(r) ? (
                    <button className="link-btn" onClick={() => openExternal(r)}>
                      {r}
                    </button>
                  ) : (
                    r
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
        {(v.searched || []).length > 0 && (
          <div className="mt small">
            <b>Pages the search found</b>
            <ul>
              {v.searched!.map((s, i) => (
                <li key={i}>
                  <button className="link-btn" onClick={() => openExternal(s.uri)}>
                    {s.title || s.uri}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        <p className="small muted mt">
          {v.method === "human" ? "You reviewed this point." : `${v.model ? `Checked by ${v.model}` : "Checked"}${v.checked_on ? ` on ${v.checked_on}` : ""}. AI fact-checks can be wrong: review anything important.`}
        </p>
        {review && p.ai_verification && (
          <div className="mt small">
            <span className="muted">Before your review, the AI said: </span>
            <Verdict v={p.ai_verification} compact />
            {p.ai_verification.rationale && <div className="muted mt">{p.ai_verification.rationale}</div>}
          </div>
        )}
      </div>

      <div className="section-title">Your review</div>
      <div className="status-buttons compact">
        {REVIEW_KEYS.map((s) => (
          <button key={s} className={classes("status-btn", review?.status === s && "selected")} disabled={!!busy} onClick={() => saveReview(s)}>
            {STATUS[s].emoji} {STATUS[s].label}
          </button>
        ))}
      </div>
      <textarea className="mt" rows={2} placeholder="A note (optional): why, or what's right instead" value={note} onChange={(e) => setNote(e.target.value)} />
      <div className="row mt">
        {review && (
          <>
            <Button size="sm" busy={busy === review.status} onClick={() => saveReview(review.status || "verified")}>
              Save note
            </Button>
            <Button size="sm" kind="ghost" busy={busy === "clear"} onClick={() => saveReview(null)}>
              Clear my review
            </Button>
          </>
        )}
        <button className="link-btn small" onClick={() => go(`c/${cid}/review`)}>
          Review points one by one →
        </button>
      </div>

      {p.flags.length > 0 && (
        <>
          <div className="section-title">Worth knowing</div>
          <ul className="small">
            {p.flags.map((f) => (
              <li key={f}>
                <b>{FLAGS[f] || f}</b>
                {f === "single_source" && ": only one creator said this."}
                {f === "promotional_sources" && ": it comes mostly from reels that promote something."}
                {f === "overgeneralized" && ": stated as always or never, which is rarely true."}
                {f === "contested" && ": other points in this collection disagree."}
              </li>
            ))}
          </ul>
        </>
      )}

      {p.contradicts?.length > 0 && (
        <>
          <div className="section-title">Disagrees with</div>
          {p.contradicts.map((x) =>
            hb.points[x.point] ? (
              <div key={x.point} className="mt">
                <PointRow p={hb.points[x.point]} reviewed={!!hb.reviews[x.point]} onOpen={() => onOpenPoint(x.point)} />
                {x.explanation && <div className="small muted">{x.explanation}</div>}
              </div>
            ) : null,
          )}
        </>
      )}

      <div className="section-title">Sources · {voicesLabel(p)}</div>
      {[...byItem.entries()].map(([iid, evs]) => {
        const info = itemInfo.get(iid);
        const first = evs[0];
        return (
          <div key={iid} className="source-row">
            <div className="grow" style={{ minWidth: 0 }}>
              <div className="row" style={{ gap: 6 }}>
                <b>@{first.author || info?.author || "unknown"}</b>
                {info?.promo && <Badge tone="warn">Promo</Badge>}
              </div>
              {evs.map((e, i) => (
                <div key={i} className="row small" style={{ alignItems: "flex-start", marginTop: 3 }}>
                  <span className="nowrap">
                    {MODALITY[e.modality]?.emoji} {MODALITY[e.modality]?.label}
                  </span>
                  {e.t != null && (
                    <button className="ts" onClick={() => onWatch(iid, e.t)}>
                      {fmtTime(e.t)}
                    </button>
                  )}
                  {e.quote && <span className="muted">“{e.quote}”</span>}
                </div>
              ))}
            </div>
            <div className="row" style={{ gap: 4 }}>
              <Button size="sm" kind="ghost" icon={<Play size={14} />} onClick={() => onWatch(iid, first.t)}>
                Watch
              </Button>
              {first.url && (
                <button className="icon-btn" title="Open on Instagram" onClick={() => openExternal(first.url)}>
                  <ExternalLink size={15} />
                </button>
              )}
            </div>
          </div>
        );
      })}

      {p.code?.length > 0 && (
        <>
          <div className="section-title">Code</div>
          {p.code.map((sn, i) => (
            <pre key={i} className="code mt">
              {sn.code}
            </pre>
          ))}
        </>
      )}

      {p.phrasings?.length > 1 && (
        <>
          <div className="section-title">How creators put it</div>
          <ul className="small">
            {p.phrasings.map((ph, i) => (
              <li key={i}>“{ph.statement}”</li>
            ))}
          </ul>
        </>
      )}
    </Drawer>
  );
}

function Creators({ hb }: { hb: Handbook }) {
  const pct = (x: number) => `${Math.round((x || 0) * 100)}%`;
  return (
    <section className="hb-section">
      <h2 className="row" style={{ gap: 8 }}>
        <Users size={20} /> Creators
      </h2>
      <p className="muted">How each creator's points held up in the fact-check. Small numbers mean little: one reel is not a track record.</p>
      <div className="card mt" style={{ padding: 0, overflowX: "auto" }}>
        <table className="table">
          <thead>
            <tr>
              <th>Creator</th>
              <th className="num">Reels</th>
              <th className="num">Points</th>
              <th className="num" title="Share of their points the fact-check verified">Verified</th>
              <th className="num" title="Share of their points found incorrect or outdated">Wrong</th>
              <th className="num" title="Reels that promote something">Promo</th>
              <th className="num" title="Share of points stated as always/never">Absolute</th>
              <th className="num" title="Share of reels that show evidence (a demo, a source)">Shows evidence</th>
            </tr>
          </thead>
          <tbody>
            {hb.creators.map((cr) => (
              <tr key={cr.author}>
                <td>@{cr.author}</td>
                <td className="num">{cr.items}</td>
                <td className="num">{cr.points}</td>
                <td className="num">{pct(cr.verified_share)}</td>
                <td className="num" style={cr.wrong_share > 0.2 ? { color: "var(--bad)", fontWeight: 600 } : undefined}>
                  {pct(cr.wrong_share)}
                </td>
                <td className="num">{cr.promo_items}</td>
                <td className="num">{pct(cr.absolutist_share)}</td>
                <td className="num">{pct(cr.evidence_share)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {hb.reposts?.length > 0 && (
        <div className="mt">
          <Callout tone="info" title={`${plural(hb.reposts.length, "repost")} found`}>
            Reels that are copies of another reel count as one voice, so a reposted tip doesn't look more agreed-on than it is.
          </Callout>
        </div>
      )}
    </section>
  );
}
