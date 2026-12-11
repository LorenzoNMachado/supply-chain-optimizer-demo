import {createHash} from "node:crypto";
import {readFile, readdir, writeFile} from "node:fs/promises";
import {join, relative, sep} from "node:path";
import {fileURLToPath} from "node:url";
import {gzipSync} from "node:zlib";

const output = new URL("../dist/", import.meta.url);
const directory = fileURLToPath(output);
const {version} = JSON.parse(await readFile(new URL("../package.json", import.meta.url), "utf8"));
const evidence = await readFile(new URL("manifest.json", output));
const receipt = {
  application_version: version,
  status: "stable",
  evidence_version: JSON.parse(evidence).version,
  evidence_manifest_sha256: createHash("sha256").update(evidence).digest("hex"),
};
await writeFile(new URL("RELEASE.json", output), JSON.stringify(receipt, null, 2) + "\n");
const packages = ["react", "react-dom", "scheduler", "lucide-react"];
const notices = await Promise.all(packages.map(async name => {
  const license = await readFile(new URL(`../node_modules/${name}/LICENSE`, import.meta.url), "utf8");
  return `${name}\n${license.trim()}\n`;
}));
await writeFile(new URL("THIRD-PARTY-LICENSES.txt", output), notices.join("\n"));
const files = (await readdir(directory, {recursive: true, withFileTypes: true}))
  .filter(item => item.isFile() && item.name !== "SITE-SHA256SUMS")
  .map(item => relative(directory, join(item.parentPath, item.name)).split(sep).join("/"))
  .sort();
const receipts = [];
for (const path of files) {
  const bytes = await readFile(join(directory, path));
  receipts.push(`${createHash("sha256").update(bytes).digest("hex")}  ${path}`);
  console.log(`${path.padEnd(48)} ${String(bytes.length).padStart(8)} B · ${gzipSync(bytes, {level: 9}).length} B gzip`);
}
await writeFile(new URL("SITE-SHA256SUMS", output), receipts.join("\n") + "\n");
