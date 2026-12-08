// 构建 POD 网页端插件的浏览器模块：一个 ES 模块（preact、样式都打进去），写到网关插件的 static/ 并更新 ui_manifest.json。
// node build.mjs            构建
// node build.mjs --test     打包 tests/*.test.ts 后用 node --test 跑
import { spawnSync } from "node:child_process";
import { mkdir, readdir, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { build } from "esbuild";

const here = path.dirname(fileURLToPath(import.meta.url));
const staticDir = path.resolve(here, "../../backend/app/channels/fork/pod_web/static");

async function buildModule() {
  await rm(path.join(staticDir, "dist"), { recursive: true, force: true });
  await build({
    entryPoints: [path.join(here, "src/index.tsx")],
    outfile: path.join(staticDir, "dist/index.mjs"),
    bundle: true,
    format: "esm",
    platform: "browser",
    target: "es2022",
    jsx: "automatic",
    jsxImportSource: "preact",
    loader: { ".css": "text" },
    minify: true,
    legalComments: "none",
    charset: "utf8",
    logLevel: "info",
  });
  const manifest = { schema_version: 1, entry: "dist/index.mjs", files: ["dist/index.mjs"] };
  await writeFile(path.join(staticDir, "ui_manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`);
}

async function runTests() {
  const outDir = path.join(here, ".test-dist");
  await rm(outDir, { recursive: true, force: true });
  await mkdir(outDir, { recursive: true });
  const tests = (await readdir(path.join(here, "tests"))).filter((name) => name.endsWith(".test.ts") || name.endsWith(".test.tsx"));
  await build({
    entryPoints: tests.map((name) => path.join(here, "tests", name)),
    outdir: outDir,
    outExtension: { ".js": ".mjs" },
    bundle: true,
    format: "esm",
    platform: "node",
    target: "node22",
    jsx: "automatic",
    jsxImportSource: "preact",
    loader: { ".css": "text" },
    logLevel: "warning",
  });
  const files = (await readdir(outDir)).filter((name) => name.endsWith(".mjs")).map((name) => path.join(outDir, name));
  const result = spawnSync(process.execPath, ["--test", ...files], { stdio: "inherit" });
  process.exitCode = result.status ?? 1;
}

if (process.argv.includes("--test")) {
  await runTests();
} else {
  await buildModule();
}
