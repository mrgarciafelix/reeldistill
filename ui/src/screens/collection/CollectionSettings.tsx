import { FolderOpen, Instagram, Pencil, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, type CollectionSummary } from "../../api";
import { Button, Callout, Field, Modal, Spinner } from "../../components/ui";
import { desktop } from "../../desktop";
import { bumpVersion, toast, useStore } from "../../store";
import { go } from "../../util";
import { sourceLabel } from "../Home";
import { startRun } from "./Run";

interface Spec {
  key: string;
  label: string;
  type: "text" | "language" | "bool" | "number" | "select";
  group: string;
  help: string;
  redo: string;
  options?: any[];
  min?: number;
  max?: number;
}

const REDO_RANK: Record<string, number> = { none: 0, render: 1, synthesize: 2, retaxonomy: 3, extract: 4, understand: 5 };

export default function CollectionSettings({ c, onChanged }: { c: CollectionSummary; onChanged: () => void }) {
  const [schema, setSchema] = useState<Spec[] | null>(null);
  const [values, setValues] = useState<Record<string, any>>({});
  const [redo, setRedo] = useState<Record<string, string>>({});
  const [pending, setPending] = useState<string>("none");
  const [busy, setBusy] = useState(false);
  const [editSource, setEditSource] = useState(false);
  const [remove, setRemove] = useState(false);

  useEffect(() => {
    api
      .get(`/api/collections/${c.id}/settings`)
      .then((r) => {
        setSchema(r.schema);
        setValues(r.values);
        setRedo(r.redo);
      })
      .catch((e) => toast(e.message, "error"));
  }, [c.id]);

  const save = async (spec: Spec, value: any) => {
    setValues((v) => ({ ...v, [spec.key]: value }));
    try {
      const r = await api.put(`/api/collections/${c.id}/settings`, { changes: { [spec.key]: value } });
      setValues(r.values);
      if (c.handbook || c.counts.items > 0) setPending((p) => ((REDO_RANK[spec.redo] || 0) > (REDO_RANK[p] || 0) ? spec.redo : p));
      if (spec.key === "collection.name" || spec.key === "collection.output_language") onChanged();
    } catch (e: any) {
      toast(e.message, "error");
    }
  };

  const applyNow = async () => {
    setBusy(true);
    try {
      if (pending === "render") {
        await api.post(`/api/collections/${c.id}/render`);
        toast("The handbook files were rewritten.", "success");
        bumpVersion();
      } else if (pending === "synthesize" || pending === "retaxonomy") {
        const job = await startRun(c.id, { mode: "stage", stage: "synthesize", retaxonomy: pending === "retaxonomy" });
        if (job) go(`c/${c.id}/run`);
      } else {
        const job = await startRun(c.id, { mode: "process" });
        if (job) go(`c/${c.id}/run`);
      }
      setPending("none");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
    }
  };

  if (!schema)
    return (
      <div className="row muted">
        <Spinner /> Loading…
      </div>
    );

  const groups = [...new Set(schema.map((s) => s.group))];

  return (
    <div className="col gap-lg" style={{ maxWidth: 760 }}>
      {pending !== "none" && (
        <Callout
          tone={pending === "extract" || pending === "understand" ? "warn" : "info"}
          title="Saved. Apply the changes to the handbook?"
          actions={
            <>
              <Button size="sm" kind="primary" busy={busy} onClick={applyNow}>
                {pending === "render" ? "Rewrite the handbook" : pending === "extract" || pending === "understand" ? "Run again now" : "Rebuild the handbook"}
              </Button>
              <Button size="sm" kind="ghost" onClick={() => setPending("none")}>
                Later
              </Button>
            </>
          }
        >
          {redo[pending]}
        </Callout>
      )}

      <div className="card">
        <h3>Where the reels come from</h3>
        <div className="row between mt wrap">
          <div className="coll-source" style={{ margin: 0 }}>
            {sourceLabel(c)}
          </div>
          <Button size="sm" icon={<Pencil size={14} />} onClick={() => setEditSource(true)}>
            Change
          </Button>
        </div>
        {c.source?.kind === "instagram" && (
          <p className="small muted mt" style={{ wordBreak: "break-all" }}>
            {c.source.value}
          </p>
        )}
        <div className="row mt">
          <Button size="sm" kind="ghost" icon={<FolderOpen size={14} />} onClick={() => api.post(`/api/collections/${c.id}/open`, { target: "folder" }).catch((e) => toast(e.message, "error"))}>
            Open the collection's folder
          </Button>
        </div>
      </div>

      {groups.map((g) => (
        <div className="card" key={g}>
          <h3>{g}</h3>
          <div className="col mt">
            {schema
              .filter((s) => s.group === g)
              .map((s) => (
                <SettingField key={s.key} spec={s} value={values[s.key]} onSave={(v) => save(s, v)} />
              ))}
          </div>
        </div>
      ))}

      <div className="card danger-zone">
        <h3>Remove</h3>
        <p className="small muted mt">Removing it from the app keeps every file. Deleting also removes the downloaded reels and the handbook.</p>
        <div className="row mt">
          <Button kind="danger" icon={<Trash2 size={15} />} onClick={() => setRemove(true)}>
            Remove or delete…
          </Button>
        </div>
      </div>

      {editSource && (
        <SourceModal
          c={c}
          onClose={() => setEditSource(false)}
          onSaved={() => {
            setEditSource(false);
            onChanged();
          }}
        />
      )}
      {remove && <RemoveModal c={c} onClose={() => setRemove(false)} />}
    </div>
  );
}

function SettingField({ spec, value, onSave }: { spec: Spec; value: any; onSave: (v: any) => void }) {
  const [draft, setDraft] = useState<any>(value);
  const timer = useRef<number | undefined>();
  useEffect(() => setDraft(value), [value]);

  const commitLater = (v: any) => {
    setDraft(v);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      if (v !== value && v !== "" && v !== null) onSave(v);
    }, 700);
  };

  if (spec.type === "bool")
    return (
      <label className="check">
        <input type="checkbox" checked={!!value} onChange={(e) => onSave(e.target.checked)} />
        <span>
          <span style={{ fontWeight: 550 }}>{spec.label}</span>
          <span className="field-help" style={{ display: "block" }}>
            {spec.help}
          </span>
        </span>
      </label>
    );

  if (spec.type === "select")
    return (
      <Field label={spec.label} help={spec.help}>
        <select value={String(value ?? "")} onChange={(e) => onSave(e.target.value)}>
          {(spec.options || []).map((o: any) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      </Field>
    );

  if (spec.type === "language")
    return (
      <Field label={spec.label} help={spec.help}>
        <select value={String(value ?? "")} onChange={(e) => onSave(e.target.value)}>
          {[...(spec.options || []), ...((spec.options || []).includes(value) || !value ? [] : [value])].map((o: string) => (
            <option key={o} value={o}>
              {o}
            </option>
          ))}
        </select>
      </Field>
    );

  if (spec.type === "number")
    return (
      <Field label={spec.label} help={spec.help}>
        <input
          type="number"
          min={spec.min}
          max={spec.max}
          value={draft ?? ""}
          onChange={(e) => commitLater(e.target.value === "" ? "" : Number(e.target.value))}
          style={{ maxWidth: 120 }}
        />
      </Field>
    );

  return (
    <Field label={spec.label} help={spec.help}>
      <input type="text" value={draft ?? ""} onChange={(e) => commitLater(e.target.value)} />
    </Field>
  );
}

function SourceModal({ c, onClose, onSaved }: { c: CollectionSummary; onClose: () => void; onSaved: () => void }) {
  const setup = useStore((s) => s.setup)!;
  const [kind, setKind] = useState<"instagram" | "folder">(c.source?.kind === "folder" ? "folder" : "instagram");
  const [url, setUrl] = useState(c.source?.kind === "instagram" ? c.source.value : "");
  const [folder, setFolder] = useState(c.source?.kind === "folder" ? c.source.value : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const pick = async () => {
    if (!desktop) return;
    const res = await desktop.instagramPickCollection({ username: setup.instagram.username });
    if (res.ok && res.url) setUrl(res.url);
    else if (res.error) setError(res.error);
  };

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await api.patch(`/api/collections/${c.id}`, { source: kind === "instagram" ? { kind, value: url } : { kind, value: folder } });
      toast("Source updated.", "success");
      onSaved();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title="Where the reels come from"
      onClose={onClose}
      footer={
        <>
          <Button kind="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button kind="primary" busy={busy} onClick={save} disabled={kind === "instagram" ? !url : !folder}>
            Save
          </Button>
        </>
      }
    >
      <div className="chips">
        <button className={`chip ${kind === "instagram" ? "on" : ""}`} onClick={() => setKind("instagram")}>
          <Instagram size={14} /> Instagram collection
        </button>
        <button className={`chip ${kind === "folder" ? "on" : ""}`} onClick={() => setKind("folder")}>
          <FolderOpen size={14} /> Folder of videos
        </button>
      </div>
      <div className="mt">
        {kind === "instagram" ? (
          <>
            {desktop && (
              <Button icon={<Instagram size={16} />} onClick={pick}>
                Pick a collection on Instagram
              </Button>
            )}
            <Field label="Collection link" help="instagram.com/you/saved/collection-name/1234567890/" error={error}>
              <input type="text" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://www.instagram.com/…/saved/…/…/" />
            </Field>
          </>
        ) : (
          <Field label="Folder" error={error}>
            <div className="input-row">
              <input type="text" value={folder} onChange={(e) => setFolder(e.target.value)} />
              {desktop && (
                <Button
                  onClick={async () => {
                    const p = await desktop!.pickFolder({ title: "Choose the folder with your videos" });
                    if (p) setFolder(p);
                  }}
                >
                  Browse…
                </Button>
              )}
            </div>
          </Field>
        )}
        <p className="small muted mt">Reels already downloaded stay in the collection. The next run adds what's new from the new source.</p>
      </div>
    </Modal>
  );
}

function RemoveModal({ c, onClose }: { c: CollectionSummary; onClose: () => void }) {
  const [busy, setBusy] = useState("");
  const remove = async (deleteFiles: boolean) => {
    setBusy(deleteFiles ? "delete" : "remove");
    try {
      await api.del(`/api/collections/${c.id}?delete_files=${deleteFiles ? "true" : "false"}`);
      toast(deleteFiles ? `Deleted ${c.name}.` : `Removed ${c.name} from the app. The files are still in ${c.path}.`, "success", 7000);
      bumpVersion();
      go("");
    } catch (e: any) {
      toast(e.message, "error");
      setBusy("");
    }
  };
  return (
    <Modal title={`Remove ${c.name}?`} onClose={onClose}>
      <p>Choose what happens to the files in {c.path}.</p>
      <div className="col mt-lg">
        <Button busy={busy === "remove"} disabled={!!busy} onClick={() => remove(false)}>
          Remove from the app, keep the files
        </Button>
        <Button kind="danger" busy={busy === "delete"} disabled={!!busy} onClick={() => remove(true)}>
          Delete everything: reels, handbook and reviews
        </Button>
      </div>
      <p className="small muted mt">Deleting can't be undone.</p>
    </Modal>
  );
}
