// Drives a Chrome started with --remote-debugging-port through the render phases.
// Usage: node drive.mjs <out-dir> <mode-file> [page-url] [cdp-port]
// hook.js is injected with Page.addScriptToEvaluateOnNewDocument, so it runs before
// React loads and no app source is changed.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const [OUT, MODE_FILE, URL = "http://localhost:3100/", CDP = "9333"] = process.argv.slice(2);
const HOOK = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "hook.js"), "utf8");
const PHASES = ["fixed", "moving", "silent", "fixed", "moving"];
const SETTLE_MS = 2000;
const WINDOW_MS = 10000;
const WARMUP_MS = 25000; // dev compile + mount + first frames

const page = (await (await fetch(`http://127.0.0.1:${CDP}/json`)).json()).find((t) => t.type === "page");
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => (ws.onopen = r));
let id = 0;
let frames = 0;
const pending = new Map();
ws.onmessage = (e) => {
  const m = JSON.parse(e.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  if (m.method === "Network.webSocketFrameReceived") frames++;
};
const send = (method, params = {}) =>
  new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
const evaluate = async (expr) =>
  (await send("Runtime.evaluate", { expression: expr, returnByValue: true })).result?.result?.value;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const shot = async (name) => {
  const r = await send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync(path.join(OUT, `${name}.png`), Buffer.from(r.result.data, "base64"));
};

await send("Network.enable");
await send("Page.enable");
await send("Page.addScriptToEvaluateOnNewDocument", { source: HOOK });
fs.writeFileSync(MODE_FILE, "fixed");
await send("Page.navigate", { url: URL });
await sleep(WARMUP_MS);
if ((await evaluate("typeof window.__RC")) !== "object") throw new Error("hook not installed");

const results = [];
for (const [i, mode] of PHASES.entries()) {
  fs.writeFileSync(MODE_FILE, mode);
  await sleep(SETTLE_MS);
  await evaluate("window.__RC.reset()");
  frames = 0;
  if (mode === "moving") await shot(`moving-${i}-start`);
  await sleep(WINDOW_MS);
  if (mode === "moving") await shot(`moving-${i}-end`);
  const rc = JSON.parse(await evaluate("JSON.stringify(window.__RC)"));
  const r = { phase: i, mode, windowMs: WINDOW_MS, wsFrames: frames, commits: rc.commits, renders: rc.renders, mounts: rc.mounts, hookError: rc.err ?? null };
  results.push(r);
  console.log(JSON.stringify(r));
}
fs.writeFileSync(path.join(OUT, "results.json"), JSON.stringify(results, null, 2) + "\n");
ws.close();
process.exit(0);
