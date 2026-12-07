import { readdir, readFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..", "dist");
const files = [];

async function walk(directory) {
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) await walk(path);
    else files.push(path);
  }
}

try {
  await walk(root);
} catch {
  console.error("dist 不存在，请先运行 pnpm build");
  process.exit(2);
}

const forbidden = [
  "/api/v2",
  "api.snapshot",
  "api.version",
  "sendReaderChat",
  "ReaderChat",
  "KnowledgeMap",
  "SynthesisPanel",
  "LearningTools",
  "ExportDialog",
];
const failures = [];
for (const file of files) {
  if (!/\.(js|css|html)$/.test(file)) continue;
  const text = await readFile(file, "utf8");
  for (const token of forbidden) {
    if (text.includes(token)) failures.push(`${file}: ${token}`);
  }
}
if (failures.length) {
  console.error(failures.join("\n"));
  process.exit(1);
}
console.log(`bundle check passed: ${files.length} files`);
