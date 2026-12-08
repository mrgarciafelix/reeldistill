// A stand-in for GitHub's release API, for the build's update test: it offers the installer that was just built as
// a newer version, so the installed app can update itself through its own "Restart and update" button.
//
//   node packaging/update-test-server.cjs <installer.exe> [port=8765] [version=99.0.0]
//
// Then start the app with REELDISTILL_UPDATE_API=http://127.0.0.1:<port>.

"use strict";

const crypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");

const [installer, port = "8765", version = "99.0.0"] = process.argv.slice(2);
if (!installer || !fs.existsSync(installer)) {
  console.error("usage: node update-test-server.cjs <installer.exe> [port] [version]");
  process.exit(2);
}

const size = fs.statSync(installer).size;
const name = `ReelDistill-Setup-${version}.exe`;
const hash = crypto.createHash("sha256");
fs.createReadStream(installer)
  .on("data", (chunk) => hash.update(chunk))
  .on("end", () => {
    const digest = hash.digest("hex");
    const base = `http://127.0.0.1:${port}`;
    const release = {
      tag_name: `v${version}`,
      name: `ReelDistill ${version}`,
      draft: false,
      prerelease: false,
      html_url: "https://github.com/mrgarciafelix/reeldistill/releases",
      body: `### What's new in ${version}\n\n- This is the build's update test.\n`,
      assets: [{ name, size, digest: `sha256:${digest}`, state: "uploaded", browser_download_url: `${base}/download/${name}` }],
    };
    http
      .createServer((req, res) => {
        console.log(`${new Date().toISOString()} ${req.method} ${req.url}`);
        if (req.url.endsWith("/releases/latest")) {
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify(release));
        } else if (req.url === `/download/${name}`) {
          res.writeHead(200, { "Content-Type": "application/octet-stream", "Content-Length": String(size) });
          fs.createReadStream(installer).pipe(res);
        } else {
          res.writeHead(404);
          res.end();
        }
      })
      .listen(Number(port), "127.0.0.1", () => console.log(`offering ${installer} (${size} bytes, sha256 ${digest}) as ${version} on ${base}`));
  });
