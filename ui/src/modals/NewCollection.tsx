import { FileArchive, FlaskConical, FolderOpen, Instagram, LogIn, MousePointerClick } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type CollectionSummary, type Job } from "../api";
import { Button, Callout, Field, Modal, Spinner } from "../components/ui";
import { desktop } from "../desktop";
import { connectInstagram } from "./Instagram";
import InstagramModal from "./Instagram";
import { useStore } from "../store";
import { classes } from "../util";

type Kind = "instagram" | "folder" | "export" | "samples";

export const LANGUAGES = ["English", "Spanish", "Portuguese", "French", "German", "Italian", "Dutch", "Japanese", "Korean", "Chinese"];

interface Parsed {
  ok: boolean;
  url?: string;
  title?: string;
  username?: string;
}

export default function NewCollection({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (c: CollectionSummary, job?: Job) => void;
}) {
  const setup = useStore((s) => s.setup)!;
  const ig = setup.instagram;
  const [kind, setKind] = useState<Kind>("instagram");
  const [url, setUrl] = useState("");
  const [parsed, setParsed] = useState<Parsed | null>(null);
  const [folder, setFolder] = useState("");
  const [exportPath, setExportPath] = useState("");
  const [exportCollections, setExportCollections] = useState<{ name: string; count: number }[] | null>(null);
  const [exportCollection, setExportCollection] = useState("");
  const [name, setName] = useState("");
  const [nameTouched, setNameTouched] = useState(false);
  const [language, setLanguage] = useState(setup.default_language || "English");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [igModal, setIgModal] = useState(false);

  // Validate a pasted collection link as the user types.
  useEffect(() => {
    if (kind !== "instagram" || !url.trim()) {
      setParsed(null);
      return;
    }
    const t = window.setTimeout(async () => {
      try {
        setParsed(await api.post<Parsed>("/api/instagram/parse-url", { url }));
      } catch {
        setParsed(null);
      }
    }, 300);
    return () => window.clearTimeout(t);
  }, [url, kind]);

  useEffect(() => {
    if (nameTouched) return;
    if (kind === "instagram" && parsed?.ok) setName(parsed.title || "");
    else if (kind === "folder" && folder) setName(folder.split(/[\\/]/).filter(Boolean).pop() || "");
    else if (kind === "export" && exportCollection) setName(exportCollection);
    else if (kind === "samples") setName("Sample reels");
  }, [kind, parsed, folder, exportCollection, nameTouched]);

  const pickOnInstagram = async () => {
    if (!desktop) return;
    setError("");
    setBusy("pick");
    try {
      const res = await desktop.instagramPickCollection({ username: ig.username });
      if (res.ok && res.url) setUrl(res.url);
      else if (res.error) setError(res.error);
    } catch (e: any) {
      setError(e.message || String(e));
    } finally {
      setBusy("");
    }
  };

  const inspectExport = async (path: string) => {
    setExportPath(path);
    setExportCollections(null);
    setExportCollection("");
    if (!path) return;
    setBusy("inspect");
    setError("");
    try {
      const res = await api.post<{ collections: { name: string; count: number }[] }>("/api/exports/inspect", { path });
      setExportCollections(res.collections);
      if (res.collections.length === 1) setExportCollection(res.collections[0].name);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };

  const source = () => {
    if (kind === "instagram") return { kind, value: parsed?.url || url };
    if (kind === "folder") return { kind, value: folder };
    if (kind === "export") return { kind, value: exportPath, collection: exportCollection === "(all saved posts)" ? "" : exportCollection };
    return { kind, value: "" };
  };

  const ready =
    (kind === "instagram" && !!parsed?.ok && ig.connected) ||
    (kind === "folder" && !!folder.trim()) ||
    (kind === "export" && !!exportPath && !!exportCollection) ||
    kind === "samples";

  const create = async (start: "test" | "full" | null) => {
    setBusy(start || "create");
    setError("");
    try {
      const res = await api.post<{ collection: CollectionSummary; job?: Job }>("/api/collections", {
        name,
        language,
        source: source(),
        start: setup.ai.ready ? start : null,
      });
      onCreated(res.collection, res.job);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };

  const tabs: { id: Kind; label: string; icon: JSX.Element }[] = [
    { id: "instagram", label: "Instagram collection", icon: <Instagram size={20} /> },
    { id: "folder", label: "Folder of videos", icon: <FolderOpen size={20} /> },
    { id: "export", label: "Instagram data export", icon: <FileArchive size={20} /> },
    { id: "samples", label: "Sample reels", icon: <FlaskConical size={20} /> },
  ];

  return (
    <Modal
      title="New collection"
      onClose={onClose}
      width={640}
      footer={
        <>
          <Button kind="ghost" onClick={onClose}>
            Cancel
          </Button>
          {kind === "samples" ? (
            <Button kind="primary" disabled={!ready} busy={busy === "full"} onClick={() => create("full")}>
              Create and run
            </Button>
          ) : (
            <>
              <Button disabled={!ready} busy={busy === "full"} onClick={() => create("full")}>
                Run everything
              </Button>
              <Button kind="primary" disabled={!ready} busy={busy === "test"} onClick={() => create("test")}>
                Try 5 reels first
              </Button>
            </>
          )}
        </>
      }
    >
      <div className="source-tabs">
        {tabs.map((t) => (
          <button key={t.id} className={classes("source-tab", kind === t.id && "selected")} onClick={() => { setKind(t.id); setError(""); }}>
            {t.icon}
            {t.label}
          </button>
        ))}
      </div>

      {kind === "instagram" &&
        (!ig.connected ? (
          <Callout
            tone="info"
            title="Log in to Instagram first"
            actions={
              desktop ? (
                <Button kind="primary" icon={<LogIn size={16} />} onClick={() => connectInstagram()}>
                  Log in to Instagram
                </Button>
              ) : (
                <Button onClick={() => setIgModal(true)}>Login options</Button>
              )
            }
          >
            The app downloads your saved posts as you, so it needs your login. It opens Instagram's own login page.
          </Callout>
        ) : (
          <div className="col">
            {parsed?.ok ? (
              <div className="picked">
                <Instagram size={20} />
                <div className="grow">
                  <b>{parsed.title}</b>
                  <div className="muted small truncate">{parsed.url}</div>
                </div>
                <Button size="sm" kind="ghost" onClick={() => setUrl("")}>
                  Change
                </Button>
              </div>
            ) : (
              <>
                {desktop && (
                  <Button kind="primary" size="lg" icon={<MousePointerClick size={18} />} busy={busy === "pick"} onClick={pickOnInstagram}>
                    Choose a collection on Instagram
                  </Button>
                )}
                <Field
                  label={desktop ? "…or paste the collection's link" : "The collection's link"}
                  help="On instagram.com: your profile → Saved → open the collection → copy the address."
                  error={url && parsed && !parsed.ok ? "That's not a saved-collection link. It looks like instagram.com/you/saved/name/123…/" : ""}
                >
                  <input type="text" value={url} placeholder="https://www.instagram.com/you/saved/collection-name/1234567890/" onChange={(e) => setUrl(e.target.value)} />
                </Field>
              </>
            )}
          </div>
        ))}

      {kind === "folder" && (
        <Field label="Folder" help="Videos and images. A sub-folder counts as one carousel. Same-name .txt/.json files are used as captions, .srt/.vtt as transcripts.">
          <div className="input-row">
            <input type="text" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="C:\Users\you\Videos\reels" />
            {desktop && (
              <Button
                onClick={async () => {
                  const p = await desktop!.pickFolder({ title: "Choose the folder with your reels" });
                  if (p) setFolder(p);
                }}
              >
                Browse
              </Button>
            )}
          </div>
        </Field>
      )}

      {kind === "export" && (
        <>
          <Field
            label="Instagram export (.zip)"
            help="Request it in Instagram: Accounts Center → Your information and permissions → Export your information → JSON."
          >
            <div className="input-row">
              <input type="text" value={exportPath} onChange={(e) => setExportPath(e.target.value)} onBlur={() => exportPath && inspectExport(exportPath)} placeholder="C:\Users\you\Downloads\instagram-export.zip" />
              {desktop && (
                <Button
                  onClick={async () => {
                    const p = await desktop!.pickFile({ title: "Choose your Instagram export", filters: [{ name: "Instagram export", extensions: ["zip", "json"] }] });
                    if (p) inspectExport(p);
                  }}
                >
                  Browse
                </Button>
              )}
            </div>
          </Field>
          {busy === "inspect" && (
            <div className="row muted">
              <Spinner /> Reading the export…
            </div>
          )}
          {exportCollections && (
            <Field label="Which collection?">
              <select value={exportCollection} onChange={(e) => setExportCollection(e.target.value)}>
                <option value="">Choose…</option>
                {exportCollections.map((c) => (
                  <option key={c.name} value={c.name}>
                    {c.name} ({c.count})
                  </option>
                ))}
              </select>
            </Field>
          )}
          {exportCollections && !ig.connected && (
            <Callout tone="warn">The export only has links: the videos are downloaded from Instagram, so log in first.</Callout>
          )}
        </>
      )}

      {kind === "samples" && (
        <Callout tone="info" title="Seven made-up developer reels">
          With duplicates, a repost, a myth, an outdated tip and a promotional carousel, so you can see every part of the
          handbook. No Instagram needed; the AI you connected analyses them.
        </Callout>
      )}

      <div className="grid grid-2 mt-lg" style={{ gap: 12 }}>
        <Field label="Name">
          <input
            type="text"
            value={name}
            onChange={(e) => {
              setName(e.target.value);
              setNameTouched(true);
            }}
            placeholder="e.g. Dev tips"
          />
        </Field>
        <Field label="Write the handbook in">
          <select value={LANGUAGES.includes(language) ? language : "__other"} onChange={(e) => setLanguage(e.target.value === "__other" ? "" : e.target.value)}>
            {LANGUAGES.map((l) => (
              <option key={l}>{l}</option>
            ))}
            <option value="__other">Other…</option>
          </select>
          {!LANGUAGES.includes(language) && (
            <input type="text" className="mt" value={language} onChange={(e) => setLanguage(e.target.value)} placeholder="Language" />
          )}
        </Field>
      </div>
      {kind !== "samples" && (
        <p className="muted small" style={{ marginTop: -4 }}>
          A test on 5 reels takes a few minutes and shows you what the handbook will look like before spending time and AI quota on the whole collection.
        </p>
      )}
      {!setup.ai.ready && <Callout tone="warn">Connect an AI in Settings before running. You can still create the collection now.</Callout>}
      {error && <Callout tone="bad">{error}</Callout>}
      {igModal && <InstagramModal onClose={() => setIgModal(false)} />}
    </Modal>
  );
}
