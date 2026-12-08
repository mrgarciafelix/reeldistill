import { ArrowUpCircle, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { openExternal } from "../desktop";
import { toast } from "../store";
import { installUpdate, useUpdate } from "../update";
import { go } from "../util";
import { Button } from "./ui";

// "Later" lasts until the app restarts or an even newer version arrives.
let laterFor = "";

/** The bar above every screen when a new version is downloaded and ready to install. */
export default function UpdateBanner() {
  const u = useUpdate();
  const [later, setLater] = useState(laterFor);
  const [busy, setBusy] = useState(false);

  // The first start after an update says so, once.
  useEffect(() => {
    if (!u?.updatedFrom || sessionStorage.getItem("rd-updated-note")) return;
    sessionStorage.setItem("rd-updated-note", "1");
    toast(`ReelDistill is now version ${u.current}. Your logins, keys and settings are as you left them.`, "success", 9000);
  }, [u?.updatedFrom, u?.current]);

  if (!u?.version) return null;
  if (u.status === "installing") {
    return (
      <div className="update-bar">
        <Loader2 className="spin" size={16} />
        <span className="grow">Closing ReelDistill to install version {u.version}. It opens again by itself in about a minute.</span>
      </div>
    );
  }
  if (u.status !== "ready" || later === u.version) return null;
  const dismiss = () => {
    laterFor = u.version!;
    setLater(u.version!);
  };

  if (!u.canInstall) {
    return (
      <div className="update-bar" data-update="available">
        <ArrowUpCircle size={16} />
        <span className="grow">
          <b>ReelDistill {u.version} is out.</b> This copy can't update itself: download the installer from the release page.
        </span>
        {u.page && (
          <Button size="sm" kind="primary" onClick={() => openExternal(u.page!)}>
            Open the download page
          </Button>
        )}
        <Button size="sm" kind="ghost" onClick={dismiss}>
          Later
        </Button>
      </div>
    );
  }

  return (
    <div className="update-bar" data-update="ready">
      <ArrowUpCircle size={16} />
      <span className="grow">
        <b>ReelDistill {u.version} is ready.</b> Updating takes about a minute and keeps your logins, keys, settings and collections.
      </span>
      <Button size="sm" kind="ghost" onClick={() => go("settings/about")}>
        What's new
      </Button>
      <Button size="sm" kind="ghost" onClick={dismiss}>
        Later
      </Button>
      <Button
        size="sm"
        kind="primary"
        className="update-install"
        busy={busy}
        onClick={async () => {
          setBusy(true);
          await installUpdate();
          setBusy(false);
        }}
      >
        Restart and update
      </Button>
    </div>
  );
}
