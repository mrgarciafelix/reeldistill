import { ArrowLeft, ArrowRight, CheckCircle2, ClipboardCheck, Play } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, type CollectionSummary, type Point } from "../../api";
import { Badge, Button, Callout, Empty, Progress, Spinner } from "../../components/ui";
import { toast } from "../../store";
import { classes, FLAGS, fmtTime, go, MODALITY, STATUS } from "../../util";
import { ReelDrawer } from "./Reels";
import { kindLabel, needsLook, reviewPriority, useHandbook, Verdict, voicesLabel } from "./shared";

const ORDER = ["verified", "context_dependent", "opinion", "unverified", "outdated", "disputed"];

export default function ReviewTab({ c }: { c: CollectionSummary }) {
  const { hb, missing, loading, setHb } = useHandbook(c.id);
  const [scope, setScope] = useState<"look" | "all">("look");
  const [index, setIndex] = useState(0);
  const [note, setNote] = useState("");
  const [correction, setCorrection] = useState("");
  const [busy, setBusy] = useState(false);
  const [rendered, setRendered] = useState<"idle" | "pending" | "done">("idle");
  const [reel, setReel] = useState<{ iid: string; t?: number | null } | null>(null);
  const renderTimer = useRef<number | undefined>();
  const [order, setOrder] = useState<{ key: string; ids: string[] } | null>(null);

  // The queue keeps its order while you review, so points don't jump around after a verdict.
  const orderKey = `${scope}|${hb?.generated_at || ""}`;
  useEffect(() => {
    if (!hb || order?.key === orderKey) return;
    const list = Object.values(hb.points).filter((p) => scope === "all" || needsLook(p) || hb.reviews[p.id]);
    list.sort((a, b) => reviewPriority(b) - reviewPriority(a));
    setOrder({ key: orderKey, ids: list.map((p) => p.id) });
  }, [hb, scope, order, orderKey]);
  const queue = useMemo(() => (order && hb ? order.ids.map((id) => hb.points[id]).filter(Boolean) : []), [order, hb]);

  const p: Point | undefined = queue[Math.min(index, Math.max(0, queue.length - 1))];
  const review = p && hb ? hb.reviews[p.id] : undefined;
  const reviewedCount = hb ? queue.filter((x) => hb.reviews[x.id]?.status).length : 0;

  useEffect(() => {
    setNote(review?.note || "");
    setCorrection(review?.correction || "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [p?.id]);

  const scheduleRender = useCallback(() => {
    setRendered("pending");
    window.clearTimeout(renderTimer.current);
    renderTimer.current = window.setTimeout(async () => {
      try {
        await api.post(`/api/collections/${c.id}/render`);
        setRendered("done");
      } catch (e: any) {
        toast(`Couldn't update the handbook files: ${e.message}`, "error");
        setRendered("idle");
      }
    }, 1500);
  }, [c.id]);

  useEffect(() => () => window.clearTimeout(renderTimer.current), []);

  const next = useCallback(() => setIndex((i) => Math.min(i + 1, Math.max(0, queue.length - 1))), [queue.length]);
  const prev = useCallback(() => setIndex((i) => Math.max(0, i - 1)), []);

  const save = useCallback(
    async (status: string, advance = true) => {
      if (!p || !hb) return;
      setBusy(true);
      try {
        const reviews = await api.put<Record<string, any>>(`/api/collections/${c.id}/reviews/${p.id}`, { status, note, correction: status === "disputed" || status === "outdated" ? correction : "" });
        const point = { ...p, verification: { ...p.verification, status, method: "human", confidence: 1, rationale: note || p.verification.rationale } };
        if (!p.ai_verification) point.ai_verification = p.verification;
        setHb({ ...hb, reviews, points: { ...hb.points, [p.id]: point } });
        scheduleRender();
        if (advance) next();
      } catch (e: any) {
        toast(e.message, "error");
      } finally {
        setBusy(false);
      }
    },
    [p, hb, c.id, note, correction, next, scheduleRender, setHb],
  );

  const clear = async () => {
    if (!p || !hb) return;
    setBusy(true);
    try {
      const reviews = await api.del<Record<string, any>>(`/api/collections/${c.id}/reviews/${p.id}`);
      const point = p.ai_verification ? { ...p, verification: p.ai_verification, ai_verification: undefined } : p;
      setHb({ ...hb, reviews, points: { ...hb.points, [p.id]: point } });
      scheduleRender();
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "TEXTAREA" || tag === "INPUT" || tag === "SELECT" || reel) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const n = Number(e.key);
      if (n >= 1 && n <= ORDER.length) {
        e.preventDefault();
        save(ORDER[n - 1]);
      } else if (e.key === "ArrowRight" || e.key === "j") {
        next();
      } else if (e.key === "ArrowLeft" || e.key === "k") {
        prev();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [save, next, prev, reel]);

  if (loading && !hb)
    return (
      <div className="row muted">
        <Spinner /> Loading…
      </div>
    );
  if (missing || !hb)
    return (
      <div className="card">
        <Empty icon={<ClipboardCheck size={30} />} title="Nothing to review yet">
          <p className="muted">Run the collection first. Then you can check the AI's fact-checks here, one point at a time.</p>
          <Button kind="primary" icon={<Play size={16} />} onClick={() => go(`c/${c.id}/run`)}>
            Go to Run
          </Button>
        </Empty>
      </div>
    );

  const total = Object.keys(hb.points).length;

  return (
    <div className="review">
      <div className="row between wrap">
        <div className="chips">
          <button className={classes("chip", scope === "look" && "on")} onClick={() => { setScope("look"); setIndex(0); }}>
            Needs a look
          </button>
          <button className={classes("chip", scope === "all" && "on")} onClick={() => { setScope("all"); setIndex(0); }}>
            All {total} points
          </button>
        </div>
        <span className="small muted">
          {rendered === "pending" ? "Saving to the handbook…" : rendered === "done" ? "Handbook files updated" : ""}
        </span>
      </div>

      {queue.length === 0 || !p ? (
        <div className="card mt">
          <Empty icon={<CheckCircle2 size={30} />} title="Nothing needs a look">
            <p className="muted">Every point was verified by the fact-check. You can still go through all of them.</p>
            <Button onClick={() => setScope("all")}>Review all points</Button>
          </Empty>
        </div>
      ) : (
        <>
          <div className="row mt" style={{ gap: 12 }}>
            <div className="grow">
              <Progress value={(100 * reviewedCount) / queue.length} tone="good" />
            </div>
            <span className="small muted nowrap">
              {reviewedCount} of {queue.length} reviewed
            </span>
          </div>

          <div className="card mt">
            <div className="row between">
              <span className="small muted">
                {index + 1} / {queue.length} · {hb.sections.find((s) => s.id === p.section)?.title} · {kindLabel(p.kind)}
              </span>
              {review?.status && <Badge tone="accent">You said: {STATUS[review.status]?.label}</Badge>}
            </div>
            <div className="review-statement">{p.statement}</div>
            {p.conditions && (
              <p>
                <b>When:</b> {p.conditions}
              </p>
            )}
            {p.rationale && <p className="muted">{p.rationale}</p>}

            <div className="section-title">The AI's fact-check</div>
            <Verdict v={p.ai_verification || p.verification} />
            {(p.ai_verification || p.verification)?.rationale && <p className="mt">{(p.ai_verification || p.verification).rationale}</p>}
            {(p.ai_verification || p.verification)?.correction && (
              <p className="mt correction">
                <b>Correction:</b> {(p.ai_verification || p.verification).correction}
              </p>
            )}
            {p.flags.length > 0 && (
              <div className="row wrap mt" style={{ gap: 6 }}>
                {p.flags.map((f) => (
                  <Badge key={f} tone="warn">
                    {FLAGS[f] || f}
                  </Badge>
                ))}
              </div>
            )}

            <div className="section-title">What the reels say · {voicesLabel(p)}</div>
            {(p.evidence || []).slice(0, 4).map((e, i) => (
              <div key={i} className="row small" style={{ alignItems: "flex-start", marginBottom: 6 }}>
                <b className="nowrap">@{e.author}</b>
                <span className="nowrap">
                  {MODALITY[e.modality]?.emoji} {MODALITY[e.modality]?.label}
                </span>
                <button className="ts" onClick={() => setReel({ iid: e.item, t: e.t })}>
                  {e.t != null ? fmtTime(e.t) : "watch"}
                </button>
                {e.quote && <span className="muted">“{e.quote}”</span>}
              </div>
            ))}
            {(p.evidence || []).length > 4 && <div className="small muted">and {p.evidence.length - 4} more</div>}
          </div>

          <div className="card mt">
            <div className="section-title" style={{ marginTop: 0 }}>
              Your verdict
            </div>
            <div className="status-buttons">
              {ORDER.map((s, i) => (
                <button key={s} className={classes("status-btn", review?.status === s && "selected")} disabled={busy} onClick={() => save(s)} title={STATUS[s].help}>
                  {STATUS[s].emoji} {STATUS[s].label}
                  <kbd>{i + 1}</kbd>
                </button>
              ))}
            </div>
            <textarea className="mt" rows={2} placeholder="A note (optional): why you decided this" value={note} onChange={(e) => setNote(e.target.value)} />
            <textarea
              className="mt"
              rows={2}
              placeholder="What's right instead (shown when you mark it incorrect or outdated)"
              value={correction}
              onChange={(e) => setCorrection(e.target.value)}
            />
            <div className="row between mt">
              <div className="row">
                <Button size="sm" kind="ghost" icon={<ArrowLeft size={15} />} onClick={prev} disabled={index === 0}>
                  Back
                </Button>
                <Button size="sm" kind="ghost" onClick={next} disabled={index >= queue.length - 1}>
                  Skip <ArrowRight size={15} />
                </Button>
                {review && (
                  <Button size="sm" kind="ghost" onClick={clear} disabled={busy}>
                    Clear my verdict
                  </Button>
                )}
              </div>
              <span className="small muted">
                Keys: <kbd>1</kbd>–<kbd>6</kbd> verdict · <kbd>←</kbd> <kbd>→</kbd> move
              </span>
            </div>
          </div>
          {reviewedCount === queue.length && (
            <Callout tone="good" title="All done" actions={<Button size="sm" kind="primary" onClick={() => go(`c/${c.id}/handbook`)}>Open the handbook</Button>}>
              Your verdicts replace the AI's in the handbook and are marked “Reviewed by you”.
            </Callout>
          )}
        </>
      )}
      {reel && <ReelDrawer cid={c.id} iid={reel.iid} at={reel.t} onClose={() => setReel(null)} />}
    </div>
  );
}
