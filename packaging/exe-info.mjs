// Sets ReelDistill.exe's icon and version information (Electron ships as electron.exe with Electron's own).
// Usage: node exe-info.mjs <exe> <icon.ico> <version>
import fs from "node:fs";
import * as PELibrary from "pe-library";
import * as ResEdit from "resedit";

const [exePath, icoPath, version] = process.argv.slice(2);
if (!exePath || !icoPath || !version) {
  console.error("usage: node exe-info.mjs <exe> <icon.ico> <version>");
  process.exit(2);
}

const exe = PELibrary.NtExecutable.from(fs.readFileSync(exePath), { ignoreCert: true });
const res = PELibrary.NtExecutableResource.from(exe);

const icon = ResEdit.Data.IconFile.from(fs.readFileSync(icoPath));
const groups = ResEdit.Resource.IconGroupEntry.fromEntries(res.entries);
const group = groups[0] || { id: 1, lang: 1033 };
ResEdit.Resource.IconGroupEntry.replaceIconsForResource(
  res.entries,
  group.id,
  group.lang,
  icon.icons.map((i) => i.data),
);

const parts = version.split(/[.-]/).map((x) => parseInt(x, 10) || 0);
while (parts.length < 4) parts.push(0);
const infos = ResEdit.Resource.VersionInfo.fromEntries(res.entries);
const vi = infos[0] || ResEdit.Resource.VersionInfo.createEmpty();
const lang = { lang: 1033, codepage: 1200 };
vi.setFileVersion(parts[0], parts[1], parts[2], parts[3], 1033);
vi.setProductVersion(parts[0], parts[1], parts[2], parts[3], 1033);
vi.setStringValues(lang, {
  CompanyName: "ReelDistill",
  FileDescription: "ReelDistill",
  ProductName: "ReelDistill",
  InternalName: "ReelDistill",
  OriginalFilename: "ReelDistill.exe",
  LegalCopyright: "MIT License",
  FileVersion: version,
  ProductVersion: version,
});
vi.outputToResourceEntries(res.entries);
res.outputResource(exe);
fs.writeFileSync(exePath, Buffer.from(exe.generate()));
console.log(`exe-info: ${exePath} → ReelDistill ${version}`);
