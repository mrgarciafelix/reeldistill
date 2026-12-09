import { useState } from "react";
import { api, type CollectionSummary } from "../api";
import { desktop } from "../desktop";
import InstagramModal, { connectInstagram } from "../modals/Instagram";
import { refreshSetup, toast } from "../store";
import { go } from "../util";
import { Button } from "./ui";

/** The button text for each fix the engine can suggest (server/hints.py and preflight.py name them). */
export const ACTION_LABEL: Record<string, string> = {
  connect_instagram: "Log in to Instagram",
  setup_ai: "AI settings",
  choose_model: "Choose a model",
  setup_speech: "Speech settings",
  start_ollama: "Start Ollama",
  edit_source: "Change the link",
  retry_item: "See the reel",
};

/** A button that does what a problem's `action` says: log in, open the right settings, start Ollama… */
export default function FixButton({
  action,
  c,
  label,
  size = "sm",
  kind = "secondary",
  onDone,
}: {
  action: string;
  c: CollectionSummary;
  label?: string;
  size?: "sm" | "md";
  kind?: "primary" | "secondary";
  onDone?: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [igModal, setIgModal] = useState(false);
  const text = label || ACTION_LABEL[action];
  if (!text) return null;

  const act = async () => {
    setBusy(true);
    try {
      switch (action) {
        case "connect_instagram":
          if (desktop) await connectInstagram();
          else setIgModal(true);
          break;
        case "setup_ai":
        case "choose_model":
          go("settings/ai");
          break;
        case "setup_speech":
          go("settings/speech");
          break;
        case "start_ollama":
          await api.post("/api/ollama/start");
          await refreshSetup();
          toast("Ollama is running.", "success");
          break;
        case "edit_source":
          go(`c/${c.id}/settings`);
          break;
        case "retry_item":
          go(`c/${c.id}/reels?filter=failed`);
          break;
      }
      onDone?.();
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Button size={size} kind={kind} busy={busy} onClick={act}>
        {text}
      </Button>
      {igModal && <InstagramModal onClose={() => setIgModal(false)} />}
    </>
  );
}
