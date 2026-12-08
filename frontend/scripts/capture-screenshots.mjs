#!/usr/bin/env node
// Regenerates the landing page's product screenshots from a running stack.
//
//   node frontend/scripts/capture-screenshots.mjs [baseUrl]
//
// baseUrl defaults to http://localhost:8080 (the dev stack). It signs in with
// the demo account, so DEMO_ENABLED must be on, and it resets that account the
// way any demo visitor does. Needs Node 22+ (global WebSocket) and a Chromium
// browser: set BROWSER to its path, or it tries Edge and Chrome where Windows,
// macOS and Linux usually put them. Nothing is installed.
//
// Writes the screenshots and the share image to frontend/public/landing/. The page sets explicit sizes
// for them, so keep the viewports below in step with ProductShot.tsx.

import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const BASE = (process.argv[2] ?? "http://localhost:8080").replace(/\/$/, "");
const OUT = join(dirname(fileURLToPath(import.meta.url)), "..", "public", "landing");

const SHOTS = [
  // Guild channel with the member list: the widest view of the product
  { file: "app-desktop.webp", width: 1280, height: 800, mobile: false, open: "guild" },
  // A DM on a phone, where the bottom bar and composer show
  { file: "app-mobile.webp", width: 390, height: 780, mobile: true, open: "dm" },
  // The link preview (og:image): the landing page's first screen, at the
  // 1200x630 every preview renderer expects. PNG, which all of them read.
  { file: "og.png", width: 1200, height: 630, mobile: false, open: "landing", scale: 1, format: "png" },
];

const CANDIDATES = [
  process.env.BROWSER,
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/usr/bin/microsoft-edge",
].filter(Boolean);
const browser = CANDIDATES.find((path) => existsSync(path));
if (!browser) {
  console.error("No Chromium browser found. Set BROWSER to its executable.");
  process.exit(1);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function capture(shot) {
  const port = 9200 + Math.floor(Math.random() * 600);
  const profile = mkdtempSync(join(tmpdir(), "rain-shots-"));
  const proc = spawn(browser, [
    "--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
    "--no-first-run", "--hide-scrollbars", "--mute-audio", "about:blank",
  ], { stdio: "ignore" });

  try {
    let target;
    for (let i = 0; i < 60 && !target; i++) {
      await sleep(200);
      try {
        const list = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
        target = list.find((t) => t.type === "page");
      } catch { /* not up yet */ }
    }
    if (!target) throw new Error("browser did not start");

    const ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
    let id = 0;
    const pending = new Map();
    ws.onmessage = (m) => {
      const data = JSON.parse(m.data);
      if (data.id) { pending.get(data.id)?.(data); pending.delete(data.id); }
    };
    const send = (method, params = {}) =>
      new Promise((resolve) => { const i = ++id; pending.set(i, resolve); ws.send(JSON.stringify({ id: i, method, params })); });
    const evaluate = async (expression) =>
      (await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true })).result?.result?.value;
    const waitFor = async (expression, label) => {
      for (let i = 0; i < 150; i++) {
        if (await evaluate(expression)) return;
        await sleep(100);
      }
      throw new Error(`timed out waiting for ${label}`);
    };

    await send("Page.enable");
    await send("Emulation.setDeviceMetricsOverride", {
      width: shot.width, height: shot.height, deviceScaleFactor: shot.scale ?? 2, mobile: shot.mobile,
    });
    // Screenshots of a still product, so no entrance animations mid-capture
    await send("Emulation.setEmulatedMedia", {
      features: [{ name: "prefers-reduced-motion", value: "reduce" }],
    });

    await send("Page.navigate", { url: `${BASE}/` });
    if (shot.open === "landing") {
      await waitFor(`!!document.querySelector('h1') && !!document.querySelector('canvas')`, "the hero and its light");
      await sleep(1500);
      return await save(shot, send, ws);
    }
    // The page holds the button's space with a hidden copy until the server
    // answers; that copy is inside aria-hidden and must not be the one clicked.
    const demoButton = `[...document.querySelectorAll('button')].find(b => /Try the demo/.test(b.textContent) && b.offsetParent && !b.closest('[aria-hidden]'))`;
    await waitFor(`!!${demoButton}`, "the demo button");
    await evaluate(`${demoButton}.click()`);
    await waitFor(`location.pathname === '/home'`, "home");
    await waitFor(`[...document.querySelectorAll('button')].some(b => /Skip tour/.test(b.textContent))`, "the tour");
    await evaluate(`[...document.querySelectorAll('button')].find(b => /Skip tour/.test(b.textContent)).click()`);

    if (shot.open === "guild") {
      await evaluate(`document.querySelector('a[href="/guild"]').click()`);
      await waitFor(`!!document.querySelector('button, a') && [...document.querySelectorAll('button')].some(b => /Rain Demo Server/.test(b.textContent))`, "the guild list");
      await evaluate(`[...document.querySelectorAll('button')].find(b => /Rain Demo Server/.test(b.textContent)).click()`);
      await waitFor(`/\\/channel\\//.test(location.pathname)`, "a channel");
      // #general has the most conversation in it
      await evaluate(`[...document.querySelectorAll('a')].find(a => a.textContent.trim() === 'general')?.click()`);
    } else {
      await evaluate(`document.querySelector('a[href="/dm"]').click()`);
      await waitFor(`[...document.querySelectorAll('a[href^="/dm/"]')].some(a => /demo_ada/.test(a.textContent))`, "demo_ada's conversation");
      // demo_ada's DM has the longest scripted conversation
      await evaluate(`[...document.querySelectorAll('a[href^="/dm/"]')].find(a => /demo_ada/.test(a.textContent)).click()`);
      // The sidebar is a drawer on a phone; make sure it is shut
      await sleep(400);
    }
    await waitFor(`document.querySelectorAll('[class*="whitespace-pre-wrap"], main p').length > 0 && !document.querySelector('[aria-label="Loading messages"]')`, "messages");
    // Avatars, the member list and the roster arrive after the messages
    await sleep(2500);

    await save(shot, send, ws);
  } finally {
    proc.kill();
    await sleep(300);
    try { rmSync(profile, { recursive: true, force: true }); } catch { /* still locked on Windows */ }
  }
}

async function save(shot, send, ws) {
  const format = shot.format ?? "webp";
  const { result } = await send("Page.captureScreenshot", format === "png" ? { format } : { format, quality: 82 });
  writeFileSync(join(OUT, shot.file), Buffer.from(result.data, "base64"));
  console.log(`${shot.file}  ${shot.width}x${shot.height} @${shot.scale ?? 2}x  ${Math.round(result.data.length * 0.75 / 1024)} KB`);
  ws.close();
}

for (const shot of SHOTS) await capture(shot);
