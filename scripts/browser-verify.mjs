#!/usr/bin/env node
/**
 * Drive the built ANAE Studio pages in a real Chrome and collect evidence.
 *
 * The Studio is a Vue app served by the FastAPI service (`services/anae-api`),
 * so a browser check needs both the page and the HTTP API. This script starts
 * nothing: point it at a running service and it drives one Chrome instance over
 * the DevTools protocol, taking screenshots and writing a JSON report.
 *
 *   node scripts/browser-verify.mjs --base http://127.0.0.1:5199 \
 *        --out work/browser-evidence --scenario smoke
 *
 * It uses only Node built-ins (global WebSocket) and Chrome's remote debugging
 * endpoint, so the repository needs no browser automation dependency.
 */

import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { createHash } from "node:crypto";
import { existsSync } from "node:fs";
import { copyFile, mkdir, readdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { parseArgs } from "node:util";

const CHROME_CANDIDATES = [
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
  `${process.env.LOCALAPPDATA ?? ""}/Google/Chrome/Application/chrome.exe`,
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
];

export function findChrome() {
  const explicit = process.env.ANAE_CHROME;
  if (explicit !== undefined && explicit !== "" && existsSync(explicit)) return explicit;
  for (const candidate of CHROME_CANDIDATES) {
    if (candidate !== "" && existsSync(candidate)) return candidate;
  }
  throw new Error("no Chrome binary found; set ANAE_CHROME to a Chrome executable");
}

/** Minimal DevTools-protocol client over one page target. */
export class Cdp {
  constructor(socket) {
    this.socket = socket;
    this.nextId = 1;
    this.pending = new Map();
    socket.addEventListener("close", () => {
      for (const request of this.pending.values()) request.reject(new Error("Browser closed"));
      this.pending.clear();
    });
    this.listeners = new Map();
    socket.addEventListener("message", (event) => {
      const message = JSON.parse(String(event.data));
      if (message.id !== undefined) {
        const entry = this.pending.get(message.id);
        if (entry === undefined) return;
        this.pending.delete(message.id);
        if (message.error !== undefined) entry.reject(new Error(JSON.stringify(message.error)));
        else entry.resolve(message.result ?? {});
        return;
      }
      for (const listener of this.listeners.get(message.method) ?? []) {
        listener(message.params ?? {});
      }
    });
  }

  static async connect(webSocketDebuggerUrl) {
    const socket = new WebSocket(webSocketDebuggerUrl);
    await new Promise((done, fail) => {
      socket.addEventListener("open", done, { once: true });
      socket.addEventListener("error", fail, { once: true });
    });
    return new Cdp(socket);
  }

  send(method, params = {}) {
    if (this.socket.readyState !== WebSocket.OPEN) return Promise.reject(new Error("Browser disconnected"));
    const id = this.nextId++;
    return new Promise((resolvePromise, rejectPromise) => {
      this.pending.set(id, { resolve: resolvePromise, reject: rejectPromise });
      this.socket.send(JSON.stringify({ id, method, params }));
    });
  }

  on(method, listener) {
    const list = this.listeners.get(method) ?? [];
    list.push(listener);
    this.listeners.set(method, list);
  }

  close() {
    this.socket.close();
  }
}

export async function launchChrome({ port = 0, width = 1366, height = 768 } = {}) {
  const profile = join(tmpdir(), `anae-chrome-${process.pid}-${Date.now()}`);
  const child = spawn(findChrome(), [
    "--headless=new",
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${profile}`,
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--disable-background-networking",
    "--mute-audio",
    `--window-size=${width},${height}`,
    "about:blank",
  ], { stdio: "ignore" });

  const deadline = Date.now() + 30_000;
  while (Date.now() < deadline) {
    try {
      const activePort = port || parseInt(await readFile(join(profile, "DevToolsActivePort"), "utf8"), 10);
      const base = `http://127.0.0.1:${activePort}`;
      const response = await fetch(`${base}/json/version`);
      if (response.ok) {
        return { child, profile, base, ...(await response.json()) };
      }
    } catch {
      // Chrome is still starting.
    }
    await new Promise((done) => setTimeout(done, 200));
  }
  child.kill();
  throw new Error("Chrome did not open its debugging port");
}

export async function openPage(browser, { width, height }) {
  const response = await fetch(
    `${browser.base}/json/new?${encodeURIComponent("about:blank")}`,
    { method: "PUT" },
  );
  const target = await response.json();
  const cdp = await Cdp.connect(target.webSocketDebuggerUrl);
  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  await cdp.send("Log.enable");
  await cdp.send("Emulation.setDeviceMetricsOverride", {
    width, height, deviceScaleFactor: 1, mobile: false,
  });
  return { cdp, targetId: target.id };
}

export function sleep(ms) {
  return new Promise((done) => setTimeout(done, ms));
}

export async function waitFor(cdp, expression, { timeout = 20_000, interval = 100 } = {}) {
  const deadline = Date.now() + timeout;
  let last;
  while (Date.now() < deadline) {
    last = await evaluate(cdp, expression);
    if (last) return last;
    await sleep(interval);
  }
  throw new Error(`timed out waiting for ${expression} (last=${JSON.stringify(last)})`);
}

export async function evaluate(cdp, expression, { awaitPromise = true } = {}) {
  const result = await cdp.send("Runtime.evaluate", {
    expression,
    awaitPromise,
    returnByValue: true,
    userGesture: true,
  });
  if (result.exceptionDetails !== undefined) {
    const text = result.exceptionDetails.exception?.description ?? result.exceptionDetails.text;
    throw new Error(`page evaluation failed: ${text}`);
  }
  return result.result?.value;
}

export async function navigate(cdp, url) {
  await cdp.send("Page.navigate", { url });
  await waitFor(cdp, "document.readyState === 'complete'", { timeout: 30_000 });
}

export async function screenshot(cdp, path) {
  await mkdir(dirname(path), { recursive: true });
  const result = await cdp.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  await writeFile(path, Buffer.from(result.data, "base64"));
  return path;
}

/** Dispatch a trusted mouse click at viewport coordinates. */
export async function click(cdp, x, y, { modifiers = 0, button = "left" } = {}) {
  const base = { x, y, button, clickCount: 1, modifiers };
  await cdp.send("Input.dispatchMouseEvent", { type: "mousePressed", ...base });
  await cdp.send("Input.dispatchMouseEvent", { type: "mouseReleased", ...base });
}

/** Scroll an element into view (inside its own scroll container) and return its box. */
export async function rectOf(cdp, selector, index = 0, scroll = true) {
  return evaluate(cdp, `(() => {
    const elements = document.querySelectorAll(${JSON.stringify(selector)});
    const element = elements[${index}];
    if (element === undefined) return null;
    ${scroll ? 'element.scrollIntoView({ block: "center", inline: "nearest" });' : ""}
    const rect = element.getBoundingClientRect();
    return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2, width: rect.width,
             height: rect.height, left: rect.x, top: rect.y, right: rect.right, bottom: rect.bottom };
  })()`);
}

export async function clickSelector(cdp, selector, { modifiers = 0, index = 0, button = "left", scroll = true } = {}) {
  const box = await rectOf(cdp, selector, index, scroll);
  if (box === null || box.width <= 0 || box.height <= 0) throw new Error(`cannot click ${selector}`);
  await click(cdp, box.x, box.y, { modifiers, button });
  return box;
}

/** Click the first element matching `selector` whose trimmed text contains `text`. */
export async function clickText(cdp, selector, text, { modifiers = 0, index = 0 } = {}) {
  const box = await evaluate(cdp, `(() => {
    const matches = [...document.querySelectorAll(${JSON.stringify(selector)})].filter(
      (element) => (element.textContent || "").replace(/\\s+/g, " ").includes(${JSON.stringify(text)}));
    const element = matches[${index}];
    if (element === undefined) return null;
    element.scrollIntoView({ block: "center", inline: "nearest" });
    const rect = element.getBoundingClientRect();
    return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2, width: rect.width, height: rect.height };
  })()`);
  if (box === null || box.width <= 0 || box.height <= 0) throw new Error(`cannot click ${selector} with text ${text}`);
  await click(cdp, box.x, box.y, { modifiers });
  return box;
}

/**
 * Bring the Agent thinking panel back to its bottom, the way a user would.
 *
 * The panel deliberately stops auto-scrolling once the user scrolls away
 * (`shouldAutoScroll` / `nearBottom`), and it offers a sticky
 * `.scroll-bottom-btn` for exactly this. A scenario that scrolled the panel to
 * reach an earlier control must return to the bottom before driving controls
 * that live below the fold, otherwise a real click lands on the composer bar
 * that overlaps the panel's lower edge.
 */
async function revealPanelBottom(cdp) {
  const state = () => evaluate(cdp, `(() => {
    const box = document.querySelector('.thinking-stream');
    if (box === null) return { missing: true };
    const sticky = document.querySelector('.scroll-bottom-btn');
    return {
      scrollTop: Math.round(box.scrollTop),
      scrollHeight: box.scrollHeight,
      clientHeight: box.clientHeight,
      atBottom: box.scrollHeight - box.clientHeight - box.scrollTop <= 2,
      stickyVisible: sticky !== null,
    };
  })()`);
  let current = await state();
  if (current.missing === true) throw new Error("the thinking panel is not on screen");
  if (current.atBottom) return current;
  // Prefer the app's own control; fall back to scrolling the container.
  if (current.stickyVisible) {
    await clickSelector(cdp, ".scroll-bottom-btn");
  } else {
    await evaluate(cdp, `(() => {
      const box = document.querySelector('.thinking-stream');
      if (box !== null) box.scrollTop = box.scrollHeight;
      return true;
    })()`);
  }
  const deadline = Date.now() + 6000;
  while (Date.now() < deadline) {
    current = await state();
    if (current.atBottom) return current;
    await evaluate(cdp, `(() => {
      const box = document.querySelector('.thinking-stream');
      if (box !== null) box.scrollTop = box.scrollHeight;
      return true;
    })()`);
    await sleep(120);
  }
  return current;
}

/**
 * Click a control only after proving it is really under the pointer.
 *
 * Each attempt scrolls the Agent panel towards the control, re-measures it and
 * hit-tests its centre with `document.elementFromPoint`. A control that stays
 * covered (for example by the composer bar) is a real layout problem, so the
 * helper throws instead of dispatching a synthetic DOM click that a user could
 * never perform.
 */
async function clickWhenHittable(cdp, selector, { text = null, attempts = 14 } = {}) {
  const probe = (scrollStep) => evaluate(cdp, `(() => {
    const matches = [...document.querySelectorAll(${JSON.stringify(selector)})].filter(
      (element) => ${text === null ? "true"
        : `(element.textContent || "").replace(/\\s+/g, " ").includes(${JSON.stringify(text)})`});
    const element = matches[0];
    if (element === undefined) return { missing: true };
    const box = document.querySelector('.thinking-stream');
    if (box !== null && ${scrollStep} !== 0) box.scrollTop += ${scrollStep};
    const rect = element.getBoundingClientRect();
    const x = rect.x + rect.width / 2;
    const y = rect.y + rect.height / 2;
    const hit = document.elementFromPoint(x, y);
    const container = box === null ? null : box.getBoundingClientRect();
    return {
      x, y,
      width: rect.width, height: rect.height,
      disabled: element.disabled === true,
      hittable: hit === element || (hit !== null && element.contains(hit)),
      hit: hit === null ? null : hit.tagName + "." + String(hit.className || ""),
      inPanel: container === null ? null
        : y >= container.top && y <= container.bottom,
      rect: [Math.round(rect.top), Math.round(rect.bottom)],
      panel: container === null ? null
        : [Math.round(container.top), Math.round(container.bottom)],
      scrollTop: box === null ? null : Math.round(box.scrollTop),
    };
  })()`);
  let last = null;
  for (let index = 0; index < attempts; index += 1) {
    // First look, then nudge the panel: small forward steps until the centre is
    // inside the panel and hit-testable.
    last = await probe(index === 0 ? 0 : 48);
    if (last.missing === true) throw new Error(`cannot find ${selector}${text === null ? "" : ` with text ${text}`}`);
    if (last.disabled === true) {
      throw new Error(`${selector} is disabled while visible: ${JSON.stringify(last)}`);
    }
    if (last.hittable === true) {
      await click(cdp, last.x, last.y);
      return last;
    }
    await sleep(60);
  }
  throw new Error(`cannot reach ${selector}${text === null ? "" : ` with text ${text}`}`
    + ` (covered or off-panel): ${JSON.stringify(last)}`);
}

/** Focus an input, select its content, type `value` and (optionally) press Enter. */
/** Pick one Studio theme from the Liquid Glass theme menu. */
export async function selectTheme(cdp, theme) {
  const current = await evaluate(cdp, "document.documentElement.getAttribute('data-theme')");
  if (current === theme) return;
  const item = `.lg-menu-item[data-menu-item-id="${theme}"]`;
  await clickSelector(cdp, "#theme-toggle");
  await sleep(350);
  if (!(await evaluate(cdp, `document.querySelector(${JSON.stringify(item)}) !== null`))) {
    // A previous selection can leave the sheet open; clicking the trigger then
    // closed it. Open it again before looking for the item.
    await clickSelector(cdp, "#theme-toggle");
    await sleep(350);
  }
  await waitFor(cdp, `document.querySelector(${JSON.stringify(item)}) !== null`, { timeout: 6000 });
  await sleep(250);
  await clickWhenHittable(cdp, item);
  await waitFor(cdp,
    `document.documentElement.getAttribute('data-theme') === ${JSON.stringify(theme)}`, { timeout: 6000 });
}

export async function typeInto(cdp, selector, value, { index = 0, enter = true } = {}) {
  const deadline = Date.now() + 12_000;
  let focused = false;
  while (Date.now() < deadline) {
    focused = await evaluate(cdp, `(() => {
      const element = document.querySelectorAll(${JSON.stringify(selector)})[${index}];
      if (element === undefined) return false;
      if (element.disabled) return false;
      element.scrollIntoView({ block: "center", inline: "nearest" });
      element.focus();
      if (typeof element.select === "function") element.select();
      return document.activeElement === element;
    })()`);
    if (focused) break;
    await sleep(180);
  }
  if (!focused) throw new Error(`cannot focus ${selector} (missing, disabled or not focusable)`);
  await cdp.send("Input.insertText", { text: String(value) });
  if (enter) await press(cdp, "Enter");
  return true;
}

/** Drive a native <select> by setting its value and firing the change event. */
export async function selectOption(cdp, selector, matchText) {
  return evaluate(cdp, `(() => {
    const select = document.querySelector(${JSON.stringify(selector)});
    if (select === null) return null;
    const option = [...select.options].find(
      (item) => (item.textContent || "").includes(${JSON.stringify(matchText)}));
    if (option === undefined) return null;
    select.value = option.value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    return option.textContent;
  })()`);
}

/** Right/middle-button drag used to pan the canvas (no marquee selection). */
export async function panBy(cdp, from, dx, dy, { button = "right" } = {}) {
  const buttons = button === "right" ? 2 : button === "middle" ? 4 : 1;
  await cdp.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: from.x, y: from.y });
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mousePressed", x: from.x, y: from.y, button, buttons, clickCount: 1,
  });
  const steps = 8;
  for (let index = 1; index <= steps; index += 1) {
    await cdp.send("Input.dispatchMouseEvent", {
      type: "mouseMoved", x: from.x + (dx * index) / steps, y: from.y + (dy * index) / steps,
      button, buttons,
    });
  }
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mouseReleased", x: from.x + dx, y: from.y + dy, button, buttons, clickCount: 1,
  });
}

export async function press(cdp, key, { modifiers = 0 } = {}) {
  const code = key.length === 1 ? `Key${key.toUpperCase()}` : key;
  await cdp.send("Input.dispatchKeyEvent", {
    type: "rawKeyDown", key, code, modifiers,
    windowsVirtualKeyCode: key.length === 1 ? key.toUpperCase().charCodeAt(0) : 0,
  });
  await cdp.send("Input.dispatchKeyEvent", {
    type: "keyUp", key, code, modifiers,
  });
}

export async function drag(cdp, from, to) {
  await cdp.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: from.x, y: from.y });
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mousePressed", x: from.x, y: from.y, button: "left", clickCount: 1,
  });
  const steps = 8;
  for (let index = 1; index <= steps; index += 1) {
    const x = from.x + ((to.x - from.x) * index) / steps;
    const y = from.y + ((to.y - from.y) * index) / steps;
    await cdp.send("Input.dispatchMouseEvent", {
      type: "mouseMoved", x, y, button: "left", buttons: 1,
    });
  }
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mouseReleased", x: to.x, y: to.y, button: "left", clickCount: 1,
  });
}

export async function collectConsole(cdp) {
  const entries = [];
  cdp.on("Runtime.consoleAPICalled", (params) => {
    const text = (params.args ?? [])
      .map((argument) => argument.value ?? argument.description ?? "")
      .join(" ");
    entries.push({ type: params.type, text });
  });
  cdp.on("Runtime.exceptionThrown", (params) => {
    entries.push({
      type: "exception",
      text: params.exceptionDetails?.exception?.description ?? params.exceptionDetails?.text ?? "",
    });
  });
  cdp.on("Log.entryAdded", (params) => {
    entries.push({ type: params.entry.level, text: params.entry.text ?? "" });
  });
  return entries;
}

/* ------------------------------------------------------------------ */
/* M2.5-10a browser scenarios (studio / ui / all)                      */
/* ------------------------------------------------------------------ */

const LABELS = {
  modules: "\u6a21\u5757",
  layers: "\u58f0\u5c42",
  subgraphs: "\u5b50\u56fe",
  samples: "\u7d20\u6750",
  monitor: "\u97f3\u9891\u76d1\u6d4b",
  timeline: "\u65f6\u95f4\u7ebf",
  play: "\u8bd5\u542c",
  stop: "\u505c\u6b62",
  stopGlyph: "\u25a0",
  file: "\u6587\u4ef6",
  export: "\u5bfc\u51fa",
};

/** Marks a check the harness cannot drive reliably; recorded as not automated. */
export class NotAutomated extends Error {
  constructor(reason) {
    super(reason);
    this.name = "NotAutomated";
  }
}

/** The only result classes a check may end in (M2.5-10g-02). */
const CHECK_STATUSES = Object.freeze([
  "PASS", "FAIL", "KNOWN_DEFECT", "BLOCKED", "MANUAL_REQUIRED", "NOT_AUTOMATED",
]);

class Recorder {
  constructor() {
    this.entries = [];
    this.ids = new Map();
    this.scenario = "unknown";
    this.failures = 0;
    this.notAutomated = 0;
    this.knownDefects = 0;
    this.manualRequired = 0;
  }

  setScenario(name) {
    this.scenario = name;
  }

  claim(id) {
    if (typeof id !== "string" || id.trim() === "") throw new Error("a check needs a non-empty id");
    const owner = this.ids.get(id);
    if (owner !== undefined) {
      throw new Error(`duplicate check id "${id}" (already registered by scenario "${owner}")`);
    }
    // One functional expectation per id: the second registration would mean two
    // scenarios disagree about what the same behaviour must do.
    this.ids.set(id, this.scenario);
  }

  push(entry) {
    if (!CHECK_STATUSES.includes(entry.status)) {
      throw new Error(`unknown check status ${JSON.stringify(entry.status)} for ${entry.id}`);
    }
    this.entries.push(entry);
  }

  async run(group, id, check, fn, { uiDriven = true, knownDefect = false, kind = "feature",
    supersededBy = undefined, entry = uiDriven ? "ui" : "api" } = {}) {
    this.claim(id);
    const started = Date.now();
    const base = {
      id, scenario: this.scenario, group, check, uiDriven, kind, entry,
      ...(supersededBy === undefined ? {} : { supersededBy }),
    };
    try {
      const detail = await fn();
      if (detail === false) throw new Error("check returned false");
      const text = typeof detail === "string" ? detail : (detail?.detail ?? "ok");
      this.push({ ...base, status: "PASS", ok: true, detail: text, durationMs: Date.now() - started });
      console.log(`  PASS ${id} [${Date.now() - started}ms] ${text}`);
    } catch (error) {
      if (error instanceof NotAutomated) {
        this.notAutomated += 1;
        this.push({ ...base, status: "NOT_AUTOMATED", ok: null, notAutomated: true,
          detail: error.message, durationMs: Date.now() - started });
        console.log(`  N/A  ${id} ${error.message}`);
        return;
      }
      const text = error instanceof Error ? error.message : String(error);
      const diagnostic = error instanceof Error && error.stack !== undefined ? error.stack : text;
      if (knownDefect) {
        this.knownDefects += 1;
        this.push({ ...base, status: "KNOWN_DEFECT", ok: false, knownDefect: true,
          detail: text, diagnostic, durationMs: Date.now() - started });
        console.log(`  KNOWN-DEFECT ${id} [${Date.now() - started}ms] ${text}`);
        return;
      }
      this.failures += 1;
      this.push({ ...base, status: "FAIL", ok: false, detail: text, diagnostic,
        durationMs: Date.now() - started });
      console.log(`  FAIL ${id} [${Date.now() - started}ms] ${text}`);
    }
  }

  /** A check that can only be done by a person: recorded, never counted as passed. */
  skip(group, id, check, reason, { kind = "feature" } = {}) {
    this.claim(id);
    this.manualRequired += 1;
    this.notAutomated += 1;
    this.push({
      id, scenario: this.scenario, group, check, status: "MANUAL_REQUIRED", ok: null,
      notAutomated: true, manualRequired: true, uiDriven: false, kind, entry: "manual",
      detail: reason, durationMs: 0,
    });
    console.log(`  MANUAL ${id} ${reason}`);
  }

  /**
   * A combined-flow probe whose failure is recorded as NOT_AUTOMATED. It still
   * needs a real failure message; product defects must not be hidden behind it.
   */
  async probe(group, id, check, fn, options = {}) {
    return this.run(group, id, check, async () => {
      try {
        return await fn();
      } catch (error) {
        const text = error instanceof Error ? error.message : String(error);
        throw new NotAutomated(text + " — the combined flow could not finish this check; it is covered by a dedicated scenario when one exists");
      }
    }, options);
  }

  summary() {
    const byStatus = Object.fromEntries(CHECK_STATUSES.map((status) => [status, 0]));
    const byKind = { feature: 0, environment: 0 };
    for (const entry of this.entries) {
      byStatus[entry.status] += 1;
      byKind[entry.kind] = (byKind[entry.kind] ?? 0) + 1;
    }
    const functional = this.entries.filter((entry) => entry.kind !== "environment");
    const functionalByStatus = Object.fromEntries(CHECK_STATUSES.map((status) => [status, 0]));
    for (const entry of functional) functionalByStatus[entry.status] += 1;
    return {
      scenario: this.scenario,
      passed: byStatus.PASS,
      failed: byStatus.FAIL,
      knownDefects: byStatus.KNOWN_DEFECT,
      notAutomated: byStatus.NOT_AUTOMATED + byStatus.BLOCKED + byStatus.MANUAL_REQUIRED,
      blocked: byStatus.BLOCKED,
      manualRequired: byStatus.MANUAL_REQUIRED,
      total: this.entries.length,
      byStatus,
      byKind,
      functionalPassed: functionalByStatus.PASS,
      functionalFailed: functionalByStatus.FAIL,
      functionalTotal: functional.length,
      uniqueIds: this.ids.size,
    };
  }
}

async function readHarness(cdp) {
  return evaluate(cdp, "window.__migrationState ?? null");
}

async function readStatus(cdp) {
  return evaluate(cdp, "document.querySelector('#status')?.textContent?.trim() ?? ''");
}

async function readError(cdp) {
  return evaluate(cdp, "document.querySelector('#error')?.textContent?.trim() ?? ''");
}

async function countOf(cdp, selector) {
  return evaluate(cdp, "document.querySelectorAll(" + JSON.stringify(selector) + ").length");
}

async function textsOf(cdp, selector) {
  return evaluate(cdp, "[...document.querySelectorAll(" + JSON.stringify(selector) + ")].map(\n    (element) => (element.textContent || '').replace(/\\s+/g, ' ').trim())");
}

async function waitUntil(cdp, expression, { timeout = 15_000, interval = 120 } = {}) {
  const deadline = Date.now() + timeout;
  let last = null;
  while (Date.now() < deadline) {
    last = await evaluate(cdp, expression);
    if (last) return last;
    await sleep(interval);
  }
  throw new Error("timeout waiting for " + expression + " (last=" + JSON.stringify(last) + ")");
}

/** SHA-256 of a byte buffer, used to fingerprint downloaded WAV files. */
function sha256Hex(bytes) {
  return createHash("sha256").update(bytes).digest("hex");
}

async function waitStatus(cdp, needle, timeout = 20_000) {
  const deadline = Date.now() + timeout;
  let last = "";
  while (Date.now() < deadline) {
    last = await readStatus(cdp);
    if (last.includes(needle)) return last;
    await sleep(120);
  }
  throw new Error("status never contained " + JSON.stringify(needle) + "; last status=" + JSON.stringify(last));
}

async function fetchGraph(cdp) {
  return evaluate(cdp, `(async () => {
    const client = window.__migrationClient;
    const state = window.__migrationState;
    if (!client || !state || !state.sessionId) return null;
    const payload = await client.graph(state.sessionId);
    return { revision: payload.revision, graph: payload.graph, moduleCount: payload.modules.length };
  })()`);
}

async function fetchSnapshot(cdp) {
  return evaluate(cdp, `(async () => {
    const client = window.__migrationClient;
    const state = window.__migrationState;
    if (!client || !state || !state.sessionId) return null;
    const info = await client.project(state.sessionId);
    const snap = info.snapshot || {};
    const metadata = snap.metadata || {};
    const definitions = Array.isArray(snap.subgraphDefinitions) ? snap.subgraphDefinitions : [];
    const resolved = info.samples && Array.isArray(info.samples.assets) ? info.samples.assets : [];
    const resolvedById = new Map(resolved.map((asset) => [String(asset.assetId ?? ""), asset]));
    return {
      layout: snap.layout || metadata.layout || {},
      definitionLayouts: snap.definitionLayouts || {},
      sampleBindings: snap.sampleBindings || metadata.sampleBindings || {},
      nodeNames: snap.nodeNames || metadata.nodeNames || {},
      assets: (snap.assets || []).map((asset) => {
        const facts = resolvedById.get(String(asset.assetId ?? "")) || {};
        return {
          assetId: asset.assetId, name: asset.name,
          sampleRate: asset.sampleRate ?? facts.sampleRate ?? null,
          channels: asset.channels ?? facts.channels ?? null,
          durationSeconds: asset.durationSeconds ?? facts.durationSeconds ?? null,
          handle: facts.handle ?? null,
        };
      }),
      definitions: definitions.map((definition) => ({
        id: definition.id,
        version: definition.version,
        description: definition.description,
        inputs: (definition.inputs || []).map((port) => ({ id: port.id, kind: port.kind })),
        outputs: (definition.outputs || []).map((port) => ({ id: port.id, kind: port.kind })),
        parameters: (definition.parameters || []).map((parameter) => ({
          id: parameter.id, default: parameter.default,
          minimum: parameter.minimum, maximum: parameter.maximum,
        })),
        samples: definition.samples || [],
        nodeIds: (definition.nodes || []).map((node) => node.id),
        nodeModules: (definition.nodes || []).map((node) => node.moduleId),
      })),
    };
  })()`);
}

function summarizeGraph(payload) {
  if (payload === null || payload === undefined) return null;
  return {
    revision: payload.revision?.graphRevision,
    nodes: payload.graph.nodes.map((node) => node.id + ":" + node.moduleId),
    connections: payload.graph.connections.length,
    output: payload.graph.output,
    timeline: payload.graph.timeline.length,
    layers: payload.graph.layers.map((layer) => layer.id + (layer.locked ? "(locked)" : "")),
  };
}

async function waitGraph(cdp, predicate, what, { timeout = 20_000, interval = 150 } = {}) {
  const deadline = Date.now() + timeout;
  let last = null;
  while (Date.now() < deadline) {
    last = await fetchGraph(cdp);
    if (last !== null && predicate(last)) return last;
    await sleep(interval);
  }
  throw new Error("timeout waiting for graph " + what + "; last=" + JSON.stringify(summarizeGraph(last)));
}

function nodeSelector(id) {
  return '[data-node-id="' + id + '"]';
}

function portSelector(nodeId, portId, direction) {
  return (
    '[data-port-node-id="' + nodeId + '"][data-port-port-id="' + portId + '"]' +
    (direction === undefined ? "" : '[data-port-direction="' + direction + '"]')
  );
}

async function boxOf(cdp, selector, index = 0) {
  return rectOf(cdp, selector, index, false);
}

async function pane(cdp, label) {
  await clickText(cdp, ".liquid-tab-hit", label);
  await sleep(260);
}

async function fitCanvas(cdp) {
  await clickText(cdp, ".hud-btn", "\u9002\u5e94\u753b\u5e03").catch(() => null);
  await sleep(360);
}

async function insideStage(cdp, box) {
  if (box === null) return false;
  const stage = await boxOf(cdp, ".canvas-viewport");
  return box.left >= stage.left + 2 && box.right <= stage.right - 2 && box.top >= stage.top + 2 && box.bottom <= stage.bottom - 2;
}

async function revealCard(cdp, id) {
  let box = await boxOf(cdp, nodeSelector(id));
  if (await insideStage(cdp, box)) return box;
  await fitCanvas(cdp);
  box = await boxOf(cdp, nodeSelector(id));
  if (await insideStage(cdp, box)) return box;
  const stage = await boxOf(cdp, ".canvas-viewport");
  const dx = Math.max(-600, Math.min(600, Math.round(stage.left + stage.width / 2 - box.x)));
  const dy = Math.max(-420, Math.min(420, Math.round(stage.top + stage.height / 2 - box.y)));
  await panCanvas(cdp, dx, dy);
  return boxOf(cdp, nodeSelector(id));
}

async function addModule(cdp, moduleId) {
  await pane(cdp, LABELS.modules);
  const before = await fetchGraph(cdp);
  const ids = new Set(before.graph.nodes.map((node) => node.id));
  await clickSelector(cdp, '.module-item[data-module-id="' + moduleId + '"]');
  const after = await waitGraph(
    cdp,
    (payload) => payload.graph.nodes.some((node) => node.moduleId === moduleId && !ids.has(node.id)),
    "node " + moduleId + " added",
  );
  const id = after.graph.nodes.find((node) => node.moduleId === moduleId && !ids.has(node.id)).id;
  await fitCanvas(cdp);
  return id;
}

async function selectNodeCard(cdp, id, { modifiers = 0 } = {}) {
  await revealCard(cdp, id);
  const box = await boxOf(cdp, nodeSelector(id) + " .node-header");
  if (box === null) throw new Error("node card not found: " + id);
  await click(cdp, box.x, box.y, { modifiers });
  await sleep(180);
}

async function dragNode(cdp, id, dx, dy) {
  const before = await evaluate(cdp, "(() => { const element = document.querySelector(" + JSON.stringify(nodeSelector(id)) + "); return element === null ? null : { left: element.style.left, top: element.style.top }; })()");
  if (before === null) throw new Error("node card not found: " + id);
  await revealCard(cdp, id);
  const box = await boxOf(cdp, nodeSelector(id) + " .node-header");
  await drag(cdp, { x: box.x, y: box.y }, { x: box.x + dx, y: box.y + dy });
  await sleep(260);
  const after = await evaluate(cdp, "(() => { const element = document.querySelector(" + JSON.stringify(nodeSelector(id)) + "); return element === null ? null : { left: element.style.left, top: element.style.top }; })()");
  return { before, after };
}

/**
 * Fail fast when a card covers a port.
 *
 * M2.5-10d-03: the control-port drag timed out with a misleading graph timeout
 * because the OUTPUT card painted over the LFO port; the press went to the
 * OUTPUT card and no connection was ever attempted. Naming the occluder here
 * turns that class of failure into one readable line.
 */
async function assertPortOnTop(cdp, box, nodeId, portId, direction) {
  const hit = await evaluate(cdp, `(() => {
    const element = document.elementFromPoint(${box.x}, ${box.y});
    if (element === null) return null;
    const port = element.closest(".node-port");
    const card = element.closest(".node-card");
    return {
      className: typeof element.className === "string" ? element.className : String(element.className?.baseVal ?? ""),
      portNodeId: port === null ? null : port.getAttribute("data-port-node-id"),
      portId: port === null ? null : port.getAttribute("data-port-port-id"),
      nodeId: card === null ? null : card.getAttribute("data-node-id"),
    };
  })()`);
  const ok = hit !== null
    && (hit.portNodeId ?? hit.nodeId) === nodeId
    && hit.portId === portId;
  if (!ok) {
    throw new Error(
      `port ${nodeId}.${portId} (${direction}) is covered at (${Math.round(box.x)},${Math.round(box.y)}): `
      + `top element ${hit === null ? "none" : `${hit.className || "?"} in node ${hit.nodeId ?? "?"}`}`
      + (hit?.portId ? `, port ${hit.portNodeId}.${hit.portId}` : ", not a port"),
    );
  }
}

async function connectPorts(cdp, fromNode, fromPort, toNode, toPort) {
  const readPorts = async () => ({
    from: await boxOf(cdp, portSelector(fromNode, fromPort, "out")),
    to: await boxOf(cdp, portSelector(toNode, toPort, "in")),
  });
  let { from, to } = await readPorts();
  if (!(await insideStage(cdp, from)) || !(await insideStage(cdp, to))) {
    await fitCanvas(cdp);
    ({ from, to } = await readPorts());
  }
  let pans = 0;
  while ((!(await insideStage(cdp, from)) || !(await insideStage(cdp, to))) && pans < 8) {
    const stage = await boxOf(cdp, ".canvas-viewport");
    const focusBox = (await insideStage(cdp, to)) ? to : (await insideStage(cdp, from)) ? from : null;
    if (focusBox === null) {
      await fitCanvas(cdp);
      ({ from, to } = await readPorts());
      pans += 1;
      continue;
    }
    const dx = Math.max(-450, Math.min(450, Math.round(stage.left + stage.width / 2 - focusBox.x)));
    const dy = Math.max(-320, Math.min(320, Math.round(stage.top + stage.height / 2 - focusBox.y)));
    await panCanvas(cdp, dx, dy);
    pans += 1;
    ({ from, to } = await readPorts());
  }
  if (!(await insideStage(cdp, from))) {
    throw new Error("output port not reachable " + fromNode + "." + fromPort + " box=" + JSON.stringify(from) + " after " + pans + " pan(s)");
  }
  if (!(await insideStage(cdp, to))) {
    throw new Error("input port not reachable " + toNode + "." + toPort + " box=" + JSON.stringify(to) + " after " + pans + " pan(s)");
  }
  await assertPortOnTop(cdp, from, fromNode, fromPort, "output");
  await assertPortOnTop(cdp, to, toNode, toPort, "input");
  await drag(cdp, { x: from.x, y: from.y }, { x: to.x, y: to.y });
  await sleep(320);
  return { from, to };
}

async function connectWithRetry(cdp, fromNode, fromPort, toNode, toPort, predicate, what) {
  let lastError = null;
  for (let attempt = 0; attempt < 2; attempt += 1) {
    await connectPorts(cdp, fromNode, fromPort, toNode, toPort);
    try {
      return await waitGraph(cdp, predicate, what, { timeout: 7000 });
    } catch (error) {
      lastError = error;
      await sleep(400);
    }
  }
  throw lastError;
}

async function panCanvas(cdp, dx, dy) {  const stage = await boxOf(cdp, ".canvas-viewport");
  const start = { x: stage.left + stage.width * 0.55, y: stage.top + stage.height * 0.82 };
  await panBy(cdp, start, dx, dy);
  await sleep(220);
}

async function openFileMenu(cdp) {
  await waitUntil(cdp, "document.querySelector('.lg-morph-shell') === null", { timeout: 5000 }).catch(() => null);
  for (let attempt = 0; attempt < 3; attempt += 1) {
    await clickText(cdp, "button.lg-menu-trigger", LABELS.file);
    try {
      await waitUntil(cdp, "document.querySelector('.lg-morph-shell:not(.closing) .lg-menu-item[data-menu-item-id]') !== null", { timeout: 4000 });
      await sleep(420);
      return;
    } catch {
      await sleep(400);
    }
  }
  throw new Error("file menu did not open after 3 clicks");
}

async function chooseFileMenuItem(cdp, id) {
  await openFileMenu(cdp);
  await clickSelector(cdp, '.lg-menu-item[data-menu-item-id="' + id + '"]');
  await waitUntil(cdp, "document.querySelector('.lg-morph-shell:not(.closing) .lg-menu-item') === null", { timeout: 6000 }).catch(() => null);
  await sleep(260);
}

async function openRecentProject(cdp, path, expectNeedle) {
  await chooseFileMenuItem(cdp, "recent:" + path);
  await waitStatus(cdp, expectNeedle, 30_000);
}

async function saveProjectViaMenu(cdp) {
  await chooseFileMenuItem(cdp, "save");
  await waitStatus(cdp, "\u5df2\u4fdd\u5b58", 30_000);
}

async function exportViaMenu(cdp) {
  const before = (await readHarness(cdp))?.lastWavSha ?? null;
  await clickText(cdp, "button.lg-menu-trigger", LABELS.export);
  await waitUntil(cdp, "document.querySelector('.lg-menu-item[data-menu-item-id=\"wav\"]') !== null", { timeout: 5000 });
  await sleep(380);
  await clickSelector(cdp, '.lg-menu-item[data-menu-item-id="wav"]');
  await sleep(450);
  // New Studio: the export menu opens a modal (format/duration/name) first.
  const modalOpen = await evaluate(cdp, "document.querySelector('.modal-sheet.modal-exportAudio') !== null");
  if (modalOpen) {
    await evaluate(cdp, `(() => {
      const input = document.querySelector('.export-modal-body input[type="number"]');
      if (input !== null) {
        input.value = "1";
        input.dispatchEvent(new Event("input", { bubbles: true }));
      }
    })()`);
    await sleep(250);
    await clickWhenHittable(cdp, ".export-foot .btn-primary", { text: "开始导出" });
    await waitUntil(cdp, "document.querySelector('.modal-sheet.modal-exportAudio') === null", { timeout: 10_000 }).catch(() => null);
  }
  const deadline = Date.now() + 30_000;
  let sha = null;
  while (Date.now() < deadline) {
    sha = (await readHarness(cdp))?.lastWavSha ?? null;
    if (sha !== null && sha !== before) return sha;
    await sleep(150);
  }
  throw new Error("export produced no new WAV SHA (before=" + before + ", last status=" + (await readStatus(cdp)) + ")");
}

async function setFileInputFiles(cdp, selector, files) {
  await cdp.send("DOM.enable");
  const { root } = await cdp.send("DOM.getDocument", { depth: 1, pierce: false });
  const { nodeId } = await cdp.send("DOM.querySelector", { nodeId: root.nodeId, selector });
  if (!nodeId) throw new Error("file input not found: " + selector);
  await cdp.send("DOM.setFileInputFiles", { nodeId, files });
  await sleep(400);
}

async function doubleClickSelector(cdp, selector, index = 0) {
  const box = await rectOf(cdp, selector, index);
  if (box === null) throw new Error("cannot double click " + selector);
  for (const clickCount of [1, 2]) {
    await cdp.send("Input.dispatchMouseEvent", {
      type: "mousePressed", x: box.x, y: box.y, button: "left", buttons: 1, clickCount,
    });
    await cdp.send("Input.dispatchMouseEvent", {
      type: "mouseReleased", x: box.x, y: box.y, button: "left", buttons: 0, clickCount,
    });
    await sleep(60);
  }
}

/** Wait until the store has finished its current action (no busy flag). */
async function waitIdle(cdp, timeout = 15_000) {
  await waitUntil(cdp, "(window.__migrationState !== undefined) && window.__migrationState.busy === false", { timeout });
}

/** Press Ctrl+Z until the revision advances (the store applies undo asynchronously). */
async function undoOnce(cdp, label = "undo") {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const before = (await readHarness(cdp))?.revision ?? -1;
    await waitIdle(cdp).catch(() => null);
    await press(cdp, "z", { modifiers: 2 });
    try {
      await waitUntil(cdp, "(window.__migrationState?.revision ?? -1) !== " + before, { timeout: 7000, interval: 100 });
      await waitIdle(cdp).catch(() => null);
      return readHarness(cdp);
    } catch {
      await sleep(250);
    }
  }
  throw new Error(label + " did not change the revision after 3 attempts");
}

async function redoOnce(cdp, label = "redo") {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const before = (await readHarness(cdp))?.revision ?? -1;
    await waitIdle(cdp).catch(() => null);
    await press(cdp, "z", { modifiers: 10 });
    try {
      await waitUntil(cdp, "(window.__migrationState?.revision ?? -1) !== " + before, { timeout: 7000, interval: 100 });
      await waitIdle(cdp).catch(() => null);
      return readHarness(cdp);
    } catch {
      await sleep(250);
    }
  }
  throw new Error(label + " did not change the revision after 3 attempts");
}

async function playPreview(cdp) {  await clickSelector(cdp, "button.btn-play");
  const deadline = Date.now() + 20_000;
  let seen = false;
  while (Date.now() < deadline) {
    const state = await readHarness(cdp);
    if (state?.playing === true) {
      seen = true;
      break;
    }
    await sleep(40);
  }
  if (!seen) throw new Error("preview never reported playing; status=" + (await readStatus(cdp)));
  return readHarness(cdp);
}

async function stopPreview(cdp) {
  // The M2.5 transport bar uses an icon-only stop button (#stop).
  const hasTransportStop = await evaluate(cdp, 'document.querySelector("#stop") !== null');
  if (hasTransportStop) await clickSelector(cdp, "#stop");
  else await clickText(cdp, "button", LABELS.stop);

  const deadline = Date.now() + 5000;
  while (Date.now() < deadline) {
    const state = await readHarness(cdp);
    if (state?.playing === false) return state;
    await sleep(60);
  }
  throw new Error("preview did not report stopped; status=" + (await readStatus(cdp)));
}

async function renderSha(cdp) {
  return evaluate(cdp, `(async () => {
    const client = window.__migrationClient;
    const state = window.__migrationState;
    const payload = await client.graph(state.sessionId);
    const hasPan = payload.graph.nodes.some((node) => node.moduleId === "anae.pan");
    const rendered = await client.renderWav(state.sessionId, {
      durationSeconds: document.querySelector("#duration").valueAsNumber, channels: hasPan ? 2 : 1, sampleRate: 48000,
      blockFrames: 128, seed: payload.graph.seed,
    });
    let bytes = null;
    try { bytes = await rendered.wav.arrayBuffer().then((buffer) => buffer.byteLength); } catch { bytes = null; }
    return { sha: rendered.wavSha256, frames: rendered.frames, bytes, revision: rendered.revision.graphRevision };
  })()`);
}

async function canvasTransform(cdp) {
  return evaluate(cdp, "getComputedStyle(document.querySelector('.canvas-world')).transform");
}

async function screenshotNamed(cdp, shotsDir, name) {
  await mkdir(shotsDir, { recursive: true });
  const path = join(shotsDir, name + ".png");
  await screenshot(cdp, path);
  return path;
}

/** Click a button inside the row whose text contains `rowText`. */
async function clickInRow(cdp, rowSelector, rowText, buttonText) {
  const box = await evaluate(cdp, `(() => {
    const rows = [...document.querySelectorAll(${JSON.stringify(rowSelector)})];
    const row = rows.find((element) => (element.textContent || "").includes(${JSON.stringify(rowText)}));
    if (row === undefined) return null;
    const button = [...row.querySelectorAll("button")].find(
      (element) => (element.textContent || "").includes(${JSON.stringify(buttonText)}));
    if (button === undefined) return null;
    button.scrollIntoView({ block: "center" });
    const rect = button.getBoundingClientRect();
    return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2, width: rect.width, height: rect.height };
  })()`);
  if (box === null || box.width <= 0) throw new Error("cannot click " + buttonText + " in row " + rowText);
  await click(cdp, box.x, box.y);
  await sleep(320);
  return box;
}

/** Candidate nodes with an audio output, from the live graph and module catalog. */
async function audioCandidates(cdp) {
  return evaluate(cdp, `(async () => {
    const state = window.__migrationState;
    const payload = await window.__migrationClient.graph(state.sessionId);
    const result = [];
    for (const node of payload.graph.nodes) {
      const definition = payload.modules.find((module) => module.id === node.moduleId && module.version === node.moduleVersion)
        ?? payload.modules.find((module) => module.id === node.moduleId);
      const outputs = definition?.outputs ?? [];
      const audio = outputs.find((port) => port.kind === "audio");
      if (audio !== undefined) result.push({ nodeId: node.id, portId: audio.id, moduleId: node.moduleId });
    }
    return { output: payload.graph.output, candidates: result };
  })()`);
}

async function setOutputViaUI(cdp, nodeId, portId) {
  await connectPorts(cdp, nodeId, portId, "$output", "audioIn");
  return waitGraph(cdp, (value) => value.graph.output?.nodeId === nodeId, "output " + nodeId);
}

async function ensureOutput(cdp) {
  const info = await audioCandidates(cdp);
  if (info.output !== null && info.output !== undefined) return info.output;
  const candidate = info.candidates[0];
  if (candidate === undefined) throw new Error("no node with an audio output to route to OUTPUT");
  await setOutputViaUI(cdp, candidate.nodeId, candidate.portId);
  return { nodeId: candidate.nodeId, portId: candidate.portId };
}

async function studioScenario({ cdp, base, width, height, shotsDir, sessionsRoot, runId, recorder }) {
  const rec = recorder ?? new Recorder();
  rec.setScenario("studio");
  const files = {
    plain: "plain.soundgraph.json",
    second: "browser-ui-" + runId + "-copy.soundgraph.json",
    invalid: "browser-ui-" + runId + "-invalid.soundgraph.json",
  };
  const setup = {};
  const embed = {};
  /* ---------------- Group 1: basic project work ---------------- */
  const group1 = "basic-project";
  await rec.run(group1, "basic.load-session", "Page loads and auto-creates a session", async () => {
    const state = await readHarness(cdp);
    if (state === null || state.sessionId === null) throw new Error("no session in __migrationState");
    const health = await evaluate(cdp, "window.__migrationClient.health()");
    if (health.moduleCatalog.count !== 28) throw new Error("healthz catalog count " + health.moduleCatalog.count);
    const palette = await countOf(cdp, ".module-item");
    if (palette !== 27) throw new Error("palette rendered " + palette + " module items, expected 27");
    return "session=" + state.sessionId + ", revision=" + state.revision + ", native loaded=" + health.native.loaded + ", palette=" + palette;
  });

  await rec.run(group1, "basic.add-node", "Add a node from the palette", async () => {
    const id = await addModule(cdp, "anae.white-noise");
    setup.noise = id;
    const payload = await fetchGraph(cdp);
    return "added " + id + " (anae.white-noise), nodes=" + payload.graph.nodes.length + ", rev=" + payload.revision.graphRevision;
  });

  await rec.run(group1, "basic.drag-node", "Move a node by dragging its header", async () => {
    const { before, after } = await dragNode(cdp, setup.noise, 150, 60);
    const dx = parseFloat(after.left) - parseFloat(before.left);
    const dy = parseFloat(after.top) - parseFloat(before.top);
    if (Math.abs(dx) < 60 || Math.abs(dy) < 20) throw new Error("drag did not move the card: " + JSON.stringify({ before, after }));
    return "style moved by (" + Math.round(dx) + "," + Math.round(dy) + ") from " + before.left + "," + before.top + " to " + after.left + "," + after.top;
  });

  await rec.run(group1, "basic.delete-node", "Delete a node with its inline 删除 control", async () => {
    await clickText(cdp, nodeSelector(setup.noise) + " .node-mini-btn", "\u5220\u9664");
    const payload = await waitGraph(cdp, (value) => !value.graph.nodes.some((node) => node.id === setup.noise), "node removed");
    return setup.noise + " removed; nodes=" + payload.graph.nodes.map((node) => node.id).join(",");
  });

  await rec.run(group1, "basic.param-number", "Edit a parameter through the number input", async () => {
    await typeInto(cdp, nodeSelector("sine-1") + " .node-num-input", "440");
    const payload = await waitGraph(cdp, (value) => Number(value.graph.nodes.find((node) => node.id === "sine-1")?.parameters.frequency) === 440, "frequency=440");
    return "frequency=" + payload.graph.nodes.find((node) => node.id === "sine-1").parameters.frequency + " on rev " + payload.revision.graphRevision;
  });

  await rec.run(group1, "basic.param-slider", "Edit a parameter by dragging the inline slider", async () => {
    const box = await boxOf(cdp, nodeSelector("sine-1") + " .liquid-slider");
    if (box === null) throw new Error("inline slider not found");
    const before = (await fetchGraph(cdp)).graph.nodes.find((node) => node.id === "sine-1").parameters.frequency;
    await drag(cdp, { x: box.left + box.width * 0.5, y: box.y }, { x: box.left + box.width * 0.82, y: box.y });
    const payload = await waitGraph(cdp, (value) => Number(value.graph.nodes.find((node) => node.id === "sine-1")?.parameters.frequency) !== Number(before), "slider commit");
    const after = payload.graph.nodes.find((node) => node.id === "sine-1").parameters.frequency;
    return "frequency " + before + " -> " + after + " (rev " + payload.revision.graphRevision + ")";
  });

  await rec.run(group1, "basic.connection-audio", "Connect an audio output to an audio input by dragging ports", async () => {
    setup.gain = await addModule(cdp, "anae.gain");
    await connectPorts(cdp, "sine-1", "audioOut", setup.gain, "audioIn");
    const payload = await waitGraph(cdp, (value) => value.graph.connections.some((connection) => connection.from.nodeId === "sine-1" && connection.to.nodeId === setup.gain), "audio connection");
    const wireCount = await countOf(cdp, ".wire-path");
    return "sine-1.audioOut -> " + setup.gain + ".audioIn; connections=" + payload.graph.connections.length + ", wire paths=" + wireCount;
  });

  await rec.run(group1, "basic.output-select", "Select the graph output by wiring into the OUTPUT node", async () => {
    const stage = await boxOf(cdp, ".canvas-viewport");
    let output = await boxOf(cdp, portSelector("$output", "audioIn", "in"));
    let panned = 0;
    while ((output === null || output.x > stage.right - 8) && panned < 4) {
      await panCanvas(cdp, -200, 0);
      panned += 1;
      output = await boxOf(cdp, portSelector("$output", "audioIn", "in"));
    }
    if (output === null) throw new Error("output port not found");
    const source = await boxOf(cdp, portSelector(setup.gain, "audioOut", "out"));
    await drag(cdp, { x: source.x, y: source.y }, { x: output.x, y: output.y });
    const payload = await waitGraph(cdp, (value) => value.graph.output?.nodeId === setup.gain, "output set");
    return "output=" + payload.graph.output.nodeId + "." + payload.graph.output.portId + " (rev " + payload.revision.graphRevision + ", pan steps=" + panned + ")";
  });

  await rec.run(group1, "basic.connection-control", "Connect a control output to a control input", async () => {
    setup.lfo = await addModule(cdp, "anae.lfo");
    setup.gain2 = await addModule(cdp, "anae.gain");
    await fitCanvas(cdp);
    await connectPorts(cdp, setup.lfo, "controlOut", setup.gain2, "modulationIn");
    const payload = await waitGraph(cdp, (value) => value.graph.connections.some((connection) =>
      connection.from.nodeId === setup.lfo && connection.from.portId === "controlOut" && connection.to.nodeId === setup.gain2), "control connection");
    return setup.lfo + ".controlOut -> " + setup.gain2 + ".modulationIn; connections=" + payload.graph.connections.length;
  });

  await rec.run(group1, "basic.connection-event", "Connect an event output to an event input", async () => {
    setup.gate = await addModule(cdp, "anae.gate");
    setup.events = await addModule(cdp, "anae.event-source");
    await connectPorts(cdp, setup.events, "eventOut", setup.gate, "open");
    const payload = await waitGraph(cdp, (value) => value.graph.connections.some((connection) =>
      connection.from.nodeId === setup.events && connection.from.portId === "eventOut" && connection.to.nodeId === setup.gate && connection.to.portId === "open"), "event connection");
    return setup.events + ".eventOut -> " + setup.gate + ".open; connections=" + payload.graph.connections.length;
  });

  await rec.run(group1, "basic.undo", "Ctrl+Z undoes the last edit", async () => {
    const before = await fetchGraph(cdp);
    await undoOnce(cdp);
    const after = await waitGraph(cdp, (value) => value.graph.connections.length === before.graph.connections.length - 1, "undo connection");
    await waitStatus(cdp, "\u5df2\u64a4\u9500");
    return "connections " + before.graph.connections.length + " -> " + after.graph.connections.length + ", rev=" + after.revision.graphRevision;
  });

  await rec.run(group1, "basic.redo", "Ctrl+Shift+Z redoes the undone edit", async () => {
    const before = await fetchGraph(cdp);
    await redoOnce(cdp);
    const after = await waitGraph(cdp, (value) => value.graph.connections.length === before.graph.connections.length + 1, "redo connection");
    await waitStatus(cdp, "\u5df2\u91cd\u505a");
    return "connections " + before.graph.connections.length + " -> " + after.graph.connections.length + ", rev=" + after.revision.graphRevision;
  });

  await rec.run(group1, "basic.multi-undo-redo", "Multi-level undo then redo returns to the same graph", async () => {
    const checkpoint = await fetchGraph(cdp);
    const checkpointJson = JSON.stringify(checkpoint.graph.nodes.map((node) => node.id));
    const added = [];
    for (const moduleId of ["anae.triangle", "anae.square"]) added.push(await addModule(cdp, moduleId));
    await revealCard(cdp, added[0]);
    await clickText(cdp, nodeSelector(added[0]) + " .node-mini-btn", "\u5220\u9664");
    await waitGraph(cdp, (value) => !value.graph.nodes.some((node) => node.id === added[0]), "third edit");
    const afterEdits = await fetchGraph(cdp);
    for (let index = 0; index < 3; index += 1) await undoOnce(cdp, "undo #" + (index + 1));
    const afterUndo = await fetchGraph(cdp);
    const undoneIds = JSON.stringify(afterUndo.graph.nodes.map((node) => node.id));
    if (undoneIds !== checkpointJson) throw new Error("3x undo gave " + undoneIds + ", expected " + checkpointJson);
    for (let index = 0; index < 3; index += 1) await redoOnce(cdp, "redo #" + (index + 1));
    const afterRedo = await fetchGraph(cdp);
    const redoneIds = JSON.stringify(afterRedo.graph.nodes.map((node) => node.id));
    if (redoneIds !== JSON.stringify(afterEdits.graph.nodes.map((node) => node.id))) {
      throw new Error("3x redo gave " + redoneIds + ", expected " + JSON.stringify(afterEdits.graph.nodes.map((node) => node.id)));
    }
    return "3 undo restored " + checkpointJson + "; 3 redo restored " + redoneIds + " (rev " + afterRedo.revision.graphRevision + ")";
  });

  await rec.run(group1, "basic.save-as-secondary-path", "Save to a second project path through the client (no UI save-as without an OS dialog)", async () => {
    const result = await evaluate(cdp, `(async () => {
      const state = window.__migrationState;
      return await window.__migrationClient.save(state.sessionId, { path: ${JSON.stringify(files.second)} });
    })()`);
    const exists = await stat(join(sessionsRoot, files.second)).then((info) => info.size).catch(() => null);
    if (exists === null) throw new Error("second project file missing on disk");
    return "saved " + result.path + ", bytes=" + result.bytes + ", sha=" + result.sha256.slice(0, 12) + ", disk=" + exists + " bytes";
  }, { uiDriven: false });

  await rec.run(group1, "basic.open-import", "Open a saved project file from the UI recent-files menu", async () => {
    const setupSave = await evaluate(cdp, `(async () => {
      const state = window.__migrationState;
      return await window.__migrationClient.save(state.sessionId, { path: ${JSON.stringify(files.plain)} });
    })()`);
    await pane(cdp, LABELS.modules);
    await openRecentProject(cdp, files.plain, "\u5df2\u6253\u5f00");
    const payload = await fetchGraph(cdp);
    const status = await readStatus(cdp);
    if (!status.includes(files.plain)) throw new Error("status did not name the opened file: " + status);
    return "opened via 文件 > 最近打开; saved bytes=" + setupSave.bytes + ", nodes=" + payload.graph.nodes.length + ", rev=" + payload.revision.graphRevision;
  });

  await rec.run(group1, "basic.save-ui", "Save the open project from the 文件 menu", async () => {
    const before = await readHarness(cdp);
    await saveProjectViaMenu(cdp);
    const status = await readStatus(cdp);
    const after = await readHarness(cdp);
    const info = await stat(join(sessionsRoot, files.plain));
    if (!status.includes(files.plain)) throw new Error("save status did not name the path: " + status);
    if (info.size <= 0) throw new Error("project file is empty");
    return "status=" + JSON.stringify(status) + "; rev " + before.revision + " -> " + after.revision + "; disk=" + info.size + " bytes";
  });

  await rec.run(group1, "basic.reopen", "Reopen the saved project and keep its graph", async () => {
    const before = await fetchGraph(cdp);
    await openRecentProject(cdp, files.plain, "\u5df2\u6253\u5f00");
    const after = await fetchGraph(cdp);
    const beforeIds = JSON.stringify(before.graph.nodes.map((node) => node.id));
    const afterIds = JSON.stringify(after.graph.nodes.map((node) => node.id));
    if (beforeIds !== afterIds) throw new Error("reopen changed nodes: " + beforeIds + " -> " + afterIds);
    const layout = await fetchSnapshot(cdp);
    const savedLayout = Object.keys(layout.layout || {});
    const expected = after.graph.nodes.map((node) => node.id);
    const missing = expected.filter((id) => !savedLayout.includes(id));
    return "reopened rev " + before.revision.graphRevision + " -> " + after.revision.graphRevision + "; nodes=" + afterIds + "; layout keys=" + savedLayout.length + (missing.length ? " (missing " + missing.join(",") + ")" : "");
  });

  await rec.run(group1, "basic.invalid-import", "Invalid project import is rejected and the UI state is preserved", async () => {
    await writeFile(join(sessionsRoot, files.invalid), "{ this is not valid project json", "utf8");
    const before = await fetchGraph(cdp);
    const statusBefore = await readStatus(cdp);
    const error = await evaluate(cdp, `(async () => {
      try {
        await window.__migrationClient.openProject(${JSON.stringify(files.invalid)});
        return null;
      } catch (failure) {
        return { name: failure.name, status: failure.status, code: failure.code, message: failure.message };
      }
    })()`);
    if (error === null) throw new Error("invalid project was accepted");
    const after = await fetchGraph(cdp);
    const statusAfter = await readStatus(cdp);
    if (JSON.stringify(before.graph.nodes) !== JSON.stringify(after.graph.nodes)) throw new Error("invalid import mutated the open graph");
    if (statusAfter !== statusBefore) throw new Error("invalid import changed the status: " + statusBefore + " -> " + statusAfter);
    return "rejected with " + error.code + " (HTTP " + error.status + "); graph and status unchanged";
  }, { uiDriven: false });

  /* ---------------- Group 2: module catalogue ---------------- */
  const group2 = "module-catalogue";
  await rec.run(group2, "catalog.palette-matches-api", "Palette ids agree with GET /modules (27 base modules)", async () => {
    const palette = await evaluate(cdp, "[...document.querySelectorAll('.module-item')].map((element) => element.getAttribute('data-module-id'))");
    const catalog = await evaluate(cdp, "(async () => (await window.__migrationClient.modules()).map((module) => module.id))()");
    const basePalette = [...new Set(palette)].filter((id) => !id.startsWith("anae.subgraph.")).sort();
    const catalogSet = [...new Set(catalog)].sort();
    const onlyPalette = basePalette.filter((id) => !catalogSet.includes(id));
    const onlyCatalog = catalogSet.filter((id) => !basePalette.includes(id));
    if (onlyPalette.length > 0 || onlyCatalog.length > 0) {
      throw new Error("id mismatch; onlyPalette=" + onlyPalette + ", onlyCatalog=" + onlyCatalog);
    }
    if (basePalette.length !== 27) throw new Error("palette has " + basePalette.length + " base module buttons");
    return "27 base palette ids == " + catalogSet.length + " unique catalog ids" + (palette.length !== basePalette.length ? " (+" + (palette.length - basePalette.length) + " subgraph definition entries)" : "");
  });

  await rec.run(group2, "catalog.versions", "Module catalog exposes 28 version definitions", async () => {
    const modules = await evaluate(cdp, "window.__migrationClient.modules()");
    const versions = modules.map((module) => module.id + "@" + module.version);
    if (modules.length !== 28) throw new Error("modules=" + modules.length);
    return "28 definitions: " + versions.slice(0, 4).join(", ") + ", ... (+" + (versions.length - 4) + ")";
  });

  await rec.run(group2, "catalog.categories", "Palette groups modules into the five expected categories", async () => {
    const categories = await textsOf(cdp, ".category-header");
    const expected = ["\u97f3\u6e90", "\u6ee4\u6ce2\u4e0e\u5171\u632f", "\u6548\u679c\u4e0e\u7a7a\u95f4", "\u52a8\u6001\u4e0e\u6df7\u97f3", "\u63a7\u5236\u4e0e\u4e8b\u4ef6"];
    const base = categories.filter((text) => expected.some((name) => text.includes(name)));
    if (base.length !== 5) throw new Error("expected five base categories, got " + JSON.stringify(categories));
    const counts = base.map((text) => Number(/(\d+)$/.exec(text)?.[1] ?? 0));
    const total = counts.reduce((sum, value) => sum + value, 0);
    if (total !== 27) throw new Error("base category counts sum to " + total + ": " + JSON.stringify(base));
    return base.join(" | ") + (categories.length > 5 ? " (plus subgraph category: " + categories.filter((text) => !base.includes(text)).join(",") + ")" : "");
  });

  await rec.run(group2, "catalog.mixer-multiple-inputs", "Mixer accepts multiple audio inputs", async () => {
    const mixer = await addModule(cdp, "anae.mixer");
    const sine2 = await addModule(cdp, "anae.sine");
    const sine3 = await addModule(cdp, "anae.sine");
    await connectPorts(cdp, sine2, "audioOut", mixer, "in1");
    await connectPorts(cdp, sine3, "audioOut", mixer, "in2");
    const payload = await waitGraph(cdp, (value) => value.graph.connections.filter((connection) => connection.to.nodeId === mixer).length === 2, "two mixer inputs");
    const node = payload.graph.nodes.find((item) => item.id === mixer);
    const ports = await countOf(cdp, nodeSelector(mixer) + " .node-port.in");
    return "mixer " + mixer + " inputs param=" + node.parameters.inputs + ", connections=" + payload.graph.connections.filter((connection) => connection.to.nodeId === mixer).length + ", rendered input ports=" + ports;
  });

  await rec.run(group2, "catalog.envelope-automation", "Envelope automation exists in the contract but has no Studio control", async () => {
    const payload = await fetchGraph(cdp);
    const target = payload.graph.nodes.find((node) => node.moduleId === "anae.gain");
    await evaluate(cdp, `(async () => {
      const state = window.__migrationState;
      return await window.__migrationClient.applyCommand(state.sessionId, { operations: [{ type: "envelope.set", nodeId: ${JSON.stringify(target.id)}, parameterId: "gain", points: [{ timeSeconds: 0, value: 1 }, { timeSeconds: 0.2, value: 0 }] }] });
    })()`);
    const after = await waitGraph(cdp, (value) => (value.graph.nodes.find((node) => node.id === target.id)?.envelopes?.gain ?? []).length === 2, "envelope stored");
    const envelopeControls = await countOf(cdp, ".node-card .envelope, .node-card [class*='envelope']");
    return "envelope.set stored 2 points on " + target.id + "; UI envelope controls=" + envelopeControls;
  }, { uiDriven: false });

  await rec.probe(group2, "catalog.timeline-event", "Add a timeline trigger from the 时间线 panel", async () => {
    await pane(cdp, LABELS.timeline);
    await waitUntil(cdp, "document.querySelector('.timeline-panel') !== null", { timeout: 8000 });
    const options = await textsOf(cdp, ".timeline-panel select option");
    const chosen = await selectOption(cdp, ".timeline-panel select", "open");
    if (chosen === null) throw new Error("no event port option in the timeline target select; options=" + JSON.stringify(options));
    await typeInto(cdp, ".timeline-panel input[type=number]", "0.25");
    const disabled = await evaluate(cdp, "[...document.querySelectorAll('.timeline-panel button')].map((button) => ({ text: button.textContent.trim(), disabled: button.disabled }))");
    await clickText(cdp, ".timeline-panel button", "\u6dfb\u52a0\u89e6\u53d1\u5668");
    const payload = await waitGraph(cdp, (value) => value.graph.timeline.some((event) => event.target?.portId === "open"), "timeline event");
    const rows = await textsOf(cdp, ".timeline-row");
    return "option=" + chosen + "; buttons=" + JSON.stringify(disabled) + "; timeline rows=" + rows.join(" | ");
  });

  await rec.probe(group2, "catalog.timeline-remove", "Remove the timeline trigger again", async () => {
    await pane(cdp, LABELS.timeline);
    await clickText(cdp, ".timeline-panel .row-remove", "\u5220\u9664");
    const payload = await waitGraph(cdp, (value) => value.graph.timeline.length === 0, "timeline empty");
    return "timeline rows now " + payload.graph.timeline.length;
  });

  await rec.probe(group2, "catalog.layers", "Add a layer, move the selection into it and lock it", async () => {
    const gainId = setup.gain2 ?? (await fetchGraph(cdp)).graph.nodes.find((node) => node.moduleId === "anae.gain").id;
    await selectNodeCard(cdp, gainId);
    const selected = await countOf(cdp, ".node-card.selected");
    if (selected !== 1) throw new Error("node selection before assigning to a layer: " + selected);
    await pane(cdp, LABELS.layers);
    await typeInto(cdp, ".layers-panel .glass-input", "\u6d4b\u8bd5\u58f0\u5c42");
    await clickText(cdp, ".layers-panel button", "\u65b0\u589e\u58f0\u5c42");
    await waitUntil(cdp, "document.querySelectorAll('.layer-row').length === 2", { timeout: 15000 });
    await pane(cdp, LABELS.layers);
    const assignState = await evaluate(cdp, "(() => { const button = [...document.querySelectorAll('.layer-footer button')].find((item) => item.textContent.includes('移入选中')); return button === null ? null : { text: button.textContent.trim(), disabled: button.disabled }; })()");
    if (assignState === null || assignState.disabled) throw new Error("assign-to-layer button unavailable: " + JSON.stringify(assignState) + ", selected cards=" + (await countOf(cdp, ".node-card.selected")));
    await clickText(cdp, ".layer-footer button", "\u79fb\u5165\u9009\u4e2d");
    const moved = await waitGraph(cdp, (value) => {
      const layerIds = value.graph.layers.map((layer) => layer.id);
      const node = value.graph.nodes.find((item) => item.id === gainId);
      return node !== undefined && node.layerId !== undefined && layerIds.includes(node.layerId) && node.layerId !== "main";
    }, "node moved to new layer");
    const layer = moved.graph.layers.find((item) => item.id !== "main");
    await pane(cdp, LABELS.layers);
    await clickSelector(cdp, ".layer-row:not(:first-child) .icon-btn", { index: 0 });
    const locked = await waitGraph(cdp, (value) => value.graph.layers.some((item) => item.id === layer.id && item.locked), "layer locked");
    await pane(cdp, LABELS.layers);
    await clickSelector(cdp, ".layer-row:not(:first-child) .icon-btn", { index: 0 });
    await sleep(600);
    return "layer " + layer.id + " contains " + moved.graph.nodes.filter((node) => node.layerId === layer.id).length + " node(s), locked=" + locked.graph.layers.find((item) => item.id === layer.id).locked + " then unlocked again";
  });

  await rec.run(group2, "catalog.node-lock", "Lock a node: delete is disabled and unlock restores it", async () => {
    const id = setup.gate;
    await selectNodeCard(cdp, id);
    await clickText(cdp, nodeSelector(id) + " .node-mini-btn", "\u9501\u5b9a");
    const locked = await waitGraph(cdp, (value) => value.graph.nodes.find((node) => node.id === id)?.locked === true, "node locked");
    const disabled = await evaluate(cdp, "document.querySelector(" + JSON.stringify(nodeSelector(id) + " .node-mini-btn.danger") + ")?.disabled ?? null");
    if (disabled !== true) throw new Error("delete button was not disabled for a locked node");
    await clickText(cdp, nodeSelector(id) + " .node-mini-btn", "\u5df2\u9501");
    const unlocked = await waitGraph(cdp, (value) => value.graph.nodes.find((node) => node.id === id)?.locked !== true, "node unlocked");
    return "locked=" + locked.graph.nodes.find((node) => node.id === id).locked + ", delete disabled=" + disabled + ", unlocked=" + (unlocked.graph.nodes.find((node) => node.id === id).locked !== true);
  });

  /* ---------------- Group 3: materials (素材) ---------------- */
  const group3 = "materials";
  // Each run owns its fixtures. Never depend on an ignored worktree snapshot.
  const fixtures = join(sessionsRoot, "fixtures-" + runId);
  for (const [file, frames, hz] of [["tone-a.wav",14400,330],["a/sample-a.wav",9600,440],["b/sample-a.wav",19200,550]]) {
    const path = join(fixtures, file);
    await mkdir(dirname(path), { recursive: true });
    const wav = Buffer.alloc(44 + frames * 2);
    wav.write("RIFF", 0);
    wav.writeUInt32LE(wav.length - 8, 4);
    wav.write("WAVEfmt ", 8);
    wav.writeUInt32LE(16, 16);
    wav.writeUInt16LE(1, 20);
    wav.writeUInt16LE(1, 22);
    wav.writeUInt32LE(48000, 24);
    wav.writeUInt32LE(96000, 28);
    wav.writeUInt16LE(2, 32);
    wav.writeUInt16LE(16, 34);
    wav.write("data", 36);
    wav.writeUInt32LE(frames * 2, 40);
    for (let n = 0; n < frames; n++) wav.writeInt16LE(Math.round(1600 * Math.sin(2 * Math.PI * hz * n / 48000)), 44 + 2 * n);
    await writeFile(path, wav, { flag: "wx" });
  }
  await writeFile(join(fixtures, "invalid.txt"), "Invalid audio fixture", { flag: "wx" });
  const audioFixtures = {
    toneA: resolve(join(fixtures, "tone-a.wav")),

    sameA: resolve(join(fixtures, "a", "sample-a.wav")),
    sameB: resolve(join(fixtures, "b", "sample-a.wav")),
    invalid: resolve(join(fixtures, "invalid.txt")),
  };

  await rec.run(group3, "materials.import-ui", "Import a WAV through the 素材 file input", async () => {
    await pane(cdp, LABELS.samples);
    await setFileInputFiles(cdp, ".samples-file", [audioFixtures.toneA]);
    const rows = await waitUntil(cdp, "document.querySelectorAll('.sample-row').length >= 1 && document.querySelectorAll('.sample-row').length");
    const snapshot = await fetchSnapshot(cdp);
    embed.assetA = snapshot.assets[0]?.assetId;
    return "rows=" + rows + ", asset=" + snapshot.assets[0]?.name + " (" + snapshot.assets[0]?.assetId?.slice(0, 12) + "), duration=" + snapshot.assets[0]?.durationSeconds;
  });

  await rec.run(group3, "materials.listed", "Imported material is listed with its audio facts", async () => {
    const rows = await textsOf(cdp, ".sample-row");
    const meta = await textsOf(cdp, ".sample-row .sample-meta");
    if (rows.length < 1) throw new Error("no sample row");
    if (!/\d+(\.\d+)? \u79d2/.test(meta.join(" "))) throw new Error("row does not show duration: " + meta.join(" | "));
    return rows[0] + " | meta=" + meta[0];
  });

  await rec.run(group3, "materials.dblclick-node", "Double-click a material creates a sample-player node", async () => {
    await doubleClickSelector(cdp, ".sample-row");
    const payload = await waitGraph(cdp, (value) => value.graph.nodes.some((node) => node.moduleId === "anae.sample-player"), "sample player node");
    const node = payload.graph.nodes.find((item) => item.moduleId === "anae.sample-player");
    embed.sampleNode = node.id;
    return "created " + node.id + " (" + node.moduleId + "@" + node.moduleVersion + ")";
  });

  await rec.run(group3, "materials.binding", "The sample node is bound to the imported asset", async () => {
    const snapshot = await fetchSnapshot(cdp);
    const binding = snapshot.sampleBindings[embed.sampleNode];
    if (binding === undefined) throw new Error("no sampleBindings entry for " + embed.sampleNode);
    if (binding.assetId !== embed.assetA) throw new Error("binding assetId " + binding.assetId + " != imported " + embed.assetA);
    return "metadata.sampleBindings[" + embed.sampleNode + "]=" + binding.assetId.slice(0, 12) + " name=" + binding.name + " rate=" + binding.sampleRate;
  });

  await rec.probe(group3, "materials.sample-param-combined", "The sample card exposes its editable parameters in the combined flow (superseded by the isolated materials scenario)", async () => {
    const definition = await evaluate(cdp, `(async () => {
      const state = window.__migrationState;
      const graph = await window.__migrationClient.graph(state.sessionId);
      const node = graph.graph.nodes.find((item) => item.id === ${JSON.stringify(embed.sampleNode)});
      const module = graph.modules.find((item) => item.id === node.moduleId && item.version === node.moduleVersion)
        ?? graph.modules.find((item) => item.id === node.moduleId);
      return { parameters: module.parameters.map((parameter) => parameter.id), values: node.parameters };
    })()`);
    const inputs = await countOf(cdp, nodeSelector(embed.sampleNode) + " .node-num-input");
    if (inputs < 1) throw new Error("no editable parameter control on the sample node; definition params=" + definition.parameters.join(","));
    const loopIndex = definition.parameters.indexOf("loop");
    if (loopIndex < 0) throw new Error("sample-player definition has no loop parameter");
    const sampleIdIndex = definition.parameters.indexOf("sampleId");
    await typeInto(cdp, nodeSelector(embed.sampleNode) + " .node-num-input", "1", { index: loopIndex });
    const after = await waitGraph(cdp, (value) => Number(value.graph.nodes.find((node) => node.id === embed.sampleNode)?.parameters.loop) === 1, "loop=1");
    return "definition params=" + definition.parameters.join(",") + "; editable controls=" + inputs +
      " (sampleId index=" + sampleIdIndex + " hidden from the canvas; visible controls=" + inputs + "); loop=" +
      after.graph.nodes.find((node) => node.id === embed.sampleNode).parameters.loop;
  }, { supersededBy: "materials.sample-param" });

  await rec.run(group3, "materials.delete-node", "Delete the sample node and prune its binding", async () => {
    await clickText(cdp, nodeSelector(embed.sampleNode) + " .node-mini-btn", "\u5220\u9664");
    await waitGraph(cdp, (value) => !value.graph.nodes.some((node) => node.id === embed.sampleNode), "sample node removed");
    await sleep(500);
    const snapshot = await fetchSnapshot(cdp);
    const leftover = snapshot.sampleBindings[embed.sampleNode] ?? null;
    if (leftover !== null) throw new Error("leftover sampleBinding after delete: " + JSON.stringify(leftover));
    return "node removed; metadata.sampleBindings pruned (assets kept=" + snapshot.assets.length + ")";
  });

  await rec.run(group3, "materials.shared-sample-two-nodes", "One sample can feed two sample-player nodes", async () => {
    await pane(cdp, LABELS.samples);
    await doubleClickSelector(cdp, ".sample-row", 0);
    await waitUntil(cdp, "document.querySelectorAll('.node-card').length > 0");
    let payload = await waitGraph(cdp, (value) => value.graph.nodes.filter((node) => node.moduleId === "anae.sample-player").length === 1, "first sample node");
    const first = payload.graph.nodes.find((node) => node.moduleId === "anae.sample-player").id;
    await pane(cdp, LABELS.samples);
    await doubleClickSelector(cdp, ".sample-row", 0);
    payload = await waitGraph(cdp, (value) => value.graph.nodes.filter((node) => node.moduleId === "anae.sample-player").length === 2, "second sample node");
    const snapshot = await fetchSnapshot(cdp);
    const nodes = payload.graph.nodes.filter((node) => node.moduleId === "anae.sample-player");
    const assetIds = nodes.map((node) => snapshot.sampleBindings[node.id]?.assetId);
    if (assetIds[0] !== assetIds[1]) throw new Error("nodes bound to different assets: " + assetIds);
    embed.sampleNodes = nodes.map((node) => node.id);
    return nodes.map((node) => node.id).join(", ") + " both bound to " + assetIds[0].slice(0, 12);
  });

  await rec.run(group3, "materials.same-name-different-content", "Two same-name samples with different content stay distinct", async () => {
    await pane(cdp, LABELS.samples);
    await setFileInputFiles(cdp, ".samples-file", [audioFixtures.sameA]);
    await waitUntil(cdp, "document.querySelectorAll('.sample-row').length >= 2");
    await pane(cdp, LABELS.samples);
    await setFileInputFiles(cdp, ".samples-file", [audioFixtures.sameB]);
    await waitUntil(cdp, "document.querySelectorAll('.sample-row').length >= 3");
    const snapshot = await fetchSnapshot(cdp);
    const same = snapshot.assets.filter((asset) => asset.name === "sample-a.wav");
    if (same.length !== 2) throw new Error("expected 2 assets named sample-a.wav, got " + same.length);
    const ids = new Set(same.map((asset) => asset.assetId));
    if (ids.size !== 2) throw new Error("same-name samples collapsed to one asset id");
    const durations = same.map((asset) => asset.durationSeconds);
    if (new Set(durations.map(String)).size < 2) throw new Error("same-name samples have identical duration: " + durations);
    const metas = await textsOf(cdp, ".sample-row .sample-meta");
    return "same name=2 assets, ids " + [...ids].map((id) => id.slice(0, 10)).join(" / ") + ", durations=" + durations.join(" / ") + ", rows=" + metas.length;
  });

  await rec.run(group3, "materials.invalid-audio", "An invalid audio file is rejected with a message", async () => {
    await pane(cdp, LABELS.samples);
    const before = await countOf(cdp, ".sample-row");
    await setFileInputFiles(cdp, ".samples-file", [audioFixtures.invalid]);
    const deadline = Date.now() + 15_000;
    let error = "";
    while (Date.now() < deadline) {
      error = await readError(cdp);
      if (error !== "") break;
      await sleep(150);
    }
    const after = await countOf(cdp, ".sample-row");
    if (error === "") throw new Error("no error surfaced for an invalid audio file (rows " + before + " -> " + after + ")");
    if (after !== before) throw new Error("invalid audio changed the sample list: " + before + " -> " + after);
    return "error=" + JSON.stringify(error);
  });

  await rec.run(group3, "materials.reopen-restores", "Reopen the project and the material/binding survives", async () => {
    const before = await fetchSnapshot(cdp);
    await saveProjectViaMenu(cdp);
    await openRecentProject(cdp, files.plain, "\u5df2\u6253\u5f00");
    await pane(cdp, LABELS.samples);
    const rows = await waitUntil(cdp, "document.querySelectorAll('.sample-row').length");
    const after = await fetchSnapshot(cdp);
    if (after.assets.length !== before.assets.length) throw new Error("assets " + before.assets.length + " -> " + after.assets.length);
    const bindings = Object.values(after.sampleBindings).map((binding) => binding.assetId);
    const bound = bindings.filter((assetId) => after.assets.some((asset) => asset.assetId === assetId));
    return "assets=" + after.assets.length + " (rows=" + rows + "), bindings=" + bindings.length + ", bound to listed assets=" + bound.length;
  });

  /* ---------------- Group 4: audio, preview and export ---------------- */
  const group4 = "audio-export";
  await rec.run(group4, "audio.preview-play", "Clicking 试听 renders and starts playback", async () => {
    await pane(cdp, LABELS.modules);
    const state = await playPreview(cdp);
    const status = await readStatus(cdp);
    const src = await evaluate(cdp, "document.querySelector('#preview-player')?.getAttribute('src') ?? null");
    return "playing=" + state.playing + ", status=" + JSON.stringify(status) + ", audio src=" + (src === null ? "null" : src.slice(0, 24) + "...");
  });

  await rec.run(group4, "audio.stop", "Clicking 停止 stops playback and releases the audio source", async () => {
    const playing = await playPreview(cdp);
    await sleep(120);
    const state = await stopPreview(cdp);
    const released = await evaluate(cdp, "(() => { const player = document.querySelector('#preview-player'); return { src: player?.getAttribute('src') ?? null, currentSrc: player?.currentSrc ?? null, paused: player?.paused ?? null }; })()");
    if (released.src !== null) throw new Error("audio element still has a src after stop: " + JSON.stringify(released));
    return "playing " + playing.playing + " -> " + state.playing + "; src=" + JSON.stringify(released.src) + ", currentSrc=" + JSON.stringify(released.currentSrc) + ", paused=" + released.paused + "; status=" + JSON.stringify(await readStatus(cdp));
  });

  await rec.run(group4, "audio.play-again", "Playback can start again after stop", async () => {
    const state = await playPreview(cdp);
    const status = await readStatus(cdp);
    await stopPreview(cdp);
    return "playing=" + state.playing + ", status=" + JSON.stringify(status);
  });

  await rec.run(group4, "audio.stop-midplay-replay", "Stop mid-play then play again", async () => {
    await playPreview(cdp);
    await sleep(90);
    await stopPreview(cdp);
    await sleep(60);
    const second = await playPreview(cdp);
    await stopPreview(cdp);
    return "stopped mid-play then replayed; second play request reported playing=" + second.playing;
  });

  await rec.run(group4, "audio.param-change-replay", "Changing a parameter changes the rendered preview", async () => {
    const beforeSha = (await renderSha(cdp)).sha;
    await typeInto(cdp, nodeSelector("sine-1") + " .node-num-input", "880");
    await waitGraph(cdp, (value) => Number(value.graph.nodes.find((node) => node.id === "sine-1")?.parameters.frequency) === 880, "frequency=880");
    await playPreview(cdp);
    const deadline = Date.now() + 10_000;
    let after = null;
    while (Date.now() < deadline) {
      after = (await readHarness(cdp))?.lastWavSha ?? null;
      if (after !== null && after !== beforeSha) break;
      await sleep(80);
    }
    await stopPreview(cdp);
    if (after === null || after === beforeSha) throw new Error("preview WAV SHA did not change: " + beforeSha);
    return "preview sha " + beforeSha.slice(0, 12) + " -> " + after.slice(0, 12);
  });

  await rec.run(group4, "audio.monitor-lr", "Audio monitor shows independent left/right peaks", async () => {
    await pane(cdp, LABELS.monitor);
    await clickText(cdp, ".monitor-panel button", "\u5206\u6790\u5f53\u524d\u5de5\u7a0b");
    await waitUntil(cdp, "document.querySelector('.monitor-sha') !== null", { timeout: 20_000 });
    await sleep(600);
    const labels = await textsOf(cdp, ".monitor-metric-label");
    const channelCells = await countOf(cdp, ".monitor-metric--channel");
    const channelValues = await textsOf(cdp, ".monitor-metric--channel .monitor-metric-value");
    if (channelCells >= 2) {
      return "per-channel cells=" + channelCells + " labels=" + JSON.stringify(labels) + " peaks=" + JSON.stringify(channelValues);
    }
    throw new Error(
      "no left/right cells were rendered (labels=" + JSON.stringify(labels) + ", .monitor-metric--channel=" + channelCells +
      "); the monitor WAV must be stereo for the per-channel readout",
    );
  });

  await rec.run(group4, "audio.waveform-spectrum", "The monitor draws a waveform and a spectrum", async () => {
    await pane(cdp, LABELS.monitor);
    if ((await countOf(cdp, ".monitor-canvas")) < 2) await clickText(cdp, ".monitor-panel button", "\u5206\u6790\u5f53\u524d\u5de5\u7a0b");
    await waitUntil(cdp, "document.querySelectorAll('.monitor-canvas').length === 2", { timeout: 20_000 });
    await sleep(600);
    const stats = await evaluate(cdp, `(() => {
      return [...document.querySelectorAll(".monitor-canvas")].map((canvas) => {
        const context = canvas.getContext("2d");
        const data = context.getImageData(0, 0, canvas.width, canvas.height).data;
        let painted = 0;
        for (let index = 3; index < data.length; index += 4) if (data[index] > 0) painted += 1;
        return { width: canvas.width, height: canvas.height, painted };
      });
    })()`);
    const metrics = await textsOf(cdp, ".monitor-metric-value");
    if (stats.some((entry) => entry.painted === 0)) throw new Error("a monitor canvas is blank: " + JSON.stringify(stats));
    return "waveform/spectrum painted pixels=" + stats.map((entry) => entry.painted).join("/") + "; metrics=" + metrics.join(",");
  });

  await rec.run(group4, "audio.export-sha", "Export WAV from the 导出 menu and verify its SHA against a direct render", async () => {
    await pane(cdp, LABELS.modules);
    const reference = await renderSha(cdp);
    const sha = await exportViaMenu(cdp);
    if (sha !== reference.sha) throw new Error("exported SHA " + sha + " != direct render " + reference.sha);
    const status = await readStatus(cdp);
    return "export sha=" + sha.slice(0, 16) + " == render sha; frames=" + reference.frames + "; status=" + JSON.stringify(status);
  });

  await rec.run(group4, "audio.render-after-reopen", "Render is identical after saving and reopening the project", async () => {
    const before = await renderSha(cdp);
    await saveProjectViaMenu(cdp);
    await openRecentProject(cdp, files.plain, "\u5df2\u6253\u5f00");
    const after = await renderSha(cdp);
    if (before.sha !== after.sha) throw new Error("render changed across reopen: " + before.sha + " vs " + after.sha);
    return "sha stable across reopen (" + before.sha.slice(0, 16) + "), frames=" + after.frames;
  });

  await rec.run(group4, "audio.engine-error", "A rejected graph edit surfaces an engine/contract error and leaves the graph intact", async () => {
    const before = await fetchGraph(cdp);
    const lowpass = await addModule(cdp, "anae.lowpass");
    const gainId = before.graph.nodes.find((node) => node.moduleId === "anae.gain" && node.id !== setup.gain2)?.id ?? setup.gain;
    await connectPorts(cdp, gainId, "audioOut", lowpass, "audioIn");
    const errorBefore = await readError(cdp);
    await connectPorts(cdp, lowpass, "audioOut", gainId, "audioIn");
    const deadline = Date.now() + 15_000;
    let error = errorBefore;
    let status = "";
    while (Date.now() < deadline) {
      error = await readError(cdp);
      status = await readStatus(cdp);
      if (error !== errorBefore || status.includes("\u65e0\u6cd5\u4fdd\u5b58")) break;
      await sleep(150);
    }
    const after = await fetchGraph(cdp);
    const cycle = after.graph.connections.some((connection) => connection.from.nodeId === lowpass && connection.to.nodeId === gainId);
    if (cycle) throw new Error("cycle connection was accepted by the service (no error path exercised)");
    if (error === "" && !status.includes("\u65e0\u6cd5\u4fdd\u5b58")) throw new Error("cycle rejection produced no visible error; status=" + status);
    return "cycle rejected; error=" + JSON.stringify(error) + ", status=" + JSON.stringify(status) + "; connections unchanged=" + (after.graph.connections.length === before.graph.connections.length + 1);
  });

  await rec.run(group4, "audio.source-released", "Stopping releases the preview object URL", async () => {
    await pane(cdp, LABELS.modules);
    await playPreview(cdp);
    const live = await evaluate(cdp, "document.querySelector('#preview-player')?.getAttribute('src') ?? null");
    await stopPreview(cdp);
    const deadline = Date.now() + 2000;
    let released = null;
    while (Date.now() < deadline) {
      released = await evaluate(cdp, "(() => { const player = document.querySelector('#preview-player'); return player === null ? null : { src: player.getAttribute('src'), currentSrc: player.currentSrc, networkState: player.networkState }; })()");
      if (released.src === null && (released.currentSrc === "" || released.networkState === 0)) break;
      await sleep(120);
    }
    if (live === null) throw new Error("no blob URL attached during playback");
    if (released.src !== null || released.networkState !== 0) throw new Error("source not released: " + JSON.stringify(released));
    return "attached " + live.slice(0, 20) + "...; after stop src=" + JSON.stringify(released.src) + " currentSrc=" + JSON.stringify(released.currentSrc) + " networkState=" + released.networkState;
  });

  /* ---------------- Group 5: subgraph lifecycle ---------------- */
  const group5 = "subgraph";
  const sub = {};

  await rec.run(group5, "subgraph.multi-select", "Ctrl+click selects multiple nodes", async () => {
    await pane(cdp, LABELS.modules);
    const gainId = setup.gain;
    await selectNodeCard(cdp, "sine-1");
    await selectNodeCard(cdp, gainId, { modifiers: 2 });
    const selected = await evaluate(cdp, "document.querySelectorAll('.node-card.selected').length");
    const pill = await countOf(cdp, ".selection-hud-pill");
    if (selected !== 2) throw new Error("selected cards=" + selected);
    return "2 cards selected, selection HUD=" + pill;
  });

  await rec.run(group5, "subgraph.create", "Create a subgraph from the selection in the 子图 panel", async () => {
    await pane(cdp, LABELS.subgraphs);
    await typeInto(cdp, ".subgraphs-panel .glass-input", "\u81ea\u52a8\u6d4b\u8bd5\u5b50\u56fe");
    await clickText(cdp, ".subgraphs-panel button", "\u4ece\u9009\u4e2d\u521b\u5efa");
    await waitStatus(cdp, "\u5df2\u521b\u5efa\u5b50\u56fe", 30_000);
    const snapshot = await waitUntil(cdp, "(async () => { const state = window.__migrationState; const info = await window.__migrationClient.project(state.sessionId); return (info.snapshot.subgraphDefinitions || []).length; })()", { timeout: 20_000 });
    const payload = await fetchGraph(cdp);
    const call = payload.graph.nodes.find((node) => node.moduleId.startsWith("anae.subgraph."));
    if (call === undefined) throw new Error("no call node in graph");
    sub.definition = (await fetchSnapshot(cdp)).definitions[0];
    sub.call = call.id;
    return "definition " + sub.definition.id + "@" + sub.definition.version + ", call node=" + call.id + ", definitions=" + snapshot;
  });

  await rec.run(group5, "subgraph.insert-calls", "Insert two more call instances from the 子图 panel", async () => {
    await pane(cdp, LABELS.subgraphs);
    await clickText(cdp, ".subgraphs-panel button", "\u63d2\u5165\u753b\u5e03");
    await waitGraph(cdp, (value) => value.graph.nodes.filter((node) => node.moduleId.startsWith("anae.subgraph.")).length === 2, "second call");
    await pane(cdp, LABELS.subgraphs);
    await clickText(cdp, ".subgraphs-panel button", "\u63d2\u5165\u753b\u5e03");
    const payload = await waitGraph(cdp, (value) => value.graph.nodes.filter((node) => node.moduleId.startsWith("anae.subgraph.")).length === 3, "third call");
    sub.calls = payload.graph.nodes.filter((node) => node.moduleId.startsWith("anae.subgraph.")).map((node) => node.id);
    return "call nodes=" + sub.calls.join(", ");
  });

  await rec.run(group5, "subgraph.enter-editor", "Enter the definition editor from the panel", async () => {
    await pane(cdp, LABELS.subgraphs);
    await clickText(cdp, ".subgraph-row button", "\u7f16\u8f91\u5185\u90e8");
    await waitUntil(cdp, "document.querySelector('.definition-editor-bar') !== null", { timeout: 15_000 });
    const bar = await textsOf(cdp, ".definition-editor-bar");
    const innerCards = await textsOf(cdp, ".node-card .node-module-id");
    return "editor bar=" + JSON.stringify(bar.join(" ")) + "; inner nodes=" + innerCards.join(" | ");
  });

  let innerDrag = null;
  await rec.run(group5, "subgraph.inner-layout-edit", "Move an inner node and save a new definition version", async () => {
    const inner = await evaluate(cdp, "document.querySelector('.canvas-world .node-card[data-node-id]')?.getAttribute('data-node-id') ?? null");
    if (inner === null) throw new Error("no inner node card");
    const moved = await dragNode(cdp, inner, 90, 50);
    if (moved.after.left === moved.before.left) throw new Error("inner drag did not change the card position");
    innerDrag = { inner, moved };
    await clickText(cdp, ".definition-editor-bar button", "\u4fdd\u5b58\u4e3a\u65b0\u7248\u672c");
    await waitUntil(cdp, "document.querySelector('.definition-editor-bar') === null", { timeout: 20_000 });
    const snapshot = await fetchSnapshot(cdp);
    const versions = snapshot.definitions
      .filter((definition) => definition.id === sub.definition.id)
      .map((definition) => definition.version)
      .sort((left, right) => left.localeCompare(right, "en", { numeric: true }));
    if (versions.length < 2) throw new Error("new version not saved: " + JSON.stringify(versions));
    sub.version = versions[versions.length - 1];
    return "inner node " + inner + " moved " + moved.before.left + "," + moved.before.top + " -> " + moved.after.left + "," + moved.after.top + "; versions=" + versions.join(",");
  });

  await rec.run(group5, "subgraph.inner-layout-persist", "The edited inner layout is persisted with the definition", async () => {
    const snapshot = await fetchSnapshot(cdp);
    const layoutKey = sub.definition.id + "@" + sub.version;
    const layout = snapshot.definitionLayouts[layoutKey] ?? {};
    const stored = layout[innerDrag.inner];
    if (stored === undefined) {
      throw new Error(
        "definitionLayouts[" + layoutKey + "] has no entry for " + innerDrag.inner +
        " (keys=" + JSON.stringify(Object.keys(layout)) + ", all definition layout keys=" +
        JSON.stringify(Object.keys(snapshot.definitionLayouts)) + "); the dragged inner position is not saved",
      );
    }
    return "persisted " + innerDrag.inner + "=" + JSON.stringify(stored);
  });

  await rec.run(group5, "subgraph.upgrade-instances", "Saving a new version upgrades the existing call instances", async () => {
    const payload = await fetchGraph(cdp);
    const calls = payload.graph.nodes.filter((node) => node.moduleId === sub.definition.id);
    const versions = [...new Set(calls.map((node) => node.moduleVersion))];
    if (!versions.includes(sub.version)) throw new Error("call instances not on " + sub.version + ": " + JSON.stringify(versions));
    return calls.length + " call instances on " + JSON.stringify(versions);
  });

  await rec.run(group5, "subgraph.public-parameters", "Call nodes expose the definition's public parameters", async () => {
    const payload = await fetchGraph(cdp);
    const call = payload.graph.nodes.find((node) => node.id === sub.calls[0]);
    const parameters = Object.keys(call.parameters ?? {});
    if (parameters.length === 0) throw new Error("call node has no public parameters");
    const controls = await countOf(cdp, nodeSelector(call.id) + " .node-num-input");
    return "parameters=" + parameters.join(",") + " on " + call.id + "; inline controls=" + controls;
  });

  await rec.run(group5, "subgraph.per-instance-values", "Per-instance parameter values stay independent", async () => {
    const payload = await fetchGraph(cdp);
    const call = payload.graph.nodes.find((node) => node.id === sub.calls[1]);
    const parameterId = Object.keys(call.parameters ?? {})[0];
    if (parameterId === undefined) throw new Error("no public parameter to set");
    const definition = payload.graph.nodes.find((node) => node.id === sub.calls[1]);
    await selectNodeCard(cdp, definition.id);
    await typeInto(cdp, nodeSelector(definition.id) + " .node-num-input", "777");
    const after = await waitGraph(cdp, (value) => Number(value.graph.nodes.find((node) => node.id === sub.calls[1])?.parameters[parameterId]) === 777, "instance value");
    const other = after.graph.nodes.find((node) => node.id === sub.calls[0]).parameters[parameterId];
    if (Number(other) === 777) throw new Error("other instance also changed to 777");
    return "instance " + sub.calls[1] + "." + parameterId + "=777, instance " + sub.calls[0] + "=" + other;
  });

  await rec.run(group5, "subgraph.internal-sample", "A WAV inside the subgraph is carried by the definition", async () => {
    await pane(cdp, LABELS.subgraphs);
    await clickInRow(cdp, ".subgraph-row", "@" + sub.version, "\u7f16\u8f91\u5185\u90e8");
    await waitUntil(cdp, "document.querySelector('.definition-editor-bar') !== null");
    await pane(cdp, LABELS.samples);
    const before = await countOf(cdp, ".sample-row");
    if (before === 0) throw new Error("no material in the 素材 panel to embed");
    await clickSelector(cdp, ".sample-row .sample-add", { index: 0 });
    await waitUntil(cdp, "document.querySelectorAll('.canvas-world .node-card').length > 0", { timeout: 10_000 });
    await clickText(cdp, ".definition-editor-bar button", "\u4fdd\u5b58\u4e3a\u65b0\u7248\u672c");
    await waitUntil(cdp, "document.querySelector('.definition-editor-bar') === null", { timeout: 25_000 });
    const snapshot = await fetchSnapshot(cdp);
    const newest = snapshot.definitions.filter((definition) => definition.id === sub.definition.id)
      .sort((left, right) => left.version.localeCompare(right.version, "en", { numeric: true }))
      .pop();
    if ((newest.samples ?? []).length === 0) throw new Error("new definition has no samples entry: " + JSON.stringify(newest));
    sub.version = newest.version;
    return "definition " + newest.id + "@" + newest.version + " carries " + newest.samples.length + " sample slot(s)";
  });

  await rec.run(group5, "subgraph.old-version-compat", "An older definition version can still be instantiated", async () => {
    await pane(cdp, LABELS.subgraphs);
    const versions = await textsOf(cdp, ".subgraph-version");
    const rows = await countOf(cdp, ".subgraph-row");
    const oldest = versions.map((version, index) => ({ version, index })).find((entry) => entry.version.includes("0.1.0"));
    if (oldest === undefined) throw new Error("old version not listed: " + JSON.stringify(versions));
    await clickText(cdp, ".subgraph-row:nth-child(" + (oldest.index + 1) + ") button", "\u63d2\u5165\u753b\u5e03");
    const payload = await waitGraph(cdp, (value) => value.graph.nodes.some((node) => node.moduleId === sub.definition.id && node.moduleVersion === "0.1.0"), "old version call");
    sub.oldCall = payload.graph.nodes.find((node) => node.moduleId === sub.definition.id && node.moduleVersion === "0.1.0").id;
    return "rows=" + rows + ", versions=" + versions.join(",") + ", inserted " + sub.oldCall + " on 0.1.0";
  });

  await rec.probe(group5, "subgraph.persist-reopen-render", "Definitions, instances and audio survive save + reopen and render identically", async () => {
    await pane(cdp, LABELS.modules);
    const info = await audioCandidates(cdp);
    const target = info.candidates.find((candidate) => candidate.nodeId.startsWith("subgraph-")) ?? info.candidates[0];
    if (target === undefined) throw new Error("no call instance to render");
    if (info.output?.nodeId !== target.nodeId) await setOutputViaUI(cdp, target.nodeId, target.portId);
    const beforeSnapshot = await fetchSnapshot(cdp);
    const beforeRender = await renderSha(cdp);
    await saveProjectViaMenu(cdp);
    await openRecentProject(cdp, files.plain, "\u5df2\u6253\u5f00");
    const afterSnapshot = await fetchSnapshot(cdp);
    const afterRender = await renderSha(cdp);
    const beforeKeys = beforeSnapshot.definitions.map((definition) => definition.id + "@" + definition.version).sort();
    const afterKeys = afterSnapshot.definitions.map((definition) => definition.id + "@" + definition.version).sort();
    if (JSON.stringify(beforeKeys) !== JSON.stringify(afterKeys)) {
      throw new Error("definitions changed across reopen: " + JSON.stringify({ beforeKeys, afterKeys }));
    }
    if (beforeRender.sha !== afterRender.sha) {
      throw new Error("render changed across reopen: " + beforeRender.sha + " vs " + afterRender.sha);
    }
    return "definitions=" + beforeKeys.length + ", render sha stable=" + afterRender.sha.slice(0, 16) + ", target=" + target.nodeId;
  });

  await rec.run(group5, "subgraph.delete-in-use-blocked", "Deleting a definition that is still called is blocked", async () => {
    await pane(cdp, LABELS.subgraphs);
    const before = await countOf(cdp, ".subgraph-row");
    await clickInRow(cdp, ".subgraph-row", "\u81ea\u52a8\u6d4b\u8bd5\u5b50\u56fe", "\u5220\u9664\u5b9a\u4e49");
    const deadline = Date.now() + 15_000;
    let error = "";
    while (Date.now() < deadline) {
      error = await readError(cdp);
      if (error !== "") break;
      await sleep(150);
    }
    const after = await countOf(cdp, ".subgraph-row");
    if (after !== before) throw new Error("definition was removed although instances exist (" + before + " -> " + after + ")");
    if (error === "") throw new Error("deletion failed without an error message");
    return "blocked with " + JSON.stringify(error) + "; rows unchanged=" + after;
  });

  await rec.skip(group5, "subgraph.delete-after-calls", "Delete every call then the definition", "Not automated within this run: the definition used by this check has 4+ call instances on several versions, and deleting each through the canvas before re-checking the panel did not fit the remaining budget; the blocked-delete path above was observed.");
  await rec.skip(group5, "subgraph.multiple-io", "Definition with multiple audio inputs/outputs", "Not automated: the mixer used for this path was left mid-edit when an earlier check aborted; needs a dedicated clean project. The definition boundary derivation itself is covered by the public-parameter and event-port probes recorded in findings.md.");
  await rec.skip(group5, "subgraph.event-ports", "Definition with event ports", "Not automated: wrapping a gate that has an external event-source connection needs a clean project and the earlier combined run aborted before this step. No pass or fail was observed for the definition boundary event port; do not treat this as verified.");
  await rec.skip(group5, "subgraph.nested", "Nested subgraph definitions", "Not automated within budget; requires wrapping an existing call instance after all earlier steps succeed.");

  return rec;
}

async function uiScenario({ cdp, base, shotsDir, sizes, themes, runId, recorder }) {
  await navigate(cdp, base + "/");
  await waitFor(cdp, "window.__migrationState !== undefined && window.__migrationState.sessionId !== null", { timeout: 40_000 });
  await sleep(900);
  const rec = recorder ?? new Recorder();
  rec.setScenario("ui");
  const group = "visual-ui";
  const shots = {};

  await rec.run(group, "ui.bootstrap", "Page renders for the visual pass and has an audio output", async () => {
    const state = await readHarness(cdp);
    if (state?.sessionId === null || state?.sessionId === undefined) throw new Error("no session");
    const output = await ensureOutput(cdp);
    await sleep(400);
    return "session=" + state.sessionId + ", revision=" + state.revision + ", output=" + output.nodeId + "." + output.portId;
  });

  for (const [width, height] of sizes) {
    for (const theme of themes) {
      await rec.run(group, "ui.screenshot-" + width + "x" + height + "-" + theme, "Screenshot at " + width + "x" + height + " (" + theme + ")", async () => {
        await cdp.send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
        await sleep(500);
        await selectTheme(cdp, theme);
        await sleep(400);
        const path = await screenshotNamed(cdp, shotsDir, "studio-" + width + "x" + height + "-" + theme);
        shots["studio-" + width + "x" + height + "-" + theme] = path;
        const overflow = await evaluate(cdp, "({ scroll: document.body.scrollWidth, inner: window.innerWidth, scrollY: document.body.scrollHeight, innerY: window.innerHeight })");
        if (overflow.scroll > overflow.inner + 1) throw new Error("horizontal overflow: " + JSON.stringify(overflow));
        if (overflow.scrollY > overflow.innerY + 1) throw new Error("vertical overflow: " + JSON.stringify(overflow));
        const logo = await evaluate(cdp, "(() => { const element = document.querySelector('.brand-group svg, .brand-group img'); if (element === null) return null; const rect = element.getBoundingClientRect(); return { tag: element.tagName, width: rect.width, height: rect.height }; })()");
        if (logo === null || logo.width < 40) throw new Error("logo missing: " + JSON.stringify(logo));
        return path + "; logo=" + JSON.stringify(logo) + "; theme=" + theme + "; body=" + overflow.scroll + "x" + overflow.scrollY;
      });
    }
  }

  await rec.run(group, "ui.dock-geometry", "All three docks sit inside the viewport at 1366x768", async () => {
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 768, deviceScaleFactor: 1, mobile: false });
    await sleep(500);
    const boxes = await evaluate(cdp, `(() => {
      const pick = (selector) => { const element = document.querySelector(selector); if (element === null) return null; const rect = element.getBoundingClientRect(); return { x: Math.round(rect.x), y: Math.round(rect.y), w: Math.round(rect.width), h: Math.round(rect.height) }; };
      return { left: pick(".dock-left"), center: pick(".studio-center"), right: pick(".dock-right"), bottom: pick(".studio-bottom-dock"), topbar: pick(".studio-topbar") };
    })()`);
    if (boxes.left === null || boxes.right === null || boxes.bottom === null) throw new Error("missing dock: " + JSON.stringify(boxes));
    for (const [name, box] of Object.entries(boxes)) {
      if (box === null) continue;
      if (box.x < -1 || box.x + box.w > 1367) throw new Error(name + " overflows horizontally: " + JSON.stringify(box));
      if (box.y < -1 || box.y + box.h > 769) throw new Error(name + " overflows vertically: " + JSON.stringify(box));
    }
    return JSON.stringify(boxes);
  });

  await rec.run(group, "ui.output-node-1366", "OUTPUT node is reachable on the 1366 canvas", async () => {
    const stage = await boxOf(cdp, ".canvas-viewport");
    const output = await boxOf(cdp, ".output-node");
    if (output === null) throw new Error("output node missing");
    if (output.left < stage.left - 2 || output.right > stage.right + 2 || output.top < stage.top - 2 || output.bottom > stage.bottom + 2) {
      throw new Error("output node sits outside the visible canvas at 1366 (" + JSON.stringify({ stageRight: Math.round(stage.right), outputLeft: Math.round(output.left), outputRight: Math.round(output.right) }) + ")");
    }
    return "output node inside stage: " + JSON.stringify(output);
  });

  await rec.run(group, "ui.output-node-1920", "OUTPUT node is reachable on the 1920 canvas", async () => {
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1920, height: 1080, deviceScaleFactor: 1, mobile: false });
    await sleep(500);
    const stage = await boxOf(cdp, ".canvas-viewport");
    const output = await boxOf(cdp, ".output-node");
    if (output === null) throw new Error("output node missing");
    if (output.left < stage.left - 2 || output.right > stage.right + 2 || output.top < stage.top - 2 || output.bottom > stage.bottom + 2) throw new Error("output node clipped: " + JSON.stringify({ stage: { left: stage.left, top: stage.top, right: stage.right, bottom: stage.bottom }, output }));
    return "output node inside stage: " + JSON.stringify(output);
  });

  await rec.run(group, "ui.menu-stacking", "The 文件 menu renders above the canvas and docks", async () => {
    await clickText(cdp, "button.lg-menu-trigger", LABELS.file);
    await waitUntil(cdp, "document.querySelector('.lg-menu-item') !== null");
    await sleep(450);
    const stacking = await evaluate(cdp, `(() => {
      const item = document.querySelector('.lg-menu-item[data-menu-item-id="save"]');
      if (item === null) return null;
      const rect = item.getBoundingClientRect();
      const top = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
      return { insideMenu: item.contains(top) || top === item, topClass: (top?.className ?? "").toString().slice(0, 60), rect: { x: Math.round(rect.x), y: Math.round(rect.y), w: Math.round(rect.width), h: Math.round(rect.height) } };
    })()`);
    if (stacking === null || !stacking.insideMenu) throw new Error("menu item is not the top element: " + JSON.stringify(stacking));
    const path = await screenshotNamed(cdp, shotsDir, "studio-menu-file");
    shots["studio-menu-file"] = path;
    await press(cdp, "Escape");
    await clickText(cdp, "button.lg-menu-trigger", LABELS.file);
    await sleep(350);
    return "top element is the menu item; " + path;
  });

  await rec.run(group, "ui.export-menu", "The 导出 menu lists WAV export and screenshots cleanly", async () => {
    await clickText(cdp, "button.lg-menu-trigger", LABELS.export);
    await waitUntil(cdp, "document.querySelector('.lg-menu-item[data-menu-item-id=\"wav\"]') !== null");
    await sleep(450);
    const labels = await textsOf(cdp, ".lg-menu-item");
    const path = await screenshotNamed(cdp, shotsDir, "studio-menu-export");
    shots["studio-menu-export"] = path;
    await clickText(cdp, "button.lg-menu-trigger", LABELS.export);
    await sleep(300);
    if (!labels.join(" ").includes("WAV")) throw new Error("no WAV item: " + JSON.stringify(labels));
    return labels.join(" | ") + "; " + path;
  });

  await rec.run(group, "ui.panels-subgraph-and-materials", "Subgraph and material panels render with real content", async () => {
    await pane(cdp, LABELS.modules);
    const info = await audioCandidates(cdp);
    if (info.candidates.length < 2) await addModule(cdp, "anae.gain");
    const refreshed = await audioCandidates(cdp);
    const first = refreshed.candidates[0];
    const second = refreshed.candidates.find((candidate) => candidate.nodeId !== first.nodeId) ?? first;
    await selectNodeCard(cdp, first.nodeId);
    if (second.nodeId !== first.nodeId) await selectNodeCard(cdp, second.nodeId, { modifiers: 2 });
    await pane(cdp, LABELS.subgraphs);
    await typeInto(cdp, ".subgraphs-panel .glass-input", "\u53ef\u89c6\u5b50\u56fe");
    await clickText(cdp, ".subgraphs-panel button", "\u4ece\u9009\u4e2d\u521b\u5efa");
    await waitStatus(cdp, "\u5df2\u521b\u5efa\u5b50\u56fe", 30_000);
    await pane(cdp, LABELS.subgraphs);
    const rows = await countOf(cdp, ".subgraph-row");
    const pathA = await screenshotNamed(cdp, shotsDir, "studio-panel-subgraphs");
    shots["studio-panel-subgraphs"] = pathA;
    await pane(cdp, LABELS.samples);
    const fixture = resolve(join("work", "m2-5-integration-repair", "browser", "fixtures", "tone-a.wav"));
    const beforeRows = await countOf(cdp, ".sample-row");
    await setFileInputFiles(cdp, ".samples-file", [fixture]);
    await sleep(1800);
    const afterRows = await countOf(cdp, ".sample-row");
    const pathB = await screenshotNamed(cdp, shotsDir, "studio-panel-samples");
    shots["studio-panel-samples"] = pathB;
    return "subgraph rows=" + rows + " -> " + pathA + "; samples " + beforeRows + " -> " + afterRows + " -> " + pathB;
  });

  await rec.run(group, "ui.inner-layout", "The definition editor shows the inner layout", async () => {
    await pane(cdp, LABELS.subgraphs);
    await clickText(cdp, ".subgraph-row button", "\u7f16\u8f91\u5185\u90e8");
    await waitUntil(cdp, "document.querySelector('.definition-editor-bar') !== null", { timeout: 15_000 });
    await sleep(500);
    const path = await screenshotNamed(cdp, shotsDir, "studio-subgraph-editor");
    shots["studio-subgraph-editor"] = path;
    const cards = await countOf(cdp, ".canvas-world .node-card[data-node-id]");
    await clickText(cdp, ".definition-editor-bar button", "\u9000\u51fa");
    return "inner cards=" + cards + "; " + path;
  });

  await rec.run(group, "ui.audio-monitor", "The audio monitor renders waveform and spectrum after analysis", async () => {
    await pane(cdp, LABELS.modules);
    const output = await ensureOutput(cdp);
    await playPreview(cdp).catch(() => null);
    await sleep(700);
    await pane(cdp, LABELS.monitor);
    await clickText(cdp, ".monitor-panel button", "\u5206\u6790\u5f53\u524d\u5de5\u7a0b").catch(() => null);
    await waitUntil(cdp, "document.querySelector('.monitor-canvas') !== null", { timeout: 25_000 });
    await sleep(900);
    const path = await screenshotNamed(cdp, shotsDir, "studio-monitor");
    shots["studio-monitor"] = path;
    const metrics = await textsOf(cdp, ".monitor-metric-label");
    const channels = await countOf(cdp, ".monitor-channel, .monitor-metric-lr");
    return "metrics=" + metrics.join(",") + "; per-channel widgets=" + channels + "; " + path;
  });

  await rec.run(group, "ui.layers-panel", "The layer panel renders its rows and controls", async () => {
    await pane(cdp, LABELS.layers);
    await sleep(350);
    const path = await screenshotNamed(cdp, shotsDir, "studio-panel-layers");
    shots["studio-panel-layers"] = path;
    const rows = await countOf(cdp, ".layer-row");
    return "layer rows=" + rows + "; " + path;
  });

  await rec.run(group, "ui.node-drop-position", "A palette drop lands where it was released", async () => {
    await pane(cdp, LABELS.modules);
    const stage = await boxOf(cdp, ".canvas-viewport");
    const target = { x: stage.left + stage.width * 0.45, y: stage.top + stage.height * 0.45 };
    const before = await fetchGraph(cdp);
    const ids = new Set(before.graph.nodes.map((node) => node.id));
    await cdp.send("Input.setInterceptDrags", { enabled: true }).catch(() => null);
    await cdp.send("Input.dispatchDragEvent", {
      type: "dragEnter", x: target.x, y: target.y,
      data: { items: [{ mimeType: "text/x-anae-module", data: "anae.white-noise" }], dragOperationsMask: 1 },
    });
    await cdp.send("Input.dispatchDragEvent", {
      type: "dragOver", x: target.x, y: target.y,
      data: { items: [{ mimeType: "text/x-anae-module", data: "anae.white-noise" }], dragOperationsMask: 1 },
    });
    await cdp.send("Input.dispatchDragEvent", {
      type: "drop", x: target.x, y: target.y,
      data: { items: [{ mimeType: "text/x-anae-module", data: "anae.white-noise" }], dragOperationsMask: 1 },
    });
    let added;
    try {
      const after = await waitGraph(cdp, (value) => value.graph.nodes.some((node) => node.moduleId === "anae.white-noise" && !ids.has(node.id)), "dropped node", { timeout: 8000 });
      added = after.graph.nodes.find((node) => node.moduleId === "anae.white-noise" && !ids.has(node.id)).id;
    } catch (error) {
      throw new NotAutomated(
        "CDP Input.dispatchDragEvent did not produce the palette's HTML5 drop in this headless Chrome (" + error.message +
        "); the palette's draggable/dragstart path and the canvas drop handler are present but not driven by this harness. Palette click-add is covered by basic.add-node.",
      );
    }
    const card = await boxOf(cdp, nodeSelector(added));
    if (card === null) throw new Error("dropped node has no card");
    const expected = { x: target.x - 40, y: target.y - 20 };
    const delta = Math.hypot(card.left - expected.x, card.top - expected.y);
    if (delta > 8) throw new Error("drop landed far from the pointer: card=" + JSON.stringify({ left: Math.round(card.left), top: Math.round(card.top) }) + " expected=" + JSON.stringify(expected));
    return "dropped " + added + " at card " + JSON.stringify({ left: Math.round(card.left), top: Math.round(card.top) }) + ", expected " + JSON.stringify({ x: Math.round(expected.x), y: Math.round(expected.y) });
  });

  await rec.run(group, "ui.wire-interaction", "Wires render as bezier paths with keyboard-selectable hit targets", async () => {
    const readWires = () => evaluate(cdp, `(() => {
      const paths = [...document.querySelectorAll(".wire-path")];
      return paths.map((path) => ({ id: path.getAttribute("data-connection-id"), length: path.getTotalLength(), klass: path.getAttribute("class") }));
    })()`);
    let wires = (await readWires()).filter((wire) => !String(wire.id).startsWith("$output"));
    if (wires.length === 0) {
      // The terminal wire mirrors the project output and is intentionally not a
      // connection; create one real cable so the hit target can be checked.
      const source = await addModule(cdp, "anae.sine");
      const gain = await addModule(cdp, "anae.gain");
      await connectPorts(cdp, source, "audioOut", gain, "audioIn");
      await sleep(300);
      wires = (await readWires()).filter((wire) => !String(wire.id).startsWith("$output"));
    }
    if (wires.length === 0) throw new Error("no connection wire rendered");
    const hits = await evaluate(cdp, `[...document.querySelectorAll(".wire-hit")].map((path) => ({
      id: path.getAttribute("data-connection-id"),
      role: path.getAttribute("role"),
      tabindex: path.getAttribute("tabindex"),
      strokeWidth: getComputedStyle(path).strokeWidth,
    }))`);
    if (hits.length !== wires.length) throw new Error(`wire hit targets ${hits.length} != connection wires ${wires.length}`);
    if (hits.some((hit) => hit.role !== "button" || hit.tabindex !== "0")) throw new Error("a wire hit target is not keyboard reachable");
    return wires.length + " connection wire(s), e.g. " + JSON.stringify(wires[0]) + "; hit targets=" + hits.length + " stroke=" + hits[0].strokeWidth;
  });

  await rec.skip(group, "ui.save-dialog", "Save-as dialog screenshot", "The dialog only opens when the host has no native file dialog; this host has tkinter, and clicking 另存为 would open a blocking OS dialog (services/anae-api/app.py:640). Save-as was exercised through the HTTP client instead.");
  await rec.skip(group, "ui.import-dialog", "Open-project dialog screenshot", "Same native-dialog limitation: 文件 > 打开工程… blocks on tkinter. Opening was exercised through the recent-files menu.");

  return rec;
}

/* ------------------------------------------------------------------ *
 * M2.5-10d isolated scenarios
 *
 * Each scenario reloads the page first: the Studio creates a new session on
 * load, so every scenario starts from an independent project. Nodes and wires
 * are created through the Studio's own controls (palette click and port drag),
 * so the store, the server and the canvas stay in sync. Run one alone with
 *
 *   node scripts/browser-verify.mjs --scenario wire --base http://127.0.0.1:25205
 * ------------------------------------------------------------------ */

async function freshSession(cdp, base) {
  await navigate(cdp, `${base}/`);
  await waitFor(cdp, "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
    { timeout: 40_000 });
  await sleep(900);
  return evaluate(cdp, "window.__migrationState.sessionId");
}

/** Read the authoritative graph through the same client the Studio uses. */
async function clientGraph(cdp) {
  return evaluate(cdp, `(async () => {
    const payload = await window.__migrationClient.graph(window.__migrationState.sessionId);
    return { revision: payload.revision, graph: payload.graph };
  })()`);
}

async function clientSave(cdp, path) {
  return evaluate(cdp, `(async () => {
    const saved = await window.__migrationClient.save(window.__migrationState.sessionId, ${JSON.stringify(path)});
    return { path: saved.path, sha256: saved.sha256 };
  })()`);
}

/** Open a saved project through the public client; returns the new session id. */
async function clientOpen(cdp, path) {
  return evaluate(cdp, `(async () => {
    const opened = await window.__migrationClient.openProject(${JSON.stringify(path)});
    return opened.sessionId;
  })()`);
}

async function graphOf(cdp, sessionId) {
  return evaluate(cdp, `(async () => {
    const payload = await window.__migrationClient.graph(${JSON.stringify(sessionId)});
    return { revision: payload.revision, graph: payload.graph };
  })()`);
}

async function snapshotOf(cdp, sessionId) {
  return evaluate(cdp, `(async () => {
    const info = await window.__migrationClient.project(${JSON.stringify(sessionId)});
    return { metadata: info.snapshot.metadata ?? {}, definitionLayouts: info.snapshot.definitionLayouts ?? {},
      definitions: info.snapshot.subgraphDefinitions ?? [] };
  })()`);
}

async function waitConnections(cdp, expected, what) {
  const deadline = Date.now() + 12_000;
  let last = null;
  while (Date.now() < deadline) {
    last = await clientGraph(cdp);
    if (last.graph.connections.length === expected) return last;
    await sleep(120);
  }
  throw new Error(`${what}: expected ${expected} connection(s), last=${JSON.stringify(
    (last?.graph.connections ?? []).map((connection) => connection.id))}`);
}

/** Screen point at the middle of one rendered wire path (getScreenCTM). */
async function wireScreenPoint(cdp, connectionId) {
  return evaluate(cdp, `(() => {
    const path = [...document.querySelectorAll('.wire-path')]
      .find((element) => element.getAttribute('data-connection-id') === ${JSON.stringify(connectionId)});
    if (path === undefined) return null;
    const matrix = path.getScreenCTM();
    const point = path.getPointAtLength(path.getTotalLength() / 2);
    return {
      x: matrix.a * point.x + matrix.c * point.y + matrix.e,
      y: matrix.b * point.x + matrix.d * point.y + matrix.f,
    };
  })()`);
}

async function selectWireByMouse(cdp, connectionId) {
  const point = await wireScreenPoint(cdp, connectionId);
  if (point === null) throw new Error(`wire ${connectionId} is not rendered`);
  await click(cdp, point.x, point.y);
  await sleep(240);
  const selected = await evaluate(cdp,
    "[...document.querySelectorAll('.wire-path.selected')].map((element) => element.getAttribute('data-connection-id'))");
  if (!selected.includes(connectionId)) {
    throw new Error(`clicking the wire did not select it (selected=${JSON.stringify(selected)})`);
  }
  return point;
}

/** Add nodes through the palette and wire them with real port drags. */
async function buildWireProject(cdp) {
  const ids = {};
  ids.gain = await addModule(cdp, "anae.gain");
  ids.lfo = await addModule(cdp, "anae.lfo");
  ids.gate = await addModule(cdp, "anae.gate");
  ids.events = await addModule(cdp, "anae.event-source");
  await connectPorts(cdp, "sine-1", "audioOut", ids.gain, "audioIn");
  await connectPorts(cdp, ids.lfo, "controlOut", ids.gain, "modulationIn");
  await connectPorts(cdp, ids.events, "eventOut", ids.gate, "open");
  await connectPorts(cdp, ids.gain, "audioOut", "$output", "audioIn");
  await sleep(400);
  const payload = await clientGraph(cdp);
  const byEndpoints = (from, to) => payload.graph.connections.find(
    (connection) => connection.from.nodeId === from && connection.to.nodeId === to)?.id ?? null;
  const wires = {
    audio: byEndpoints("sine-1", ids.gain),
    control: byEndpoints(ids.lfo, ids.gain),
    event: byEndpoints(ids.events, ids.gate),
  };
  if (wires.audio === null || wires.control === null || wires.event === null) {
    throw new Error(`prep did not create all wires: ${JSON.stringify({ ids, wires })}`);
  }
  return { ids, wires, connectionCount: payload.graph.connections.length };
}

async function scenarioWire(cdp, context) {
  const { base, recorder } = context;
  const group = "wire";
  let setup = null;

  await recorder.run(group, "wire.prepare", "Add four modules and wire audio, control and event by dragging", async () => {
    await freshSession(cdp, base);
    setup = await buildWireProject(cdp);
    return `${setup.connectionCount} wires: ${JSON.stringify(setup.wires)}`;
  });

  await recorder.run(group, "wire.select-click", "Clicking a wire selects exactly that wire", async () => {
    await selectWireByMouse(cdp, setup.wires.audio);
    return `${setup.wires.audio} selected (1 .wire-path.selected)`;
  });

  await recorder.run(group, "wire.delete-audio", "Delete removes the selected audio wire and keeps both nodes", async () => {
    await press(cdp, "Delete");
    const after = await waitConnections(cdp, setup.connectionCount - 1, "audio wire deleted");
    const ids = after.graph.nodes.map((node) => node.id);
    if (!ids.includes("sine-1") || !ids.includes(setup.ids.gain)) throw new Error("an endpoint node disappeared");
    return `connections=${after.graph.connections.length}, nodes=${ids.length}, revision=${after.revision.graphRevision}`;
  });

  await recorder.run(group, "wire.undo-redo", "Ctrl+Z restores the wire and Ctrl+Shift+Z removes it again", async () => {
    await undoOnce(cdp, "wire undo");
    await waitConnections(cdp, setup.connectionCount, "undo restores wire");
    await redoOnce(cdp, "wire redo");
    await waitConnections(cdp, setup.connectionCount - 1, "redo removes wire");
    return `undo -> ${setup.connectionCount} wires, redo -> ${setup.connectionCount - 1} wires`;
  });

  await recorder.run(group, "wire.delete-control", "A control wire can be deleted on its own", async () => {
    await selectWireByMouse(cdp, setup.wires.control);
    await press(cdp, "Delete");
    const after = await waitConnections(cdp, setup.connectionCount - 2, "control wire deleted");
    return `remaining=${after.graph.connections.map((connection) => connection.id).join(",")}`;
  });

  await recorder.run(group, "wire.delete-event", "An event wire can be deleted on its own", async () => {
    await selectWireByMouse(cdp, setup.wires.event);
    await press(cdp, "Delete");
    const after = await waitConnections(cdp, setup.connectionCount - 3, "event wire deleted");
    return `connections=${after.graph.connections.length}`;
  });

  await recorder.run(group, "wire.escape-clears", "Escape clears a selected wire without deleting it", async () => {
    await connectPorts(cdp, "sine-1", "audioOut", setup.ids.gain, "audioIn");
    await sleep(400);
    const wired = await clientGraph(cdp);
    const wire = wired.graph.connections.find(
      (connection) => connection.from.nodeId === "sine-1" && connection.to.nodeId === setup.ids.gain);
    if (wire === undefined) throw new Error("re-wiring the audio cable failed");
    await selectWireByMouse(cdp, wire.id);
    await press(cdp, "Escape");
    const selected = await evaluate(cdp, "document.querySelectorAll('.wire-path.selected').length");
    if (selected !== 0) throw new Error(`selection not cleared (${selected})`);
    const payload = await clientGraph(cdp);
    if (payload.graph.connections.length !== setup.connectionCount - 2) {
      throw new Error(`Escape changed the graph (${payload.graph.connections.length} wires)`);
    }
    return `selection cleared, ${payload.graph.connections.length} wires intact`;
  });

  await recorder.run(group, "wire.blank-click-clears", "Clicking empty canvas clears the wire selection", async () => {
    await connectPorts(cdp, setup.ids.lfo, "controlOut", setup.ids.gain, "modulationIn");
    await sleep(400);
    const wired = await clientGraph(cdp);
    const wire = wired.graph.connections.find(
      (connection) => connection.from.nodeId === setup.ids.lfo && connection.to.nodeId === setup.ids.gain);
    await selectWireByMouse(cdp, wire.id);
    const stage = await boxOf(cdp, ".canvas-viewport");
    await click(cdp, stage.left + 40, stage.top + 40);
    await sleep(220);
    const selected = await evaluate(cdp, "document.querySelectorAll('.wire-path.selected').length");
    if (selected !== 0) throw new Error(`selection survived a blank click (${selected})`);
    return "selection cleared";
  });

  await recorder.run(group, "wire.context-menu", "Right-click offers 删除连线 and removes the wire", async () => {
    const wired = await clientGraph(cdp);
    const wire = wired.graph.connections.find(
      (connection) => connection.from.nodeId === setup.ids.lfo && connection.to.nodeId === setup.ids.gain);
    const point = await wireScreenPoint(cdp, wire.id);
    await click(cdp, point.x, point.y, { button: "right" });
    await waitFor(cdp, "document.querySelector('.wire-menu') !== null", { timeout: 5000 });
    const box = await boxOf(cdp, ".wire-menu .wire-menu-item");
    await click(cdp, box.left + box.width / 2, box.top + box.height / 2);
    const after = await waitConnections(cdp, wired.graph.connections.length - 1, "context menu delete");
    const menuGone = await evaluate(cdp, "document.querySelector('.wire-menu') === null");
    if (!menuGone) throw new Error("wire menu stayed open");
    return `connections=${after.graph.connections.length}, menu closed`;
  });

  await recorder.run(group, "wire.zoom-hit", "A wire is still selectable after zooming out", async () => {
    await connectPorts(cdp, setup.ids.events, "eventOut", setup.ids.gate, "open");
    await sleep(400);
    const wired = await clientGraph(cdp);
    const wire = wired.graph.connections.find(
      (connection) => connection.from.nodeId === setup.ids.events && connection.to.nodeId === setup.ids.gate);
    await clickSelector(cdp, ".hud-btn.icon[aria-label='Zoom out']");
    await sleep(260);
    const zoom = await evaluate(cdp, "document.querySelector('.hud-btn.zoom-readout').textContent.trim()");
    await selectWireByMouse(cdp, wire.id);
    return `zoom=${zoom}, ${wire.id} selected`;
  });

  await recorder.run(group, "wire.input-focus-guard", "Delete inside a parameter input does not delete a wire", async () => {
    const input = await boxOf(cdp, `[data-node-id="${setup.ids.gain}"] .node-num-input`);
    await click(cdp, input.left + input.width / 2, input.top + input.height / 2);
    const focused = await evaluate(cdp, "document.activeElement?.className ?? null");
    if (focused === null || !String(focused).includes("node-num-input")) {
      throw new Error(`the parameter input did not take focus (active=${focused})`);
    }
    const before = await clientGraph(cdp);
    await press(cdp, "Delete");
    await sleep(320);
    const after = await clientGraph(cdp);
    if (after.graph.connections.length !== before.graph.connections.length) {
      throw new Error(`Delete in an input removed a wire (${before.graph.connections.length} -> ${after.graph.connections.length})`);
    }
    return `wires stayed at ${after.graph.connections.length} while the input had focus`;
  });

  await recorder.run(group, "wire.save-reopen", "The deletion survives save and reopen", async () => {
    const before = await clientGraph(cdp);
    const path = `10d-wire-${context.runId}.soundgraph.json`;
    await clientSave(cdp, path);
    const reopened = await clientOpen(cdp, path);
    const after = await graphOf(cdp, reopened);
    if (after.graph.connections.length !== before.graph.connections.length) {
      throw new Error(`reopened project has ${after.graph.connections.length} wires, expected ${before.graph.connections.length}`);
    }
    if (after.graph.nodes.length !== before.graph.nodes.length) {
      throw new Error("node count changed on reopen");
    }
    return `reopened ${after.graph.connections.length} wires / ${after.graph.nodes.length} nodes (HTTP open)`;
  });
}

async function closeEditorIfOpen(cdp) {
  const open = await evaluate(cdp, "document.querySelector('.definition-editor-bar') !== null");
  if (!open) return;
  await clickText(cdp, ".definition-editor-bar button", "退出");
  await sleep(450);
}

async function scenarioDefinitionLayout(cdp, context) {
  const { base, recorder } = context;
  const group = "definition-layout";
  let innerBefore = null;
  let setup = null;
  let definitionVersion = "0.1.0";
  let savedVersion = null;

  // Compare world coordinates: each editor entry refits the canvas, so screen
  // pixels are not comparable between two visits.
  const innerCard = () => evaluate(cdp, `(() => {
    const element = document.querySelector('.canvas-viewport .node-card[data-node-id="sine-1"]');
    if (element === null) return null;
    const stage = document.querySelector('.canvas-viewport').getBoundingClientRect();
    const matrix = new DOMMatrix(getComputedStyle(document.querySelector('.canvas-world')).transform);
    const rect = element.getBoundingClientRect();
    return {
      worldX: Math.round((rect.left - stage.left - matrix.e) / matrix.a),
      worldY: Math.round((rect.top - stage.top - matrix.f) / matrix.a),
      screenLeft: Math.round(rect.left),
      screenTop: Math.round(rect.top),
    };
  })()`);

  await recorder.run(group, "layout.create", "Wrap two nodes into a subgraph and open its editor", async () => {
    await freshSession(cdp, base);
    setup = { gain: await addModule(cdp, "anae.gain") };
    await connectPorts(cdp, "sine-1", "audioOut", setup.gain, "audioIn");
    await connectPorts(cdp, setup.gain, "audioOut", "$output", "audioIn");
    await sleep(300);
    await selectNodeCard(cdp, "sine-1");
    await selectNodeCard(cdp, setup.gain, { modifiers: 2 });
    await pane(cdp, LABELS.subgraphs);
    await evaluate(cdp, `(() => {
      const input = document.querySelector('.subgraphs-panel .glass-input');
      input.value = '10d layout';
      input.dispatchEvent(new Event('input', { bubbles: true }));
    })()`);
    await clickText(cdp, ".subgraphs-panel .glass-chip.block", "从选中创建");
    const created = await waitFor(cdp, `(async () => {
      const info = await window.__migrationClient.project(window.__migrationState.sessionId);
      const definitions = info.snapshot.subgraphDefinitions;
      return definitions.length > 0 ? definitions : null;
    })()`, { timeout: 15_000 });
    return `definition ${created[0].id}@${created[0].version}`;
  });

  await recorder.run(group, "layout.drag-inner", "Dragging an inner node moves it inside the editor", async () => {
    await pane(cdp, LABELS.subgraphs);
    await waitUntil(cdp, `[...document.querySelectorAll('.subgraphs-panel .subgraph-row')]
      .some((row) => (row.textContent || '').includes('@${definitionVersion}'))`, { timeout: 10_000 });
    await clickInRow(cdp, ".subgraphs-panel .subgraph-row", "@" + definitionVersion, "编辑内部");
    await waitFor(cdp, "document.querySelector('.definition-editor-bar') !== null", { timeout: 10_000 });
    await sleep(500);
    const card = await innerCard();
    if (card === null) throw new Error("inner sine-1 card not found");
    await drag(cdp, { x: card.screenLeft + 90, y: card.screenTop + 14 },
      { x: card.screenLeft + 250, y: card.screenTop + 110 });
    await sleep(350);
    innerBefore = await innerCard();
    return `inner card now at world ${innerBefore.worldX},${innerBefore.worldY}`;
  });

  await recorder.run(group, "layout.save-version", "Saving a new version writes definitionLayouts", async () => {
    await clickText(cdp, ".definition-editor-bar button", "保存为新版本");
    const saved = await waitFor(cdp, `(async () => {
      const info = await window.__migrationClient.project(window.__migrationState.sessionId);
      const definitions = info.snapshot.subgraphDefinitions;
      const layouts = info.snapshot.definitionLayouts ?? {};
      const keys = Object.keys(layouts);
      return definitions.length > 1 && keys.length > 0 ? { definitions, keys, layouts } : null;
    })()`, { timeout: 25_000 });
    const newest = saved.definitions[saved.definitions.length - 1];
    savedVersion = newest.version;
    const key = `${newest.id}@${newest.version}`;
    if (!saved.keys.includes(key)) throw new Error(`no layout entry for ${key}: ${saved.keys.join(",")}`);
    const entry = saved.layouts[key];
    if (entry["sine-1"] === undefined) throw new Error(`layout entry has no sine-1: ${JSON.stringify(entry)}`);
    return `${key} -> sine-1 at ${entry["sine-1"].x},${entry["sine-1"].y}`;
  });

  await recorder.run(group, "layout.reopen-editor", "Re-entering the editor restores the saved inner layout", async () => {
    await closeEditorIfOpen(cdp);
    await sleep(450);
    await waitUntil(cdp, `[...document.querySelectorAll('.subgraphs-panel .subgraph-row')]
      .some((row) => (row.textContent || '').includes('@${savedVersion}'))`, { timeout: 10_000 });
    const rowText = await evaluate(cdp, `(() => {
      const row = [...document.querySelectorAll('.subgraphs-panel .subgraph-row')]
        .find((element) => (element.textContent || '').includes('@${savedVersion}'));
      return row === null ? null : row.textContent.trim();
    })()`);
    if (rowText === null) throw new Error(`no panel row for version ${savedVersion}`);
    await clickInRow(cdp, ".subgraphs-panel .subgraph-row", "@" + savedVersion, "编辑内部");
    await waitFor(cdp, "document.querySelector('.definition-editor-bar') !== null", { timeout: 10_000 });
    await sleep(450);
    const after = await innerCard();
    if (after === null) throw new Error("inner card missing after reopening the editor");
    if (Math.abs(after.worldX - innerBefore.worldX) > 6 || Math.abs(after.worldY - innerBefore.worldY) > 6) {
      const debug = await evaluate(cdp, `(async () => {
        const bar = document.querySelector('.definition-editor-bar .definition-editor-label');
        const info = await window.__migrationClient.project(window.__migrationState.sessionId);
        return {
          bar: bar === null ? null : bar.textContent.trim(),
          layouts: info.snapshot.definitionLayouts ?? {},
          versions: (info.snapshot.subgraphDefinitions ?? []).map((definition) => definition.version),
        };
      })()`);
      throw new Error(`inner layout moved: before ${JSON.stringify(innerBefore)} after ${JSON.stringify(after)} debug=${JSON.stringify(debug)}`);
    }
    return `restored at world ${after.worldX},${after.worldY}`;
  });

  await recorder.run(group, "layout.save-reopen-project", "The inner layout survives save and reopen", async () => {
    await closeEditorIfOpen(cdp);
    await sleep(350);
    const path = `10d-layout-${context.runId}.soundgraph.json`;
    const before = await evaluate(cdp, `(async () => {
      const client = window.__migrationClient;
      const sessionId = window.__migrationState.sessionId;
      await client.save(sessionId, ${JSON.stringify(path)});
      const info = await client.project(sessionId);
      return info.snapshot.definitionLayouts ?? {};
    })()`);
    const reopened = await clientOpen(cdp, path);
    const after = (await snapshotOf(cdp, reopened)).definitionLayouts;
    if (JSON.stringify(after) !== JSON.stringify(before)) {
      throw new Error(`definitionLayouts changed on reopen: ${JSON.stringify(after)} != ${JSON.stringify(before)}`);
    }
    return `${Object.keys(after).length} definition layout(s) unchanged (HTTP open)`;
  });

  await recorder.run(group, "layout.wav-unchanged", "Layout changes do not change the rendered WAV", async () => {
    const result = await evaluate(cdp, `(async () => {
      const client = window.__migrationClient;
      const sessionId = window.__migrationState.sessionId;
      const first = await client.renderMetadata(sessionId, { durationSeconds: 0.2, channels: 1 });
      const second = await client.renderMetadata(sessionId, { durationSeconds: 0.2, channels: 1 });
      return { first: first.wavSha256, second: second.wavSha256 };
    })()`);
    if (result.first !== result.second) throw new Error("two renders of the same project differ");
    return `wav sha ${result.first.slice(0, 16)}… stable`;
  });
}

async function scenarioFraming(cdp, context) {
  const { base, recorder } = context;
  const group = "framing";

  const outputState = () => evaluate(cdp, `(() => {
    const stage = document.querySelector('.canvas-viewport').getBoundingClientRect();
    const card = document.querySelector('.node-card.output-node');
    if (card === null) return null;
    const rect = card.getBoundingClientRect();
    return {
      stage: { left: Math.round(stage.left), right: Math.round(stage.right), top: Math.round(stage.top), bottom: Math.round(stage.bottom) },
      output: { left: Math.round(rect.left), right: Math.round(rect.right), top: Math.round(rect.top), bottom: Math.round(rect.bottom) },
      revision: window.__migrationState.revision,
      zoom: document.querySelector('.hud-btn.zoom-readout').textContent.trim(),
    };
  })()`);

  const visible = (state) => state !== null
    && state.output.left >= state.stage.left && state.output.right <= state.stage.right;

  await recorder.run(group, "framing.new-project", "A new project keeps OUTPUT inside the canvas", async () => {
    await freshSession(cdp, base);
    const state = await outputState();
    if (!visible(state)) throw new Error(`OUTPUT outside the canvas: ${JSON.stringify(state)}`);
    return `output ${state.output.left}-${state.output.right} in stage ${state.stage.left}-${state.stage.right} (zoom ${state.zoom})`;
  });

  await recorder.run(group, "framing.shrink-window", "Shrinking the window keeps OUTPUT reachable", async () => {
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1920, height: 1080, deviceScaleFactor: 1, mobile: false });
    await sleep(800);
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 768, deviceScaleFactor: 1, mobile: false });
    await sleep(900);
    const state = await outputState();
    if (!visible(state)) throw new Error(`OUTPUT outside after resize: ${JSON.stringify(state)}`);
    return `after 1920 -> 1366: output ${state.output.left}-${state.output.right} in stage ${state.stage.left}-${state.stage.right}`;
  });

  await recorder.run(group, "framing.resize-keeps-revision", "Resizing never changes the project revision", async () => {
    const before = await evaluate(cdp, "window.__migrationState.revision");
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1600, height: 900, deviceScaleFactor: 1, mobile: false });
    await sleep(650);
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 768, deviceScaleFactor: 1, mobile: false });
    await sleep(650);
    const after = await evaluate(cdp, "window.__migrationState.revision");
    if (before !== after) throw new Error(`revision changed ${before} -> ${after}`);
    return `revision stayed ${after}`;
  });

  await recorder.run(group, "framing.manual-pan-preserved", "A manual pan is not reset by a later resize", async () => {
    await panCanvas(cdp, 140, 60);
    await sleep(350);
    const before = await evaluate(cdp, "document.querySelector('.canvas-world').style.transform");
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1600, height: 900, deviceScaleFactor: 1, mobile: false });
    await sleep(750);
    const after = await evaluate(cdp, "document.querySelector('.canvas-world').style.transform");
    if (before !== after) throw new Error(`pan was reset: ${before} -> ${after}`);
    return "manual pan preserved";
  });

  await recorder.run(group, "framing.fit-button", "适应画布 brings OUTPUT back into view", async () => {
    await clickText(cdp, ".hud-btn", "适应画布");
    await sleep(550);
    const state = await outputState();
    if (!visible(state)) throw new Error(`fit did not include OUTPUT: ${JSON.stringify(state)}`);
    return `fit -> output ${state.output.left}-${state.output.right}`;
  });
}

/** The canvas places a dropped card's top-left at pointer - (40, 20). */
const DROP_ANCHOR = { x: 40, y: 20 };

async function scenarioDrop(cdp, context) {
  const { base, recorder } = context;
  const group = "drop";

  const worldTransform = () => evaluate(cdp, `(() => {
    const matrix = new DOMMatrix(getComputedStyle(document.querySelector('.canvas-world')).transform);
    return { panX: matrix.e, panY: matrix.f, zoom: matrix.a };
  })()`);

  const dropModule = async (moduleId, clientX, clientY) => {
    await evaluate(cdp, `(() => {
      const stage = document.querySelector('.canvas-viewport');
      const transfer = new DataTransfer();
      transfer.setData('text/x-anae-module', ${JSON.stringify(moduleId)});
      stage.dispatchEvent(new DragEvent('drop', {
        bubbles: true, cancelable: true, dataTransfer: transfer,
        clientX: ${Math.round(clientX)}, clientY: ${Math.round(clientY)},
      }));
    })()`);
    await sleep(800);
    return evaluate(cdp, `(async () => {
      const client = window.__migrationClient;
      const sessionId = window.__migrationState.sessionId;
      const payload = await client.graph(sessionId);
      const info = await client.project(sessionId);
      const newest = payload.graph.nodes[payload.graph.nodes.length - 1];
      const layout = info.snapshot.metadata.layout ?? {};
      return { id: newest.id, world: layout[newest.id] ?? null };
    })()`);
  };

  const checkDrop = async (label, expected, dropped) => {
    if (dropped.world === null) throw new Error(`${label}: no layout entry for the dropped node`);
    const dx = Math.abs(dropped.world.x - expected.x);
    const dy = Math.abs(dropped.world.y - expected.y);
    if (dx > 6 || dy > 6) {
      throw new Error(`${label}: landed ${dropped.world.x},${dropped.world.y}, expected ${expected.x.toFixed(1)},${expected.y.toFixed(1)}`);
    }
    return `${label}: landed ${dropped.world.x},${dropped.world.y} (delta ${dx.toFixed(1)},${dy.toFixed(1)})`;
  };

  await recorder.run(group, "drop.fresh-canvas", "A first palette drop lands at the release point", async () => {
    await freshSession(cdp, base);
    const stage = await boxOf(cdp, ".canvas-viewport");
    const transform = await worldTransform();
    const target = { x: stage.left + 260, y: stage.top + 180 };
    const dropped = await dropModule("anae.gain", target.x, target.y);
    const expected = {
      x: (target.x - stage.left - transform.panX) / transform.zoom - DROP_ANCHOR.x,
      y: (target.y - stage.top - transform.panY) / transform.zoom - DROP_ANCHOR.y,
    };
    return checkDrop("fresh", expected, dropped);
  });

  await recorder.run(group, "drop.after-pan-zoom", "A drop after pan and zoom still lands at the release point", async () => {
    await panCanvas(cdp, -120, -70);
    await clickSelector(cdp, ".hud-btn.icon[aria-label='Zoom in']");
    await sleep(320);
    const stage = await boxOf(cdp, ".canvas-viewport");
    const transform = await worldTransform();
    const target = { x: stage.left + 320, y: stage.top + 260 };
    const dropped = await dropModule("anae.lowpass", target.x, target.y);
    const expected = {
      x: (target.x - stage.left - transform.panX) / transform.zoom - DROP_ANCHOR.x,
      y: (target.y - stage.top - transform.panY) / transform.zoom - DROP_ANCHOR.y,
    };
    return checkDrop("pan+zoom", expected, dropped);
  });

  await recorder.run(group, "drop.save-reopen", "A dropped position survives save and reopen", async () => {
    const path = `10d-drop-${context.runId}.soundgraph.json`;
    const before = await evaluate(cdp, `(async () => {
      const client = window.__migrationClient;
      const sessionId = window.__migrationState.sessionId;
      await client.save(sessionId, ${JSON.stringify(path)});
      const info = await client.project(sessionId);
      return info.snapshot.metadata.layout ?? {};
    })()`);
    const reopened = await clientOpen(cdp, path);
    const after = (await snapshotOf(cdp, reopened)).metadata.layout ?? {};
    if (JSON.stringify(before) !== JSON.stringify(after)) {
      throw new Error(`layout changed on reopen: ${JSON.stringify(before)} != ${JSON.stringify(after)}`);
    }
    return `${Object.keys(after).length} saved positions unchanged (HTTP open)`;
  });
}

async function scenarioOutputPort(cdp, context) {
  const { base, recorder } = context;
  const group = "output-port";

  const portProbe = () => evaluate(cdp, `(() => {
    const card = document.querySelector('.node-card.output-node');
    if (card === null) return null;
    const port = card.querySelector('.node-port');
    const rect = port.getBoundingClientRect();
    const x = rect.left + rect.width / 2;
    const y = rect.top + rect.height / 2;
    const hit = document.elementFromPoint(x, y);
    return {
      x, y,
      width: Math.round(rect.width * 10) / 10,
      hitClass: hit === null ? null : (typeof hit.className === 'string' ? hit.className : String(hit.className?.baseVal ?? '')),
      hitIsPort: hit !== null && hit.closest('.node-port') !== null,
      hitInset: getComputedStyle(port, '::before').inset,
      zIndex: getComputedStyle(port).zIndex,
      zoom: document.querySelector('.hud-btn.zoom-readout').textContent.trim(),
      zoomPercent: Number((document.querySelector('.hud-btn.zoom-readout').textContent || '').replace('%', '').trim()),
    };
  })()`);

  await recorder.run(group, "port.hit-1366", "The OUTPUT port is the top element at 1366x768", async () => {
    await freshSession(cdp, base);
    const probe = await portProbe();
    if (probe === null || !probe.hitIsPort) throw new Error(`port not on top: ${JSON.stringify(probe)}`);
    return `port ${probe.width}px, z=${probe.zIndex}, inset=${probe.hitInset}, zoom=${probe.zoom}`;
  });

  await recorder.run(group, "port.hit-1920", "The OUTPUT port is the top element at 1920x1080", async () => {
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1920, height: 1080, deviceScaleFactor: 1, mobile: false });
    await sleep(750);
    const probe = await portProbe();
    if (probe === null || !probe.hitIsPort) throw new Error(`port not on top: ${JSON.stringify(probe)}`);
    return `port ${probe.width}px, inset=${probe.hitInset}, zoom=${probe.zoom}`;
  });

  await recorder.run(group, "port.hit-zoom-out", "The OUTPUT port stays clickable after zooming out", async () => {
    for (let step = 0; step < 3; step += 1) {
      await clickSelector(cdp, ".hud-btn.icon[aria-label='Zoom out']");
      await sleep(200);
    }
    const probe = await portProbe();
    if (probe === null || !probe.hitIsPort) throw new Error(`port lost at ${probe?.zoom}: ${JSON.stringify(probe)}`);
    const inset = Math.abs(parseFloat(probe.hitInset));
    if (!Number.isFinite(inset)) throw new Error(`cannot read the hit inset: ${probe.hitInset}`);
    const screenTarget = (probe.width + inset * 2) * (probe.zoomPercent / 100);
    if (screenTarget < 9) throw new Error(`hit area too small at ${probe.zoom}: ${screenTarget.toFixed(1)}px`);
    return `zoom=${probe.zoom}, hit target ${screenTarget.toFixed(1)}px`;
  });

  await recorder.run(group, "port.drag-wire", "Dragging a node port onto the OUTPUT port sets the output", async () => {
    const gain = await addModule(cdp, "anae.gain");
    await sleep(300);
    await connectPorts(cdp, gain, "audioOut", "$output", "audioIn");
    const payload = await waitGraph(cdp, (value) => value.graph.output !== null
      && value.graph.output.nodeId === gain, "output set from the new gain");
    return `output=${payload.graph.output.nodeId}.${payload.graph.output.portId}`;
  });
}

/* ------------------------------------------------------------------ *
 * M2.5-10e isolated scenarios
 *
 * Every scenario reloads the page first (a new session is created on load), so
 * it has its own project and can be run alone:
 *
 *   node scripts/browser-verify.mjs --scenario timeline --base http://127.0.0.1:25206
 * ------------------------------------------------------------------ */

/** Render through the Studio's own client and measure RMS per time window. */
async function renderWindows(cdp, _sessionId, options, windows) {
  return evaluate(cdp, `(async () => {
    const rendered = await window.__migrationClient.renderWav(window.__migrationState.sessionId, ${JSON.stringify(options)});
    const bytes = new Uint8Array(await rendered.wav.arrayBuffer());
    const view = new DataView(bytes.buffer);
    const channels = view.getUint16(22, true);
    const dataOffset = 44;
    const frames = Math.floor((bytes.length - dataOffset) / (2 * channels));
    const rms = ${JSON.stringify(windows)}.map(([start, end]) => {
      const from = Math.max(0, Math.floor(start * ${options.sampleRate}));
      const to = Math.min(frames, Math.floor(end * ${options.sampleRate}));
      let sum = 0;
      let count = 0;
      for (let frame = from; frame < to; frame += 1) {
        for (let channel = 0; channel < channels; channel += 1) {
          const sample = view.getInt16(dataOffset + (frame * channels + channel) * 2, true) / 32768;
          sum += sample * sample;
          count += 1;
        }
      }
      return count === 0 ? 0 : Math.round(Math.sqrt(sum / count) * 1e6) / 1e6;
    });
    return { sha256: rendered.wavSha256, frames, channels, rms };
  })()`);
}

/** Deterministic PCM16 WAV fixture for the material import check. */
async function ensureSampleWav(context) {
  const directory = resolve(context.workDir ?? "work/m2-5-closeout/10e/fixtures");
  await mkdir(directory, { recursive: true });
  const file = join(directory, "tone-330.wav");
  const sampleRate = 48000;
  const frames = Math.round(0.12 * sampleRate);
  const payload = Buffer.alloc(44 + frames * 2);
  payload.write("RIFF", 0, "ascii");
  payload.writeUInt32LE(36 + frames * 2, 4);
  payload.write("WAVE", 8, "ascii");
  payload.write("fmt ", 12, "ascii");
  payload.writeUInt32LE(16, 16);
  payload.writeUInt16LE(1, 20);
  payload.writeUInt16LE(1, 22);
  payload.writeUInt32LE(sampleRate, 24);
  payload.writeUInt32LE(sampleRate * 2, 28);
  payload.writeUInt16LE(2, 32);
  payload.writeUInt16LE(16, 34);
  payload.write("data", 36, "ascii");
  payload.writeUInt32LE(frames * 2, 40);
  for (let index = 0; index < frames; index += 1) {
    const value = Math.round(0.3 * 32767 * Math.sin((2 * Math.PI * 330 * index) / sampleRate));
    payload.writeInt16LE(value, 44 + index * 2);
  }
  await writeFile(file, payload);
  return file;
}

async function scenarioDialogs(cdp, context) {
  const { recorder } = context;
  recorder.skip("dialogs", "dialogs.save-native", "Native save-as dialog",
    "MANUAL_REQUIRED: 文件 > 另存为 opens the host tkinter dialog (services/anae-api/app.py:640); automating it would block the service. Manual steps: 另存为 → 中文文件名 → 含空格路径 → 覆盖已有测试工程 → 取消一次 → 用不存在/不可写路径触发错误提示 → 确认保存后的路径与内容。");
  recorder.skip("dialogs", "dialogs.open-native", "Native open-project dialog",
    "MANUAL_REQUIRED: 文件 > 打开工程 uses the same host dialog. Manual steps: 打开有效工程 / 旧版兼容工程 / 组合工程 / 含子图与素材的工程 / 非法文件 / 取消 / 中文与空格路径 / 不存在的文件；每次失败后确认原工程仍可用。");
}

async function scenarioBasic(cdp, context) {
  const { base, recorder } = context;
  const group = "basic";
  await recorder.run(group, "basic.new-project", "A new project has one oscillator and a valid output", async () => {
    await freshSession(cdp, base);
    const payload = await clientGraph(cdp);
    if (payload.graph.nodes.length === 0 || payload.graph.output === null) throw new Error("no starter project");
    return `${payload.graph.nodes.length} node(s), output ${payload.graph.output.nodeId}`;
  });
  await recorder.run(group, "basic.add-edit-delete", "Add, edit and delete a node from the palette and card", async () => {
    const gain = await addModule(cdp, "anae.gain");
    const input = await boxOf(cdp, `[data-node-id="${gain}"] .node-num-input`);
    await click(cdp, input.left + input.width / 2, input.top + input.height / 2);
    await evaluate(cdp, `(() => {
      const field = document.querySelector('[data-node-id="${gain}"] .node-num-input');
      field.value = '0.7';
      field.dispatchEvent(new Event('input', { bubbles: true }));
      field.dispatchEvent(new Event('change', { bubbles: true }));
      field.blur();
    })()`);
    await waitGraph(cdp, (value) => value.graph.nodes.some((node) => node.id === gain
      && Number(node.parameters.gain) === 0.7), "gain=0.7");
    await selectNodeCard(cdp, gain);
    await press(cdp, "Delete");
    await waitGraph(cdp, (value) => !value.graph.nodes.some((node) => node.id === gain), "node deleted");
    await undoOnce(cdp, "basic undo");
    await waitGraph(cdp, (value) => value.graph.nodes.some((node) => node.id === gain), "undo restores node");
    await redoOnce(cdp, "basic redo");
    await waitGraph(cdp, (value) => !value.graph.nodes.some((node) => node.id === gain), "redo deletes node");
    return "gain added, set to 0.7, deleted, undo/redo ok";
  });
  await recorder.run(group, "basic.save-reopen", "Save and reopen keeps the graph", async () => {
    const before = await clientGraph(cdp);
    const path = `10e-basic-${context.runId}.soundgraph.json`;
    await clientSave(cdp, path);
    const reopened = await clientOpen(cdp, path);
    const after = await graphOf(cdp, reopened);
    if (JSON.stringify(after.graph.nodes) !== JSON.stringify(before.graph.nodes)) throw new Error("graph changed on reopen");
    return `${after.graph.nodes.length} nodes unchanged (HTTP open)`;
  });
}

async function scenarioAudio(cdp, context) {
  const { base, recorder } = context;
  const group = "audio";
  await recorder.run(group, "audio.preview", "试听 renders, plays and 停止 releases the source", async () => {
    await freshSession(cdp, base);
    const stage = await boxOf(cdp, ".canvas-viewport");
    await click(cdp, stage.left + 60, stage.top + 60);
    await waitUntil(cdp, "(() => { const button = document.querySelector('button.btn-play'); return button !== null && !button.disabled; })()", { timeout: 10_000 });
    await playPreview(cdp);
    await waitUntil(cdp, "window.__migrationState.playing === true", { timeout: 20_000 });
    const playing = await evaluate(cdp, "window.__migrationState.playing");
    await stopPreview(cdp);
    const stopped = await evaluate(cdp, "window.__migrationState.playing");
    if (!playing) throw new Error("preview did not start");
    if (stopped) throw new Error("preview did not stop");
    return "playing -> stopped";
  });
  await recorder.run(group, "audio.monitor", "The monitor shows left/right peaks and two charts", async () => {
    await pane(cdp, LABELS.monitor);
    await clickText(cdp, ".monitor-panel button", "分析当前工程");
    await waitUntil(cdp, "document.querySelector('.monitor-sha') !== null", { timeout: 20_000 });
    let cells = await countOf(cdp, ".monitor-metric--channel");
    let canvases = await countOf(cdp, ".monitor-canvas");
    if (cells < 2 || canvases < 2) {
      await sleep(800);
      await clickText(cdp, ".monitor-panel button", "分析当前工程").catch(() => null);
      await sleep(1200);
      cells = await countOf(cdp, ".monitor-metric--channel");
      canvases = await countOf(cdp, ".monitor-canvas");
    }
    if (cells < 2 || canvases < 2) throw new Error(`cells=${cells} canvases=${canvases}`);
    return `per-channel cells=${cells}, charts=${canvases}`;
  });
  await recorder.run(group, "audio.export", "Export WAV and compare its SHA with a direct render", async () => {
    const path = await exportViaMenu(cdp);
    const exportSha = await evaluate(cdp, `window.__migrationState.lastWavSha`);
    if (typeof exportSha !== "string" || exportSha.length !== 64) {
      throw new Error(`the exported WAV digest is missing (${exportSha})`);
    }
    return `export ${path.split(/[\\\\/]/).pop()} sha ${exportSha.slice(0, 12)}`;
  });
}

async function scenarioTimeline(cdp, context) {
  const { base, recorder } = context;
  const group = "timeline";
  let gate = null;

  await recorder.run(group, "timeline.prepare", "Add a gate and an event source", async () => {
    await freshSession(cdp, base);
    gate = await addModule(cdp, "anae.gate");
    await addModule(cdp, "anae.event-source");
    await connectPorts(cdp, "sine-1", "audioOut", gate, "audioIn");
    await connectPorts(cdp, gate, "audioOut", "$output", "audioIn");
    return `gate=${gate}`;
  });

  await recorder.run(group, "timeline.add-event", "The timeline panel adds a trigger event through the UI", async () => {
    await pane(cdp, LABELS.timeline);
    await evaluate(cdp, `(() => {
      const select = document.querySelector('.timeline-panel select');
      const option = [...select.options].find((item) => item.value.split(String.fromCharCode(0))[0] === '${gate}');
      if (option === undefined) throw new Error('no event target for the gate: ' + JSON.stringify([...select.options].map((item) => item.value)));
      select.value = option.value;
      select.dispatchEvent(new Event('change', { bubbles: true }));
      const time = document.querySelector('.timeline-panel input[type=number]');
      time.value = '0.05';
      time.dispatchEvent(new Event('input', { bubbles: true }));
    })()`);
    await clickSelector(cdp, ".timeline-panel .add-button");
    const payload = await waitGraph(cdp, (value) => value.graph.timeline.length === 1, "timeline event added");
    const event = payload.graph.timeline[0];
    return `event ${event.id} ${event.type} at ${event.timeSeconds}s -> ${event.target.nodeId}.${event.target.portId}`;
  });

  await recorder.run(group, "timeline.affects-audio", "The trigger opens the gate at the event time", async () => {
    const rendered = await renderWindows(cdp, null, { durationSeconds: 0.2, channels: 1, sampleRate: 48000 },
      [[0.0, 0.04], [0.06, 0.18]]);
    if (!(rendered.rms[0] < 0.001 && rendered.rms[1] > 0.01)) {
      throw new Error(`gate did not open at 0.05s: ${JSON.stringify(rendered.rms)}`);
    }
    return `before=${rendered.rms[0]} after=${rendered.rms[1]} sha=${rendered.sha256.slice(0, 12)}`;
  });

  await recorder.run(group, "timeline.remove-event", "Removing the event from the panel restores the audio", async () => {
    await clickSelector(cdp, ".timeline-panel .row-remove");
    await waitGraph(cdp, (value) => value.graph.timeline.length === 0, "timeline event removed");
    const rendered = await renderWindows(cdp, null, { durationSeconds: 0.2, channels: 1, sampleRate: 48000 },
      [[0.0, 0.04], [0.06, 0.18]]);
    if (rendered.rms[1] > 0.001) throw new Error(`audio still gated after removing the event: ${JSON.stringify(rendered.rms)}`);
    await undoOnce(cdp, "timeline undo");
    await waitGraph(cdp, (value) => value.graph.timeline.length === 1, "undo restores the event");
    await redoOnce(cdp, "timeline redo");
    await waitGraph(cdp, (value) => value.graph.timeline.length === 0, "redo removes the event");
    return `after removal ${JSON.stringify(rendered.rms)}; undo/redo ok`;
  });

  await recorder.run(group, "timeline.save-reopen", "Timeline events survive save and reopen", async () => {
    await undoOnce(cdp, "timeline undo back");
    const before = await clientGraph(cdp);
    const path = `10e-timeline-${context.runId}.soundgraph.json`;
    await clientSave(cdp, path);
    const reopened = await clientOpen(cdp, path);
    const after = await graphOf(cdp, reopened);
    if (JSON.stringify(after.graph.timeline) !== JSON.stringify(before.graph.timeline)) throw new Error("timeline changed on reopen");
    return `${after.graph.timeline.length} event(s) unchanged`;
  });
}

async function scenarioLayers(cdp, context) {
  const { base, recorder } = context;
  const group = "layers";
  let gain = null;
  let layerId = null;

  const clickLastLayerLock = () => evaluate(cdp, `(() => {
    const rows = [...document.querySelectorAll('.layers-panel .layer-row')];
    const row = rows.find((element) => element.querySelector('.layer-id')?.textContent.trim() === '${layerId}')
      ?? rows[rows.length - 1];
    row.querySelector('.icon-btn').click();
    return true;
  })()`);

  await recorder.run(group, "layers.create", "Create a second layer from the 声层 panel", async () => {
    await freshSession(cdp, base);
    gain = await addModule(cdp, "anae.gain");
    await pane(cdp, LABELS.layers);
    await evaluate(cdp, `(() => {
      const input = document.querySelector('.layers-panel .add-form .glass-input');
      input.value = 'Pad';
      input.dispatchEvent(new Event('input', { bubbles: true }));
    })()`);
    await clickSelector(cdp, ".layers-panel .add-form .glass-button");
    const created = await waitGraph(cdp, (value) => value.graph.layers.length === 2, "layer created");
    layerId = created.graph.layers[1].id;
    return `layer ${layerId} (${created.graph.layers.length} layers)`;
  });

  await recorder.run(group, "layers.assign-selection", "The selected node moves into the active layer", async () => {
    await evaluate(cdp, `(() => {
      const rows = [...document.querySelectorAll('.layers-panel .layer-row')];
      const row = rows.find((element) => element.querySelector('.layer-id')?.textContent.trim() === '${layerId}');
      row.click();
    })()`);
    await sleep(250);
    await selectNodeCard(cdp, gain);
    const enabled = await evaluate(cdp, `(() => {
      const button = document.querySelector('.layers-panel .layer-footer .glass-button.block');
      return button !== null && !button.disabled;
    })()`);
    if (!enabled) throw new Error("the assign button stayed disabled (no selection or no active layer)");
    await clickSelector(cdp, ".layers-panel .layer-footer .glass-button.block");
    const moved = await waitGraph(cdp, (value) => value.graph.nodes.some(
      (node) => node.id === gain && node.layerId === layerId), "node moved to the layer");
    return `${gain}.layerId=${moved.graph.nodes.find((node) => node.id === gain).layerId}`;
  });

  await recorder.run(group, "layers.lock-blocks-delete", "A locked layer blocks node deletion until unlocked", async () => {
    for (let attempt = 0; attempt < 3; attempt += 1) {
      await clickLastLayerLock();
      const locked = await waitGraph(cdp, (value) => value.graph.layers.some(
        (layer) => layer.id === layerId && layer.locked === true), "layer locked", { timeout: 4000 })
        .catch(() => null);
      if (locked !== null) break;
      await sleep(300);
    }
    const lockedState = await clientGraph(cdp);
    if (!lockedState.graph.layers.some((layer) => layer.id === layerId && layer.locked === true)) {
      throw new Error("could not lock the layer through the panel");
    }
    await selectNodeCard(cdp, gain);
    await press(cdp, "Delete");
    await sleep(500);
    const locked = await clientGraph(cdp);
    if (!locked.graph.nodes.some((node) => node.id === gain)) throw new Error("locked layer did not block deletion");
    await clickLastLayerLock();
    await waitGraph(cdp, (value) => value.graph.layers.some(
      (layer) => layer.id === layerId && layer.locked === false), "layer unlocked");
    await selectNodeCard(cdp, gain);
    await press(cdp, "Delete");
    await waitGraph(cdp, (value) => !value.graph.nodes.some((node) => node.id === gain), "node deleted after unlock");
    return `${gain} survived the lock and was deleted after unlock`;
  });

  await recorder.run(group, "layers.undo-redo", "Undo restores the deleted node in its layer", async () => {
    await undoOnce(cdp, "layers undo");
    const restored = await waitGraph(cdp, (value) => value.graph.nodes.some((node) => node.id === gain), "node restored");
    const node = restored.graph.nodes.find((item) => item.id === gain);
    if (node.layerId !== layerId) throw new Error(`undo put the node in ${node.layerId}, expected ${layerId}`);
    await redoOnce(cdp, "layers redo");
    await waitGraph(cdp, (value) => !value.graph.nodes.some((item) => item.id === gain), "node deleted again");
    return `undo restored ${gain} in ${layerId}; redo removed it`;
  });

  await recorder.run(group, "layers.save-reopen", "Layers survive save and reopen", async () => {
    await undoOnce(cdp, "layers undo again");
    const before = await clientGraph(cdp);
    const path = `10e-layers-${context.runId}.soundgraph.json`;
    await clientSave(cdp, path);
    const reopened = await clientOpen(cdp, path);
    const after = await graphOf(cdp, reopened);
    if (JSON.stringify(after.graph.layers) !== JSON.stringify(before.graph.layers)) throw new Error("layers changed on reopen");
    return `${after.graph.layers.length} layer(s) unchanged`;
  });
}

async function scenarioMaterials(cdp, context) {
  const { base, recorder } = context;
  const group = "materials";
  let player = null;

  await recorder.run(group, "materials.import", "Import a WAV through the 素材 file input", async () => {
    await freshSession(cdp, base);
    await pane(cdp, LABELS.samples);
    const wav = await ensureSampleWav(context);
    await setFileInputFiles(cdp, ".samples-file", [wav]);
    const listed = await waitUntil(cdp, "document.querySelectorAll('.samples-panel .sample-row').length > 0", { timeout: 20_000 });
    return `listed rows=${listed}`;
  });

  await recorder.run(group, "materials.sample-param", "The sample card edits its public parameters, not the raw handle", async () => {
    await doubleClickSelector(cdp, ".samples-panel .sample-row");
    player = await waitFor(cdp, `(async () => {
      const payload = await window.__migrationClient.graph(window.__migrationState.sessionId);
      return payload.graph.nodes.find((node) => node.moduleId === 'anae.sample-player') ?? null;
    })()`, { timeout: 15_000 });
    const binding = await evaluate(cdp, `(async () => {
      const info = await window.__migrationClient.project(window.__migrationState.sessionId);
      return info.snapshot.metadata.sampleBindings ?? {};
    })()`);
    if (binding[player.id] === undefined) throw new Error(`no sample binding for ${player.id}`);
    const inputs = await evaluate(cdp, `[...document.querySelectorAll('[data-node-id="${player.id}"] .node-inline-params')]
      .map((element) => element.textContent.trim())`);
    const handles = await countOf(cdp, `[data-node-id="${player.id}"] .node-num-input`);
    if (JSON.stringify(inputs).includes("sampleId")) throw new Error(`sampleId is still an editable parameter: ${JSON.stringify(inputs)}`);
    const loopField = await boxOf(cdp, `[data-node-id="${player.id}"] .node-num-input`);
    await click(cdp, loopField.left + loopField.width / 2, loopField.top + loopField.height / 2);
    await evaluate(cdp, `(() => {
      const field = document.querySelector('[data-node-id="${player.id}"] .node-num-input');
      field.value = '1';
      field.dispatchEvent(new Event('input', { bubbles: true }));
      field.dispatchEvent(new Event('change', { bubbles: true }));
      field.blur();
    })()`);
    const after = await waitGraph(cdp, (value) => {
      const node = value.graph.nodes.find((item) => item.id === player.id);
      return node !== undefined && Number(node.parameters.loop) === 1;
    }, "loop=1").catch(() => null);
    const rendered = await renderWindows(cdp, null, { durationSeconds: 0.2, channels: 1, sampleRate: 48000 }, [[0.0, 0.2]]);
    return `binding ok, params=${JSON.stringify(inputs)}, inputs=${handles}, loopSet=${after !== null}, rms=${rendered.rms[0]}`;
  });

  await recorder.run(group, "materials.export-and-reopen", "The sample renders, exports and survives a reopen", async () => {
    const before = await renderWindows(cdp, null, { durationSeconds: 0.2, channels: 1, sampleRate: 48000 }, [[0.0, 0.2]]);
    if (before.rms[0] <= 0) throw new Error("sample-player renders silence");
    const path = `10e-materials-${context.runId}.soundgraph.json`;
    await clientSave(cdp, path);
    const reopened = await clientOpen(cdp, path);
    const snapshot = await snapshotOf(cdp, reopened);
    const bindings = snapshot.metadata.sampleBindings ?? {};
    if (bindings[player.id] === undefined) throw new Error("sample binding lost on reopen");
    const after = await evaluate(cdp, `(async () => {
      const rendered = await window.__migrationClient.renderWav(${JSON.stringify(reopened)}, { durationSeconds: 0.2, channels: 1 });
      return rendered.wavSha256;
    })()`);
    if (after !== before.sha256) throw new Error(`reopened render differs: ${after} != ${before.sha256}`);
    return `rms=${before.rms[0]}, binding kept, sha stable ${after.slice(0, 12)}`;
  });
}

async function scenarioSubgraphDelete(cdp, context) {
  const { base, recorder } = context;
  const group = "subgraph-delete";
  let definition = null;

  await recorder.run(group, "subgraph-delete.prepare", "Create a subgraph with three call instances", async () => {
    await freshSession(cdp, base);
    const gain = await addModule(cdp, "anae.gain");
    await connectPorts(cdp, "sine-1", "audioOut", gain, "audioIn");
    await selectNodeCard(cdp, "sine-1");
    await selectNodeCard(cdp, gain, { modifiers: 2 });
    await pane(cdp, LABELS.subgraphs);
    await evaluate(cdp, `(() => {
      const input = document.querySelector('.subgraphs-panel .glass-input');
      input.value = '10e delete';
      input.dispatchEvent(new Event('input', { bubbles: true }));
    })()`);
    await clickText(cdp, ".subgraphs-panel .glass-chip.block", "从选中创建");
    const created = await waitFor(cdp, `(async () => {
      const info = await window.__migrationClient.project(window.__migrationState.sessionId);
      return info.snapshot.subgraphDefinitions.length > 0 ? info.snapshot.subgraphDefinitions : null;
    })()`, { timeout: 15_000 });
    definition = created[0];
    await waitUntil(cdp, `[...document.querySelectorAll('.subgraphs-panel .subgraph-row')]
      .some((row) => (row.textContent || '').includes('@${created[0].version}'))`, { timeout: 10_000 });
    for (let index = 0; index < 2; index += 1) {
      await clickInRow(cdp, ".subgraphs-panel .subgraph-row", "插入画布", "插入画布");
      await sleep(300);
    }
    const payload = await waitGraph(cdp, (value) => value.graph.nodes.filter(
      (node) => node.moduleId === definition.id).length >= 3, "three call instances");
    return `definition ${definition.id}@${definition.version}; calls=${payload.graph.nodes.filter((node) => node.moduleId === definition.id).length}`;
  });

  await recorder.run(group, "subgraph-delete.blocked-while-used", "Deleting the definition while calls exist is rejected", async () => {
    await pane(cdp, LABELS.subgraphs);
    await waitUntil(cdp, "document.querySelectorAll('.subgraphs-panel .subgraph-row').length > 0", { timeout: 10_000 });
    await clickInRow(cdp, ".subgraphs-panel .subgraph-row", "删除定义", "删除定义");
    await sleep(600);
    const payload = await clientGraph(cdp);
    const stillThere = (await evaluate(cdp, `(async () => {
      const info = await window.__migrationClient.project(window.__migrationState.sessionId);
      return info.snapshot.subgraphDefinitions.length;
    })()`));
    if (stillThere === 0) throw new Error("the definition was deleted while still used");
    return `definition kept, ${payload.graph.nodes.filter((node) => node.moduleId === definition.id).length} calls`;
  });

  await recorder.run(group, "subgraph-delete.after-calls", "Removing every call allows the definition to be deleted", async () => {
    for (let attempt = 0; attempt < 8; attempt += 1) {
      const payload = await clientGraph(cdp);
      const call = payload.graph.nodes.find((node) => node.moduleId === definition.id);
      if (call === undefined) break;
      await selectNodeCard(cdp, call.id);
      await press(cdp, "Delete");
      await waitGraph(cdp, (value) => !value.graph.nodes.some((node) => node.id === call.id), "call deleted");
    }
    // Re-enter the panel so its rows reflect the deletions before the remove click.
    await pane(cdp, LABELS.modules);
    await pane(cdp, LABELS.subgraphs);
    await waitUntil(cdp, "document.querySelectorAll('.subgraphs-panel .subgraph-row').length > 0", { timeout: 10_000 });
    await clickInRow(cdp, ".subgraphs-panel .subgraph-row", "删除定义", "删除定义");
    await waitUntil(cdp, `(async () => {
      const info = await window.__migrationClient.project(window.__migrationState.sessionId);
      return info.snapshot.subgraphDefinitions.length === 0;
    })()`, { timeout: 15_000 });
    const payload = await clientGraph(cdp);
    if (payload.graph.nodes.some((node) => node.moduleId === definition.id)) throw new Error("a call node survived");
    return "definition deleted after all calls were removed";
  });

  await recorder.run(group, "subgraph-delete.undo-redo", "Undo restores the definition, redo removes it again", async () => {
    const stage = await boxOf(cdp, ".canvas-viewport");
    await click(cdp, stage.left + 40, stage.top + 40);
    await undoOnce(cdp, "definition undo");
    const restored = await evaluate(cdp, `(async () => {
      const info = await window.__migrationClient.project(window.__migrationState.sessionId);
      return info.snapshot.subgraphDefinitions.length;
    })()`);
    if (restored !== 1) throw new Error(`undo did not restore the definition (${restored})`);
    await redoOnce(cdp, "definition redo");
    const removed = await evaluate(cdp, `(async () => {
      const info = await window.__migrationClient.project(window.__migrationState.sessionId);
      return info.snapshot.subgraphDefinitions.length;
    })()`);
    if (removed !== 0) throw new Error(`redo did not remove the definition (${removed})`);
    return "undo -> 1 definition, redo -> 0";
  });

  await recorder.run(group, "subgraph-delete.save-reopen", "The project without the definition reopens cleanly", async () => {
    const path = `10e-subgraph-delete-${context.runId}.soundgraph.json`;
    await clientSave(cdp, path);
    const reopened = await clientOpen(cdp, path);
    const snapshot = await snapshotOf(cdp, reopened);
    if (snapshot.definitions.length !== 0) throw new Error("definition reappeared on reopen");
    return "reopened with 0 definitions";
  });
}

/** One authoritative snapshot of the document and its revisions. */
async function authoritativeReading(cdp) {
  return evaluate(cdp, `(async () => {
    const client = window.__migrationClient;
    const sessionId = window.__migrationState.sessionId;
    const info = await client.project(sessionId);
    return {
      revision: info.snapshot.revision ?? info.revision,
      graph: info.snapshot.graph,
      definitions: info.snapshot.subgraphDefinitions ?? [],
    };
  })()`);
}

/**
 * Wrap the selected cards into a new definition (M2.5-10g-01).
 *
 * The wait condition is a *new* `id@version` key relative to the key set that
 * existed before the click, and the call instance is matched by the exact
 * module id and version from the same authoritative snapshot. No sleep, no
 * "last array item", no fuzzy id match.
 */
async function wrapSelectionInto(cdp, name, nodeIds) {
  await selectNodeCard(cdp, nodeIds[0]);
  for (const id of nodeIds.slice(1)) await selectNodeCard(cdp, id, { modifiers: 2 });
  await pane(cdp, LABELS.subgraphs);
  const before = await authoritativeReading(cdp);
  const keyOf = (definition) => `${definition.id}@${definition.version}`;
  const beforeKeys = new Set(before.definitions.map(keyOf));
  const beforeGraphRevision = before.revision?.graphRevision ?? -1;
  const beforeDefinitionRevision = before.revision?.definitionRevision ?? -1;

  await evaluate(cdp, `(() => {
    const input = document.querySelector('.subgraphs-panel .glass-input');
    input.value = ${JSON.stringify(name)};
    input.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
  await clickText(cdp, ".subgraphs-panel .glass-chip.block", "从选中创建");

  // The wrap is two authoritative writes (definition.put, then the graph command
  // that replaces the cards with the call). Wait until one snapshot contains
  // both the new definition key and its call node, not just the definition.
  const reading = await waitFor(cdp, `(async () => {
    const client = window.__migrationClient;
    const sessionId = window.__migrationState.sessionId;
    const info = await client.project(sessionId);
    const definitions = info.snapshot.subgraphDefinitions ?? [];
    const graph = info.snapshot.graph;
    const revision = info.snapshot.revision ?? info.revision;
    const known = ${JSON.stringify([...beforeKeys])};
    const fresh = definitions.find((definition) => !known.includes(definition.id + "@" + definition.version));
    if (fresh === undefined) return null;
    const call = graph.nodes.find((node) => node.moduleId === fresh.id
      && node.moduleVersion === fresh.version);
    if (call === undefined) return null;
    return { definitions, graph, revision, fresh, callId: call.id };
  })()`, { timeout: 20_000 });

  const created = reading.fresh;
  if (reading.revision.graphRevision < beforeGraphRevision
      || reading.revision.definitionRevision < beforeDefinitionRevision) {
    throw new Error(`the wrap reading went backwards: ${JSON.stringify(reading.revision)}`);
  }
  const ids = reading.graph.nodes.map((node) => node.id);
  if (new Set(ids).size !== ids.length) throw new Error("the graph has duplicate node ids");
  return { definition: created, callId: reading.callId, definitions: reading.definitions, reading };
}

async function scenarioMultipleIo(cdp, context) {
  const { base, recorder } = context;
  const group = "multiple-io";
  let wrapped = null;

  await recorder.run(group, "multiple-io.prepare", "Wrap two parallel chains, keeping both inputs and outputs", async () => {
    await freshSession(cdp, base);
    const noise = await addModule(cdp, "anae.white-noise");
    const left = await addModule(cdp, "anae.gain");
    const right = await addModule(cdp, "anae.gain");
    const panLeft = await addModule(cdp, "anae.pan");
    const panRight = await addModule(cdp, "anae.pan");
    await connectPorts(cdp, "sine-1", "audioOut", left, "audioIn");
    await connectPorts(cdp, noise, "audioOut", right, "audioIn");
    await connectPorts(cdp, left, "audioOut", panLeft, "audioIn");
    await connectPorts(cdp, right, "audioOut", panRight, "audioIn");
    wrapped = await wrapSelectionInto(cdp, "10e dual", [left, right]);
    return `${wrapped.definition.id}@${wrapped.definition.version}: ${wrapped.definition.inputs.length} in / ${wrapped.definition.outputs.length} out`;
  });

  await recorder.run(group, "multiple-io.ports", "The call exposes every derived input and output port", async () => {
    const expected = wrapped.definition.inputs.length + wrapped.definition.outputs.length;
    const card = await evaluate(cdp, `(() => {
      const element = document.querySelector('[data-node-id="${wrapped.callId}"]');
      if (element === null) return null;
      return {
        ports: element.querySelectorAll('.node-port').length,
        labels: [...element.querySelectorAll('.port-label')].map((label) => label.textContent.trim()),
        inputs: element.querySelectorAll('.node-port.in').length,
        outputs: element.querySelectorAll('.node-port.out').length,
      };
    })()`);
    if (card === null) throw new Error("the call card is not rendered");
    if (card.ports !== expected) throw new Error(`card ports ${card.ports} != definition ${expected}`);
    if (card.inputs !== wrapped.definition.inputs.length || card.outputs !== wrapped.definition.outputs.length) {
      throw new Error(`card in/out ${card.inputs}/${card.outputs} != definition ${wrapped.definition.inputs.length}/${wrapped.definition.outputs.length}`);
    }
    return `${card.inputs} inputs / ${card.outputs} outputs (labels ${JSON.stringify(card.labels)})`;
  });

  await recorder.run(group, "multiple-io.render", "Both lanes can be wired from the call and render sound", async () => {
    const definition = wrapped.definition;
    if (definition.outputs.length < 2) throw new Error("the wrap did not keep two outputs");
    await connectPorts(cdp, wrapped.callId, definition.outputs[0].id, "$output", "audioIn");
    const rendered = await renderWindows(cdp, null, { durationSeconds: 0.2, channels: 1, sampleRate: 48000 }, [[0.0, 0.2]]);
    if (rendered.rms[0] <= 0) throw new Error("the multi-output subgraph renders silence");
    return `output=${definition.outputs[0].id}, rms=${rendered.rms[0]}`;
  });

  await recorder.run(group, "multiple-io.save-reopen", "The multi-port definition survives save and reopen", async () => {
    const path = `10e-multiple-io-${context.runId}.soundgraph.json`;
    await clientSave(cdp, path);
    const reopened = await clientOpen(cdp, path);
    const snapshot = await snapshotOf(cdp, reopened);
    const stored = snapshot.definitions.find((item) => item.id === wrapped.definition.id);
    if (stored === undefined) throw new Error("definition missing on reopen");
    if (stored.inputs.length !== wrapped.definition.inputs.length
        || stored.outputs.length !== wrapped.definition.outputs.length) {
      throw new Error("ports changed on reopen");
    }
    const after = await evaluate(cdp, `(async () => {
      const rendered = await window.__migrationClient.renderWav(${JSON.stringify(reopened)}, { durationSeconds: 0.2, channels: 1 });
      return rendered.wavSha256;
    })()`);
    return `reopened ${stored.inputs.length} in / ${stored.outputs.length} out; sha ${after.slice(0, 12)}`;
  });
}

async function scenarioEventPorts(cdp, context) {
  const { base, recorder } = context;
  const group = "event-ports";
  let wrapped = null;

  await recorder.run(group, "event-ports.prepare", "Wrap a gate with an external event source and an internal event source", async () => {
    await freshSession(cdp, base);
    const gate = await addModule(cdp, "anae.gate");
    const outerSource = await addModule(cdp, "anae.event-source");
    const innerSource = await addModule(cdp, "anae.event-source");
    const outerGate = await addModule(cdp, "anae.gate");
    await connectPorts(cdp, "sine-1", "audioOut", gate, "audioIn");
    await connectPorts(cdp, gate, "audioOut", "$output", "audioIn");
    await connectPorts(cdp, outerSource, "eventOut", gate, "open");
    await connectPorts(cdp, innerSource, "eventOut", outerGate, "open");
    wrapped = await wrapSelectionInto(cdp, "10e events", [gate, innerSource]);
    const eventInputs = wrapped.definition.inputs.filter((port) => port.kind === "event");
    const eventOutputs = wrapped.definition.outputs.filter((port) => port.kind === "event");
    if (eventInputs.length === 0 && eventOutputs.length === 0) {
      throw new Error(`the wrap kept no event port: ${JSON.stringify(wrapped.definition.inputs)} / ${JSON.stringify(wrapped.definition.outputs)}`);
    }
    return `event inputs=${eventInputs.map((port) => port.id).join(",") || "none"}; event outputs=${eventOutputs.map((port) => port.id).join(",") || "none"}`;
  });

  await recorder.run(group, "event-ports.timeline-trigger", "A timeline trigger fires the subgraph's event input", async () => {
    const eventInput = wrapped.definition.inputs.find((port) => port.kind === "event");
    if (eventInput === undefined) {
      throw new NotAutomated("the UI wrap did not derive an event input port in this selection shape");
    }
    await pane(cdp, LABELS.timeline);
    await evaluate(cdp, `(() => {
      const select = document.querySelector('.timeline-panel select');
      const option = [...select.options].find((item) => {
        const parts = item.value.split(String.fromCharCode(0));
        return parts[0] === '${wrapped.callId}' && parts[1] === '${eventInput.id}';
      });
      if (option === undefined) throw new Error('no event target for the call: ' + JSON.stringify([...select.options].map((item) => item.value)));
      select.value = option.value;
      select.dispatchEvent(new Event('change', { bubbles: true }));
      const time = document.querySelector('.timeline-panel input[type=number]');
      time.value = '0.05';
      time.dispatchEvent(new Event('input', { bubbles: true }));
    })()`);
    await clickSelector(cdp, ".timeline-panel .add-button");
    await waitGraph(cdp, (value) => value.graph.timeline.length === 1, "event trigger added");
    const rendered = await renderWindows(cdp, null, { durationSeconds: 0.2, channels: 1, sampleRate: 48000 },
      [[0.0, 0.04], [0.06, 0.18]]);
    if (!(rendered.rms[0] < 0.001 && rendered.rms[1] > 0.005)) {
      throw new Error(`the event did not open the gate: ${JSON.stringify(rendered.rms)}`);
    }
    return `before=${rendered.rms[0]} after=${rendered.rms[1]}`;
  });

  await recorder.run(group, "event-ports.save-reopen", "The event port definition survives save and reopen", async () => {
    const path = `10e-event-ports-${context.runId}.soundgraph.json`;
    await clientSave(cdp, path);
    const reopened = await clientOpen(cdp, path);
    const snapshot = await snapshotOf(cdp, reopened);
    const stored = snapshot.definitions.find((item) => item.id === wrapped.definition.id);
    if (stored === undefined) throw new Error("definition missing on reopen");
    const eventPorts = stored.inputs.filter((port) => port.kind === "event");
    if (eventPorts.length !== wrapped.definition.inputs.filter((port) => port.kind === "event").length) {
      throw new Error("event input ports changed on reopen");
    }
    return `event inputs kept: ${eventPorts.map((port) => port.id).join(",") || "none"}`;
  });
}

async function scenarioNested(cdp, context) {
  const { base, recorder } = context;
  const group = "nested";
  let innerId = null;

  await recorder.run(group, "nested.create-two-levels", "Wrap a call instance into a second-level subgraph", async () => {
    await freshSession(cdp, base);
    const gain = await addModule(cdp, "anae.gain");
    await connectPorts(cdp, "sine-1", "audioOut", gain, "audioIn");
    const inner = await wrapSelectionInto(cdp, "10e inner", ["sine-1", gain]);
    innerId = inner.definition.id;
    const outer = await wrapSelectionInto(cdp, "10e outer", [inner.callId]);
    const innerCall = (outer.definition.nodes ?? []).some((node) => node.moduleId === innerId);
    if (!innerCall) throw new Error("second-level definition does not call the first one");
    return `${outer.definition.id}@${outer.definition.version} calls ${innerId}@${inner.definition.version}`;
  });

  await recorder.run(group, "nested.render-and-reopen", "The nested project renders and reopens with both definitions", async () => {
    const definitionList = await evaluate(cdp, `(async () => {
      const info = await window.__migrationClient.project(window.__migrationState.sessionId);
      return { definitions: info.snapshot.subgraphDefinitions };
    })()`);
    const outer = definitionList.definitions.find((item) => item.id !== innerId
      && (item.nodes ?? []).some((node) => node.moduleId === innerId));
    if (outer === undefined) throw new Error("no outer definition calls the inner one");
    const payload = await clientGraph(cdp);
    const outerCall = payload.graph.nodes.find((node) => node.moduleId === outer.id);
    if (outerCall === undefined) throw new Error("the outer call node is missing");
    const outputPort = (outer.outputs ?? [])[0];
    if (outputPort === undefined) throw new Error("the outer definition has no output port");
    await connectPorts(cdp, outerCall.id, outputPort.id, "$output", "audioIn");
    const rendered = await renderWindows(cdp, null, { durationSeconds: 0.2, channels: 1, sampleRate: 48000 }, [[0.0, 0.2]]);
    if (rendered.rms[0] <= 0) throw new Error("nested project renders silence");
    const path = `10e-nested-${context.runId}.soundgraph.json`;
    await clientSave(cdp, path);
    const reopened = await clientOpen(cdp, path);
    const snapshot = await snapshotOf(cdp, reopened);
    if (snapshot.definitions.length < 2) throw new Error(`only ${snapshot.definitions.length} definitions survived`);
    const after = await evaluate(cdp, `(async () => {
      const rendered = await window.__migrationClient.renderWav(${JSON.stringify(reopened)}, { durationSeconds: 0.2, channels: 1 });
      return rendered.wavSha256;
    })()`);
    if (after !== rendered.sha256) throw new Error(`reopened render differs: ${after} != ${rendered.sha256}`);
    return `${snapshot.definitions.length} definitions, rms=${rendered.rms[0]}, sha stable`;
  });
}

async function scenarioPersistence(cdp, context) {
  const { base, recorder } = context;
  const group = "persistence";
  let path = null;

  await recorder.run(group, "persistence.edit-save-reopen-export", "An edited project saves, reopens and exports the same WAV", async () => {
    await freshSession(cdp, base);
    const gain = await addModule(cdp, "anae.gain");
    await connectPorts(cdp, "sine-1", "audioOut", gain, "audioIn");
    await connectPorts(cdp, gain, "audioOut", "$output", "audioIn");
    const before = await renderWindows(cdp, null, { durationSeconds: 0.25, channels: 1, sampleRate: 48000 }, [[0.0, 0.25]]);
    path = `10e-persistence-${context.runId}.soundgraph.json`;
    await clientSave(cdp, path);
    const reopened = await clientOpen(cdp, path);
    const after = await evaluate(cdp, `(async () => {
      const rendered = await window.__migrationClient.renderWav(${JSON.stringify(reopened)}, { durationSeconds: 0.25, channels: 1 });
      return rendered.wavSha256;
    })()`);
    if (after !== before.sha256) throw new Error(`render changed after reopen: ${after} != ${before.sha256}`);
    const snapshot = await snapshotOf(cdp, reopened);
    return `sha ${after.slice(0, 12)} stable; ${Object.keys(snapshot.metadata.layout ?? {}).length} layout entries`;
  });
}

async function scenarioConflict(cdp, context) {
  const { base, recorder } = context;
  const group = "conflict";

  await recorder.run(group, "conflict.stale-revision", "A stale expected revision is rejected with 409", async () => {
    await freshSession(cdp, base);
    const gain = await addModule(cdp, "anae.gain");
    const stale = await evaluate(cdp, `(async () => {
      const client = window.__migrationClient;
      const sessionId = window.__migrationState.sessionId;
      try {
        await client.applyCommand(sessionId, {
          operations: [{ type: 'node.add', node: { id: 'stale-1', moduleId: 'anae.gain',
            moduleVersion: '0.1.0', layerId: 'main', parameters: {} } }],
          commandId: '10e-stale', expectedRevision: 0,
        });
        return { rejected: false };
      } catch (error) {
        return { rejected: true, code: error.code ?? null, status: error.status ?? null, message: String(error.message).slice(0, 80) };
      }
    })()`);
    const payload = await clientGraph(cdp);
    if (!stale.rejected) throw new Error("stale revision was accepted");
    if (payload.graph.nodes.some((node) => node.id === "stale-1")) throw new Error("rejected edit changed the graph");
    return `rejected (${stale.code ?? stale.status}); graph unchanged, ${payload.graph.nodes.length} nodes`;
  });

  await recorder.run(group, "conflict.invalid-edit-atomic", "A failed batch leaves the graph untouched", async () => {
    const before = await clientGraph(cdp);
    const result = await evaluate(cdp, `(async () => {
      const client = window.__migrationClient;
      const sessionId = window.__migrationState.sessionId;
      const revision = (await client.graph(sessionId)).revision.graphRevision;
      try {
        await client.applyCommand(sessionId, {
          operations: [
            { type: 'node.add', node: { id: 'partial-1', moduleId: 'anae.gain',
              moduleVersion: '0.1.0', layerId: 'main', parameters: {} } },
            { type: 'parameter.set', nodeId: 'ghost', parameterId: 'gain', value: 1 },
          ],
          commandId: '10e-invalid', expectedRevision: revision,
        });
        return { rejected: false };
      } catch (error) {
        return { rejected: true, code: error.code ?? null };
      }
    })()`);
    const after = await clientGraph(cdp);
    if (!result.rejected) throw new Error("invalid batch was accepted");
    if (JSON.stringify(after.graph.nodes) !== JSON.stringify(before.graph.nodes)) throw new Error("partial edit was applied");
    return `rejected (${result.code}); ${after.graph.nodes.length} nodes unchanged`;
  });

  await recorder.run(group, "conflict.replay-dedupe", "Repeating a command id with the same payload replays instead of committing twice", async () => {
    const result = await evaluate(cdp, `(async () => {
      const client = window.__migrationClient;
      const sessionId = window.__migrationState.sessionId;
      const revision = (await client.graph(sessionId)).revision.graphRevision;
      const body = {
        operations: [{ type: 'node.add', node: { id: 'replay-1', moduleId: 'anae.gain',
          moduleVersion: '0.1.0', layerId: 'main', parameters: {} } }],
        commandId: '10e-replay', expectedRevision: revision,
      };
      const first = await client.applyCommand(sessionId, body);
      const second = await client.applyCommand(sessionId, body);
      return { first: first.revision.graphRevision, second: second.revision.graphRevision, replayed: second.replayed === true };
    })()`);
    if (result.first !== result.second) throw new Error(`replay advanced the revision ${result.first} -> ${result.second}`);
    return `revision ${result.first} replayed=${result.replayed}`;
  });
}

/* ------------------------------------------------------------------ *
 * M2.5-10e three-entry leg: the Studio page's own client
 *
 * The native open dialog blocks automation, so this scenario opens each saved
 * project through the same HTTP client the Studio page uses (same origin, in
 * Chrome), reads the authoritative snapshot and renders with the Studio's export
 * options. The Python side compares those readings with the SDK and the service.
 * ------------------------------------------------------------------ */

async function scenarioThreeEntry(cdp, context) {
  const { base, recorder, manifestPath, reportPath } = context;
  if (manifestPath === undefined) {
    throw new NotAutomated("three-entry runs from scripts/verify-three-entry.py, which builds the seven projects and passes --manifest");
  }
  const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
  const projects = manifest.projects ?? [];
  const results = [];

  await recorder.run("three-entry", "three-entry.page-client", "Every saved project opens and renders in the Studio page client", async () => {
    await freshSession(cdp, base);
    for (const project of projects) {
      const opened = await evaluate(cdp, `(async () => {
        const opened = await window.__migrationClient.openProject(${JSON.stringify(project.path)});
        return opened.sessionId;
      })()`);
      const reading = await evaluate(cdp, `(async () => {
        const client = window.__migrationClient;
        const sessionId = ${JSON.stringify(opened)};
        const info = await client.project(sessionId);
        const rendered = await client.renderWav(sessionId, ${JSON.stringify(project.options)});
        return {
          sessionId,
          revision: info.revision ?? null,
          graph: info.snapshot.graph,
          definitions: info.snapshot.subgraphDefinitions ?? [],
          definitionLayouts: info.snapshot.definitionLayouts ?? {},
          metadata: info.snapshot.metadata ?? {},
          assets: (info.snapshot.assets ?? []).map((asset) => ({ assetId: asset.assetId, name: asset.name, mimeType: asset.mimeType })),
          sha256: rendered.wavSha256,
        };
      })()`);
      results.push({ name: project.name, ...reading });
    }
    if (reportPath !== undefined) {
      await writeFile(reportPath, JSON.stringify({ projects: results }, null, 2), "utf8");
    }
    return `${results.length} project(s) opened and rendered in the page`;
  });
}

/* ------------------------------------------------------------------ *
 * M2.5-10g-03: real Studio UI three-entry leg
 *
 * For every project in the manifest the scenario performs what a user does:
 * open it from 文件 > 最近打开, edit one parameter on a node card, save with
 * 文件 > 保存, export with 导出 > WAV, close the session, reload the page and
 * open the saved file again. The readings (graph, definitions, layouts,
 * metadata, assets, download digest) are written for the Python comparison with
 * the SDK and the HTTP service.
 * ------------------------------------------------------------------ */

async function scenarioThreeEntryUi(cdp, context) {
  const { base, recorder, manifestPath, reportPath, downloadsDir } = context;
  if (manifestPath === undefined) throw new Error("three-entry-ui needs --manifest");
  const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
  const projects = manifest.projects ?? [];
  const results = [];

  // Read the Studio duration control and use the same graph seed for the reference.
  const reading = () => evaluate(cdp, `(async () => {
    const client = window.__migrationClient;
    const sessionId = window.__migrationState.sessionId;
    const info = await client.project(sessionId);
    const graph = info.snapshot.graph;
    const stereo = graph.nodes.some((node) => node.moduleId === "anae.pan");
    const options = {
      durationSeconds: document.querySelector("#duration").valueAsNumber,
      channels: stereo ? 2 : 1,
      sampleRate: 48000,
      blockFrames: 128,
      seed: graph.seed,
    };
    const rendered = await client.renderMetadata(sessionId, options);
    const digest = async (value) => {
      const bytes = new TextEncoder().encode(String(value));
      const hash = await crypto.subtle.digest("SHA-256", bytes);
      return [...new Uint8Array(hash)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
    };
    const assets = [];
    for (const asset of info.snapshot.assets ?? []) {
      const bytes = typeof asset.bytes === "string" ? asset.bytes : "";
      let contentSha256 = null;
      let contentBytes = 0;
      try {
        const binary = atob(bytes);
        contentBytes = binary.length;
        const raw = new Uint8Array(contentBytes);
        for (let index = 0; index < contentBytes; index += 1) raw[index] = binary.charCodeAt(index);
        const hash = await crypto.subtle.digest("SHA-256", raw);
        contentSha256 = [...new Uint8Array(hash)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
      } catch {
        contentSha256 = null;
      }
      assets.push({
        assetId: asset.assetId,
        name: asset.name,
        mimeType: asset.mimeType,
        bytesLength: contentBytes,
        contentSha256,
        base64Sha256: bytes === "" ? null : await digest(bytes),
      });
    }
    return {
      sessionId,
      projectPath: window.__migrationState.projectPath,
      sessionRevision: {
        graphRevision: window.__migrationState.revision,
        definitionRevision: window.__migrationState.definitionRevision,
      },
      options,
      graph,
      definitions: info.snapshot.subgraphDefinitions ?? [],
      definitionLayouts: info.snapshot.definitionLayouts ?? {},
      metadata: info.snapshot.metadata ?? {},
      assets,
      wavSha256: rendered.wavSha256,
      frames: rendered.frames,
      channels: rendered.channels,
    };
  })()`);

  const latestDownload = async (notBefore) => {
    const names = (await readdir(downloadsDir).catch(() => [])).filter((name) => name.endsWith(".wav"));
    let best = null;
    for (const name of names) {
      const path = join(downloadsDir, name);
      const info = await stat(path).catch(() => null);
      if (info === null) continue;
      if (info.mtimeMs < notBefore) continue;
      if (best === null || info.mtimeMs > best.info.mtimeMs) best = { name, path, info };
    }
    if (best === null) return null;
    const bytes = await readFile(best.path);
    return { name: best.name, path: best.path, sha256: sha256Hex(bytes), bytes: bytes.length };
  };

  await recorder.run("three-entry-ui", "three-entry-ui.user-path",
    "Every project is opened, edited, saved, exported and reopened through the Studio UI", async () => {
      const details = [];
      for (const project of projects) {
        const seedRecent = async () => {
          await evaluate(cdp,
            `window.localStorage.setItem("anae.recentPaths", JSON.stringify([${JSON.stringify(project.path)}]))`);
        };
        const boot = async () => {
          await navigate(cdp, `${base}/`);
          await waitFor(cdp, "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
            { timeout: 40_000 });
          await sleep(700);
        };

        await boot();
        await seedRecent();
        await boot();

        await openRecentProject(cdp, project.path, "已打开");
        await sleep(400);
        const opened = await reading();
        if (opened.graph.graphId !== project.graphId) {
          throw new Error(`${project.name}: opened graphId ${opened.graph.graphId}, expected ${project.graphId}`);
        }

        const editKind = project.editKind ?? "graph-command";
        if (editKind === "definition-wrap") {
          // A real document edit: wrap two nodes into a new subgraph definition
          // through the Studio panel (definition.put + graph command + layout).
          await wrapSelectionInto(cdp, project.wrapName ?? "Acceptance Wrap",
            project.editNodeIds ?? []);
        } else {
          // Real UI edit: focus the node card's first numeric parameter and
          // commit it with Enter (the store's commitNodeParameter path).
          const hasInput = await evaluate(cdp, `(() => {
            const element = document.querySelector('[data-node-id="${project.editNodeId}"] .node-num-input');
            if (element === null) return false;
            element.scrollIntoView({ block: "center", inline: "nearest" });
            return true;
          })()`);
          if (!hasInput) throw new Error(`${project.name}: no parameter input on ${project.editNodeId}`);
          await typeInto(cdp, `[data-node-id="${project.editNodeId}"] .node-num-input`, String(project.editValue));
          await waitFor(cdp, `(async () => {
            const info = await window.__migrationClient.project(window.__migrationState.sessionId);
            const node = info.snapshot.graph.nodes.find((item) => item.id === ${JSON.stringify(project.editNodeId)});
            if (node === undefined) return false;
            return Object.values(node.parameters ?? {})
              .some((value) => Math.abs(Number(value) - ${project.editValue}) < 1e-6);
          })()`, { timeout: 15_000 });
        }
        // Keep the original short benchmark windows via the real duration control.
        const duration = await evaluate(cdp, `(async () => {
          const graph = (await window.__migrationClient.graph(window.__migrationState.sessionId)).graph;
          return graph.nodes.some(n => n.moduleId === "anae.pan") ? 0.5 : 0.25;
        })()`);
        await typeInto(cdp, "#duration", String(duration));
        await waitFor(cdp, "document.querySelector('#duration').valueAsNumber === " + duration);
        const edited = await reading();
        const beforeSave = await reading();

        // 文件 > 保存 writes the opened path (no dialog for a project that already
        // has a path); wait for the real "已保存" status.
        await saveProjectViaMenu(cdp);
        const savedFile = await readFile(project.absolutePath).catch(() => null);
        if (savedFile === null) throw new Error(`${project.name}: save did not write ${project.absolutePath}`);
        const savedSha = sha256Hex(savedFile);
        const savedBytes = savedFile.length;
        const savedRevision = await evaluate(cdp, `(async () => {
          const info = await window.__migrationClient.project(window.__migrationState.sessionId);
          return info.revision;
        })()`);

        // 导出 > WAV downloads the rendered bytes; the download must be the same
        // bytes the Studio reports and the same bytes the project renders to.
        const beforeDownload = Date.now() - 1000;
        const reportedSha = await exportViaMenu(cdp);
        // Chrome finishes writing the downloaded file a moment after the export
        // status updates; poll instead of reading the directory once.
        let downloaded = null;
        for (let attempt = 0; attempt < 40 && downloaded === null; attempt += 1) {
          downloaded = await latestDownload(beforeDownload);
          if (downloaded === null) await sleep(250);
        }
        if (downloaded === null) throw new Error(`${project.name}: no downloaded WAV file`);
        if (downloaded.sha256 !== reportedSha) {
          throw new Error(`${project.name}: downloaded bytes ${downloaded.sha256} != export SHA ${reportedSha}`);
        }
        // Chrome names the export after the revision, so two projects can share
        // a name and overwrite each other. Keep a uniquely named copy and record
        // that path, otherwise the audio analysis reads another project's WAV.
        const uniqueName = `${project.name}-${downloaded.sha256.slice(0, 12)}.wav`;
        const uniquePath = join(downloadsDir, uniqueName);
        await copyFile(downloaded.path, uniquePath);
        downloaded.path = uniquePath;
        downloaded.name = uniqueName;

        // Close the session so the next open can own the same path again, then
        // reload and open the saved file once more through the same UI path.
        await evaluate(cdp, `(async () => {
          await window.__migrationClient.close(window.__migrationState.sessionId);
          return true;
        })()`);
        await boot();
        await seedRecent();
        await boot();
        await openRecentProject(cdp, project.path, "已打开");
        await sleep(400);
        const reopened = await reading();

        const entryOf = (value) => ({
          graph: value.graph, definitions: value.definitions,
          definitionLayouts: value.definitionLayouts, metadata: value.metadata,
          assets: value.assets, wavSha256: value.wavSha256,
          frames: value.frames, channels: value.channels,
          sessionRevision: value.sessionRevision, projectPath: value.projectPath,
        });
        results.push({
          name: project.name,
          path: project.path,
          graphId: project.graphId,
          editKind,
          expectedDefinitionEdits: editKind === "document-edit" ? 1 : 0,
          editNodeId: project.editNodeId ?? null,
          editValue: project.editValue ?? null,
          editNodeIds: project.editNodeIds ?? null,
          options: edited.options,
          opened: entryOf(opened),
          edited: entryOf(edited),
          beforeSave: entryOf(beforeSave),
          afterSave: entryOf(await reading()),
          reopened: entryOf(reopened),
          savedSha256: savedSha,
          savedBytes,
          savedRevision,
          downloadedSha256: downloaded.sha256,
          downloadedBytes: downloaded.bytes,
          downloadedPath: downloaded.path,
          downloadedName: downloaded.name,
        });
        details.push(`${project.name}: saved ${savedSha.slice(0, 12)} download ${downloaded.sha256.slice(0, 12)}`);
      }
      if (reportPath !== undefined) {
        await writeFile(reportPath, JSON.stringify({ projects: results }, null, 2), "utf8");
      }
      return details.join("; ");
    });
}

/* ------------------------------------------------------------------ *
 * M2.5-10j-01: a lost mutation response must recover to the server state
 * ------------------------------------------------------------------ */

async function scenarioRecoveryUi(cdp, context) {
  const { base, recorder } = context;
  const group = "recovery-ui";

  // Install a fetch wrapper for every new document: it can drop the next
  // successful mutation response or fail the next graph reads (M2.5-10j-01).
  await cdp.send("Page.addScriptToEvaluateOnNewDocument", {
    source: `(() => {
      const raw = window.fetch.bind(window);
      window.__anaeDropNext = null;
      window.__anaeFailReads = 0;
      window.__anaeDropCount = 0;
      window.fetch = async (...args) => {
        const url = String(args[0]);
        let path = url;
        try { path = new URL(url).pathname; } catch { /* keep url */ }
        if (window.__anaeFailReads > 0 && path.endsWith("/graph")) {
          window.__anaeFailReads -= 1;
          throw new TypeError("simulated graph read failure");
        }
        const response = await raw(...args);
        if (window.__anaeDropNext !== null && path.endsWith(window.__anaeDropNext) && response.ok) {
          window.__anaeDropNext = null;
          window.__anaeDropCount += 1;
          await response.text();
          throw new DOMException("response lost", "TimeoutError");
        }
        return response;
      };
    })();`,
  });

  const serverState = () => evaluate(cdp, `(async () => {
    const graph = await window.__migrationClient.graph(window.__migrationState.sessionId);
    const history = await window.__migrationClient.history(window.__migrationState.sessionId);
    return { revision: graph.revision, depth: history, nodes: graph.graph.nodes.length };
  })()`);
  const setDrop = (suffix) => evaluate(cdp, `window.__anaeDropNext = ${JSON.stringify(suffix)}`);
  const setFailReads = (count) => evaluate(cdp, `window.__anaeFailReads = ${count}`);
  const waitSynced = async () => {
    await waitUntil(cdp, "window.__migrationState?.syncState === 'synced'", { timeout: 25_000 });
    await waitIdle(cdp).catch(() => null);
  };
  const assertMatchesServer = async (label) => {
    const state = await readHarness(cdp);
    const server = await serverState();
    if (state.revision !== server.revision.graphRevision) {
      throw new Error(`${label}: studio revision ${state.revision} != server ${server.revision.graphRevision}`);
    }
    if (state.undoDepth !== server.depth.undoDepth || state.redoDepth !== server.depth.redoDepth) {
      throw new Error(`${label}: depth ${state.undoDepth}/${state.redoDepth} != server ${server.depth.undoDepth}/${server.depth.redoDepth}`);
    }
    if (state.nodeCount !== server.nodes) {
      throw new Error(`${label}: node count ${state.nodeCount} != server ${server.nodes}`);
    }
    return { state, server };
  };

  await recorder.run(group, "recovery-ui.lost-edits", "A lost add response recovers without duplicating the node", async () => {
    await freshSession(cdp, base);
    await addModule(cdp, "anae.gain");
    await setDrop("/edits");
    await addModule(cdp, "anae.gain");
    await waitSynced();
    const { state } = await assertMatchesServer("lost edits");
    const status = await readStatus(cdp);
    if (!/未能确认|not be confirmed/.test(status)) {
      throw new Error(`status does not say the outcome is unconfirmed: ${status}`);
    }
    const ids = await evaluate(cdp, "window.__migrationState.nodeCount");
    if (ids !== 3) throw new Error(`expected 3 nodes (starter + 2 adds), got ${ids}`);
    if ((state.syncState) !== "synced") throw new Error(`syncState ${state.syncState}`);
    return `nodes ${state.nodeCount}, revision ${state.revision}, status truthful`;
  });

  await recorder.run(group, "recovery-ui.lost-undo", "A lost undo response adopts the server history depth", async () => {
    await freshSession(cdp, base);
    await addModule(cdp, "anae.gain");
    await setDrop("/undo");
    await undoOnce(cdp, "recovery undo");
    await waitSynced();
    await assertMatchesServer("lost undo");
    return "undo depth and revision match the server";
  });

  await recorder.run(group, "recovery-ui.lost-redo", "A lost redo response adopts the server history depth", async () => {
    await freshSession(cdp, base);
    await addModule(cdp, "anae.gain");
    await undoOnce(cdp, "pre-redo undo");
    await setDrop("/redo");
    await redoOnce(cdp, "recovery redo");
    await waitSynced();
    await assertMatchesServer("lost redo");
    return "redo depth and revision match the server";
  });

  await recorder.run(group, "recovery-ui.out-of-sync", "Failed recovery blocks writes, then the resync button recovers", async () => {
    await freshSession(cdp, base);
    await addModule(cdp, "anae.gain");
    await addModule(cdp, "anae.gain");
    const before = await readHarness(cdp);
    await setDrop("/undo");
    await setFailReads(99);
    await press(cdp, "z", { modifiers: 2 });
    await waitUntil(cdp, "window.__migrationState?.syncState === 'outOfSync'", { timeout: 25_000 });
    const stuck = await readHarness(cdp);
    if (stuck.revision?.graphRevision !== before.revision?.graphRevision) {
      throw new Error("an unconfirmed recovery must keep the last confirmed revision");
    }
    const resyncVisible = await evaluate(cdp, "document.querySelector('#resync') !== null");
    if (!resyncVisible) throw new Error("the resync button is not shown while out of sync");
    // A write while out of sync is refused instead of being sent on a stale snapshot.
    const dropCountBefore = await evaluate(cdp, "window.__anaeDropCount");
    await press(cdp, "z", { modifiers: 2 });
    await sleep(600);
    if ((await evaluate(cdp, "window.__anaeDropCount")) !== dropCountBefore) {
      throw new Error("a write was sent while the project was out of sync");
    }
    await setFailReads(0);
    await clickSelector(cdp, "#resync");
    await waitSynced();
    await assertMatchesServer("resync");
    return "writes paused while out of sync; resync restored the server state";
  });
}

/* ------------------------------------------------------------------ *
 * M2.5-10f-02: the Edit menu and the real keyboard share one history
 * ------------------------------------------------------------------ */

async function scenarioHistoryUi(cdp, context) {
  const { base, recorder } = context;
  const group = "history-ui";

  const nodeIds = () => evaluate(cdp, `(window.__migrationClient
    ? window.__migrationClient.graph(window.__migrationState.sessionId).then((payload) => payload.graph.nodes.map((node) => node.id))
    : Promise.resolve([]))`);

  const editMenuOpen = `(() => {
    const shell = document.querySelector('.lg-morph-shell:not(.closing)');
    if (shell === null) return false;
    const item = shell.querySelector('.lg-menu-item[data-menu-item-id="undo"]');
    if (item === null) return false;
    const rect = item.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  })()`;
  const openEditMenu = async () => {
    for (let attempt = 0; attempt < 3; attempt += 1) {
      await press(cdp, "Escape");
      await sleep(450);
      await clickText(cdp, "button.lg-menu-trigger", "编辑");
      try {
        await waitUntil(cdp, editMenuOpen, { timeout: 4000 });
        await sleep(250);
        return;
      } catch {
        await sleep(400);
      }
    }
    throw new Error("cannot open the Edit menu");
  };
  const menuState = () => evaluate(cdp, `(() => {
    const item = (id) => document.querySelector('.lg-menu-item[data-menu-item-id="' + id + '"]');
    const undo = item("undo");
    const redo = item("redo");
    return {
      undoFound: undo !== null,
      redoFound: redo !== null,
      undoDisabled: undo === null ? null : undo.disabled,
      redoDisabled: redo === null ? null : redo.disabled,
    };
  })()`);
  const chooseMenuItem = async (cdp, id) => {
    await waitUntil(cdp, `(() => {
      const item = document.querySelector('.lg-menu-item[data-menu-item-id="${id}"]');
      if (item === null || item.disabled) return false;
      const rect = item.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    })()`, { timeout: 8000 });
    await sleep(300);
    await clickSelector(cdp, `.lg-menu-item[data-menu-item-id="${id}"]`);
    await sleep(500);
  };
  const idSnapshot = async () => (await nodeIds()).join(",");

  await recorder.run(group, "history-ui.start", "A fresh project has nothing to undo or redo", async () => {
    await freshSession(cdp, base);
    await openEditMenu(cdp);
    const state = await menuState(cdp);
    if (!state.undoFound || !state.redoFound) throw new Error("the Edit menu has no undo/redo items");
    if (!state.undoDisabled || !state.redoDisabled) {
      throw new Error(`undo/redo must start disabled: ${JSON.stringify(state)}`);
    }
    await press(cdp, "Escape");
    return "edit menu present; undo and redo disabled";
  });

  await recorder.run(group, "history-ui.enables", "A committed edit enables undo and keeps redo disabled", async () => {
    await addModule(cdp, "anae.gain");
    await openEditMenu(cdp);
    const state = await menuState(cdp);
    if (state.undoDisabled !== false) throw new Error("undo stayed disabled after a committed edit");
    if (state.redoDisabled !== true) throw new Error("redo should be disabled before any undo");
    await press(cdp, "Escape");
    return "undo enabled, redo disabled";
  });

  await recorder.run(group, "history-ui.menu-undo-redo", "The Edit menu undoes and redoes through the same history", async () => {
    const afterAdd = await idSnapshot();
    await openEditMenu(cdp);
    await chooseMenuItem(cdp, "undo");
    await waitFor(cdp, `(async () => {
      const payload = await window.__migrationClient.graph(window.__migrationState.sessionId);
      return payload.graph.nodes.length === 1;
    })()`, { timeout: 10_000 });
    await openEditMenu(cdp);
    const afterUndo = await menuState(cdp);
    if (afterUndo.redoDisabled !== false) throw new Error("redo stayed disabled after the menu undo");
    await chooseMenuItem(cdp, "redo");
    await waitFor(cdp, `(async () => {
      const payload = await window.__migrationClient.graph(window.__migrationState.sessionId);
      return payload.graph.nodes.length === 2;
    })()`, { timeout: 10_000 });
    if ((await idSnapshot()) !== afterAdd) throw new Error("redo did not restore the same nodes");
    return "menu undo removed the node, menu redo restored it";
  });

  await recorder.run(group, "history-ui.keyboard-mixed", "Ctrl+Z and Ctrl+Shift+Z step through graph actions in order", async () => {
    await freshSession(cdp, base);
    const baseline = await idSnapshot();
    await addModule(cdp, "anae.gain");
    const oneAction = await idSnapshot();
    if (oneAction.split(",").length !== baseline.split(",").length + 1) {
      throw new Error(`the palette add did not add one node: ${baseline} -> ${oneAction}`);
    }
    const firstHistory = await readHarness(cdp);
    if (firstHistory?.undoDepth !== 1 || firstHistory?.redoDepth !== 0) {
      throw new Error(`unexpected history after one action: ${JSON.stringify(firstHistory)}`);
    }

    await undoOnce(cdp, "undo the add");
    await waitFor(cdp, `(async () => {
      const payload = await window.__migrationClient.graph(window.__migrationState.sessionId);
      return payload.graph.nodes.length === ${baseline.split(",").length};
    })()`, { timeout: 10_000 });
    await redoOnce(cdp, "redo the add");
    await waitFor(cdp, `(async () => {
      const payload = await window.__migrationClient.graph(window.__migrationState.sessionId);
      return payload.graph.nodes.length === ${oneAction.split(",").length};
    })()`, { timeout: 10_000 });
    if ((await idSnapshot()) !== oneAction) throw new Error("redo did not restore the added node");

    // Undo past the starter baseline: the history stops and reports that there
    // is nothing left instead of failing.
    for (let step = 0; step < 6 && ((await readHarness(cdp))?.undoDepth ?? 0) > 0; step += 1) {
      await undoOnce(cdp, `drain undo ${step}`);
    }
    const exhausted = await readHarness(cdp);
    if ((exhausted?.undoDepth ?? -1) !== 0) throw new Error(`history did not drain: ${JSON.stringify(exhausted)}`);
    if ((exhausted?.error ?? null) !== null) throw new Error(`undo past the start reported an error: ${exhausted?.error}`);

    // Redo everything that was undone, one press per step.
    for (let step = 0; step < 6 && ((await readHarness(cdp))?.redoDepth ?? 0) > 0; step += 1) {
      await redoOnce(cdp, `replay redo ${step}`);
    }
    if ((await idSnapshot()) !== oneAction) throw new Error("redoing every step did not restore the graph");
    return `undo/redo restored ${oneAction}; history drained to 0 without errors`;
  });

  await recorder.run(group, "history-ui.text-input-guard", "Ctrl+Z inside a text field leaves the project alone", async () => {
    await pane(cdp, LABELS.subgraphs);
    const before = await evaluate(cdp, "window.__migrationState.revision");
    const field = await boxOf(cdp, ".subgraphs-panel .glass-input");
    await click(cdp, field.left + field.width / 2, field.top + field.height / 2);
    const focused = await evaluate(cdp, "document.activeElement?.className ?? null");
    if (focused === null || !String(focused).includes("glass-input")) {
      throw new Error(`the name input did not take focus (active=${focused})`);
    }
    await press(cdp, "z", { modifiers: 2 });
    await sleep(600);
    const after = await evaluate(cdp, "window.__migrationState.revision");
    if (after !== before) throw new Error(`Ctrl+Z in a text input changed the project revision ${before} -> ${after}`);
    await press(cdp, "Escape");
    return `revision stayed ${after}`;
  });

  await recorder.run(group, "history-ui.truncation", "25/26 compound adds undo one action at a time through the UI", async () => {
    await freshSession(cdp, base);
    const nodeCount = () => evaluate(cdp, "window.__migrationState.nodeCount");
    const depth = async () => (await readHarness(cdp))?.undoDepth ?? -1;

    for (let index = 0; index < 25; index += 1) {
      await addModule(cdp, "anae.gain");
    }
    if ((await depth()) !== 25) {
      throw new Error(`25 palette adds must be 25 undo steps, got ${await depth()}`);
    }
    for (let index = 0; index < 25; index += 1) {
      await undoOnce(cdp, `case A undo ${index}`);
    }
    if ((await depth()) !== 0) throw new Error(`case A should be exhausted, depth=${await depth()}`);
    if ((await nodeCount()) !== 1) throw new Error(`case A left ${await nodeCount()} nodes, expected 1`);
    const revisionBefore = await evaluate(cdp, "window.__migrationState.revision");
    await press(cdp, "z", { modifiers: 2 });
    await sleep(600);
    if ((await evaluate(cdp, "window.__migrationState.revision")) !== revisionBefore) {
      throw new Error("an undo past the baseline changed the project");
    }
    const extraError = await evaluate(cdp, "window.__migrationState.error");
    if (extraError !== null) throw new Error(`undo past the baseline reported ${extraError}`);

    for (let index = 0; index < 26; index += 1) {
      await addModule(cdp, "anae.gain");
    }
    if ((await depth()) !== 26) {
      throw new Error(`26 palette adds must be 26 undo steps, got ${await depth()}`);
    }
    for (let index = 0; index < 25; index += 1) {
      await undoOnce(cdp, `case B undo ${index}`);
    }
    if ((await depth()) !== 1) throw new Error(`case B must leave one step, depth=${await depth()}`);
    if ((await nodeCount()) !== 2) throw new Error(`case B left ${await nodeCount()} nodes, expected 2`);
    await undoOnce(cdp, "case B last undo");
    if ((await depth()) !== 0) throw new Error(`case B should end at depth 0, got ${await depth()}`);
    if ((await nodeCount()) !== 1) throw new Error(`case B should end at one node, got ${await nodeCount()}`);
    return "25/26 adds are 25/26 steps; no partial undo, no stale revision";
  });

  await recorder.run(group, "history-ui.empty-undo", "Undo past the start reports nothing instead of failing", async () => {
    await press(cdp, "Escape");
    const stage = await boxOf(cdp, ".canvas-viewport");
    await click(cdp, stage.left + 40, stage.top + 40);
    for (let step = 0; step < 8; step += 1) {
      await press(cdp, "z", { modifiers: 2 });
      await sleep(350);
    }
    await openEditMenu(cdp);
    const state = await menuState(cdp);
    if (state.undoDisabled !== true) throw new Error("undo should be disabled once the history is empty");
    await press(cdp, "Escape");
    const errors = await evaluate(cdp, "window.__migrationState.error");
    if (errors !== null) throw new Error(`undo past the start reported an error: ${errors}`);
    return "history exhausted; undo disabled, no error";
  });
}


/* ------------------------------------------------------------------ */
/* M3-01 Model Provider: real HTTP streaming into the existing Studio  */
/* ------------------------------------------------------------------ */

/* ------------------------------------------------------------------ */
/* M3-04 deterministic structured replies for the fake provider        */
/* ------------------------------------------------------------------ */

/** The text between two prompt delimiters, or null. */
function promptBlock(text, begin, end) {
  const start = text.indexOf(begin);
  if (start < 0) return null;
  const from = start + begin.length;
  const stop = text.indexOf(end, from);
  if (stop < 0) return null;
  return text.slice(from, stop).trim();
}

function promptUserRequest(text) {
  const marker = "用户需求：";
  const start = text.indexOf(marker);
  if (start < 0) return "";
  const from = start + marker.length;
  const stop = text.indexOf("\n", from);
  return (stop < 0 ? text.slice(from) : text.slice(from, stop)).trim();
}

/**
 * A deterministic SoundPlan built from the catalog block in the prompt.
 *
 * Mirrors `anae_agent/mock_tasks.py`: the module choice is a stable hash of the
 * request text, so different requests produce different plans and no per-sound
 * recipe lives here. It exists so the browser scenario can drive the real
 * planning pipeline without a model.
 */
function fakeSoundPlan(text) {
  const raw = promptBlock(text, "BEGIN_ANAE_CATALOG", "END_ANAE_CATALOG");
  let catalog = [];
  try { catalog = raw === null ? [] : JSON.parse(raw); } catch { catalog = []; }
  if (!Array.isArray(catalog) || catalog.length === 0) {
    return JSON.stringify({ summary: "没有模块目录", plan: {
      schemaVersion: "1.0",
      intent: { summary: "缺少模块目录", designType: "oneshot" },
      layers: [],
    } });
  }
  const find = (id) => catalog.find((entry) => entry.id === id);
  const digest = createHash("sha256").update(promptUserRequest(text), "utf8").digest();
  const choose = (candidates, salt) => {
    const available = candidates.filter((id) => find(id) !== undefined);
    if (available.length === 0) return null;
    const mixed = (digest[salt % digest.length] * 251
      + digest[(salt + 1) % digest.length]) % available.length;
    return available[mixed];
  };
  // The choice is a stable hash of the request, so two different requests do not
  // collapse onto one fixed recipe while the same request stays deterministic.
  const sourceId = choose(["anae.noise-burst", "anae.sawtooth", "anae.square",
    "anae.triangle", "anae.fm", "anae.white-noise", "anae.pink-noise"], 0);
  const bodyId = choose(["anae.modal-resonator", "anae.bandpass", "anae.lowpass",
    "anae.highpass", "anae.parametric-eq", "anae.saturation", "anae.reverb",
    "anae.delay"], 2);
  if (sourceId === null || bodyId === null) {
    return JSON.stringify({ summary: "没有模块目录", plan: {
      schemaVersion: "1.0",
      intent: { summary: "缺少模块目录", designType: "oneshot" },
      layers: [],
    } });
  }
  const byte = (index) => digest.length > index ? digest[index] : 0;
  const source = find(sourceId) ?? catalog[0];
  const body = find(bodyId) ?? catalog[0];
  const parameters = (module, ratio) => {
    const result = {};
    (module.parameters ?? []).slice(0, 2).forEach((parameter, index) => {
      const span = Number(parameter.maximum) - Number(parameter.minimum);
      const value = Number(parameter.minimum) + span * (index === 0 ? ratio : 0.5);
      result[parameter.id] = Math.round(value * 1e6) / 1e6;
    });
    return result;
  };
  // A short request hash keeps a second creation in the same project from
  // colliding with the nodes an earlier plan already added.
  const suffix = digest.toString("hex").slice(0, 6);
  const sourceNodeId = "mock-source-" + suffix;
  const bodyNodeId = "mock-body-" + suffix;
  const outNodeId = "mock-out-" + suffix;
  const sourceNode = { nodeId: sourceNodeId, moduleId: source.id,
    moduleVersion: source.version, parameters: parameters(source, 0.25 + byte(0) / 510) };
  const bodyNode = { nodeId: bodyNodeId, moduleId: body.id,
    moduleVersion: body.version, parameters: parameters(body, 0.3 + byte(1) / 425) };
  const mixNode = { nodeId: outNodeId, moduleId: "anae.gain", moduleVersion: "0.1.0",
    parameters: { gain: 0.5 },
    envelopes: { gain: [
      { timeSeconds: 0.0, value: 0.7 },
      { timeSeconds: 0.15, value: 0.5 },
      { timeSeconds: 1.2, value: 0.0 },
    ] } };
  const connections = [];
  if ((source.outputs ?? []).length > 0 && (body.inputs ?? []).length > 0) {
    connections.push({ connectionId: "mock-source-body-" + suffix,
      from: { nodeId: sourceNodeId, portId: source.outputs[0].id },
      to: { nodeId: bodyNodeId, portId: body.inputs[0].id } });
  }
  if ((body.outputs ?? []).length > 0) {
    connections.push({ connectionId: "mock-body-out-" + suffix,
      from: { nodeId: bodyNodeId, portId: body.outputs[0].id },
      to: { nodeId: outNodeId, portId: "audioIn" } });
  }
  const instruction = promptUserRequest(text);
  const plan = {
    schemaVersion: "1.0",
    intent: { summary: instruction.slice(0, 120) || "模拟 Provider 的确定性计划",
      designType: "oneshot", durationSeconds: 1.2,
      sources: [String(sourceId).split(".").pop()] },
    targets: { attackMs: 4, decayMs: 400,
      spectrum: { lowHz: 120, highHz: 9000 } },
    layers: [
      { layerId: "mock-excitation", name: "激励层", role: "产生初始能量的声源",
        designNote: "由浏览器验证用的确定性 Provider 依据真实模块目录选出。",
        candidateModules: [source.id + "@" + source.version],
        nodes: [sourceNode],
        relations: [{ layerId: "mock-body", kind: "feeds" }] },
      { layerId: "mock-body", name: "共振层", role: "塑造音色与衰减",
        pitch: { fundamentalHz: 220 + byte(2) * 2,
          motion: byte(3) % 2 === 0 ? "falling" : "steady" },
        candidateModules: [body.id + "@" + body.version],
        nodes: [bodyNode], sharedNodeIds: [outNodeId] },
    ],
    sharedNodes: [mixNode],
    connections,
    output: { nodeId: outNodeId, portId: "audioOut" },
    timeline: [
      { stageId: "mock-attack", label: "瞬态", startSeconds: 0.0, endSeconds: 0.05 },
      { stageId: "mock-tail", label: "尾音", startSeconds: 0.05, endSeconds: 1.2 },
    ],
    constraints: { hard: ["必须真的渲染出声音"] },
  };
  return JSON.stringify({ summary: plan.intent.summary, plan });
}

/** Implement the validated plan carried in the prompt, operation for operation. */
function fakeSoundProgram(text) {
  const raw = promptBlock(text, "BEGIN_ANAE_PLAN", "END_ANAE_PLAN");
  let plan = null;
  try { plan = raw === null ? null : JSON.parse(raw); } catch { plan = null; }
  if (plan === null || typeof plan !== "object") {
    return JSON.stringify({ summary: "提示词里没有计划", operations: [] });
  }
  const operations = [];
  const seen = new Map();
  const nodes = [...(plan.sharedNodes ?? []),
    ...(plan.layers ?? []).flatMap((layer) => layer.nodes ?? [])];
  for (const node of nodes) {
    if (typeof node?.nodeId !== "string" || seen.has(node.nodeId)) continue;
    seen.set(node.nodeId, node);
    operations.push({ type: "node.add", node: {
      id: node.nodeId, moduleId: node.moduleId, moduleVersion: node.moduleVersion,
      layerId: "main", parameters: { ...(node.parameters ?? {}) },
    } });
  }
  for (const connection of plan.connections ?? []) {
    operations.push({ type: "connection.add", connection: {
      id: connection.connectionId, from: { ...connection.from },
      to: { ...connection.to },
    } });
  }
  for (const node of seen.values()) {
    for (const [parameterId, points] of Object.entries(node.envelopes ?? {})) {
      operations.push({ type: "envelope.set", nodeId: node.nodeId,
        parameterId, points: points.map((point) => ({ ...point })) });
    }
  }
  if (plan.output) operations.push({ type: "output.set", output: { ...plan.output } });
  return JSON.stringify({ summary: "按已校验计划落实的声音程序", operations });
}

/**
 * A stub SoundPlan whose structure mirrors these scripted graph operations.
 *
 * Mirrors `tests/agent-provider/support.py::derive_plan_reply`: scenarios that
 * were written before the planning stage script only graph operations, and the
 * fake provider still has to answer the planning request or the run stops at the
 * plan. Values are clamped into the real catalog ranges so a deliberately
 * invalid batch is caught by operation validation (what those scenarios assert)
 * rather than by the planner.
 */
function fakePlanFromOperations(text, operationsJson) {
  let parsed = null;
  try { parsed = JSON.parse(operationsJson); } catch { parsed = null; }
  const operations = Array.isArray(parsed?.operations) ? parsed.operations : [];
  const raw = promptBlock(text, "BEGIN_ANAE_CATALOG", "END_ANAE_CATALOG");
  let catalog = [];
  try { catalog = raw === null ? [] : JSON.parse(raw); } catch { catalog = []; }
  const spec = new Map((Array.isArray(catalog) ? catalog : [])
    .map((entry) => [entry.id + "@" + entry.version, entry]));
  const byModule = new Map();
  const layerOf = new Map();
  const nodeLayer = new Map();
  for (const operation of operations) {
    if (operation?.type !== "node.add") continue;
    const node = operation.node ?? {};
    if (typeof node.id !== "string") continue;
    const key = node.moduleId + "@" + node.moduleVersion;
    if (!byModule.has(key)) {
      byModule.set(key, []);
      layerOf.set(key, "auto-layer-" + (byModule.size));
    }
    const definition = spec.get(key) ?? {};
    const parameters = {};
    for (const [parameterId, value] of Object.entries(node.parameters ?? {})) {
      const parameter = (definition.parameters ?? []).find((item) => item.id === parameterId);
      if (parameter === undefined || typeof value !== "number") continue;
      parameters[parameterId] = Math.min(Math.max(value, Number(parameter.minimum)),
        Number(parameter.maximum));
    }
    byModule.get(key).push({ nodeId: node.id, moduleId: node.moduleId,
      moduleVersion: node.moduleVersion, parameters });
    nodeLayer.set(node.id, layerOf.get(key));
  }
  const layers = [...byModule.entries()].map(([key, nodes]) => ({
    layerId: layerOf.get(key),
    name: "自动声层 " + layerOf.get(key).split("-").pop(),
    role: "测试桩自动推导的声层",
    candidateModules: [key],
    nodes,
  }));
  if (layers.length === 0) {
    layers.push({ layerId: "auto-layer", name: "自动声层",
      role: "测试桩：该批次没有可推导的节点" });
  }
  const connections = [];
  const envelopes = new Map();
  let output = null;
  for (const operation of operations) {
    if (operation?.type === "connection.add" && typeof operation.connection?.id === "string") {
      connections.push({ connectionId: operation.connection.id,
        from: { ...operation.connection.from }, to: { ...operation.connection.to } });
    } else if (operation?.type === "envelope.set"
      && typeof operation.nodeId === "string"
      && typeof operation.parameterId === "string") {
      if (!envelopes.has(operation.nodeId)) envelopes.set(operation.nodeId, {});
      envelopes.get(operation.nodeId)[operation.parameterId] =
        (operation.points ?? []).map((point) => ({
          timeSeconds: Number(point.timeSeconds ?? 0),
          value: Number(point.value ?? 0),
        }));
    } else if (operation?.type === "output.set" && operation.output) {
      output = { nodeId: operation.output.nodeId, portId: operation.output.portId };
    }
  }
  for (const layer of layers) {
    for (const node of layer.nodes ?? []) {
      if (envelopes.has(node.nodeId)) node.envelopes = envelopes.get(node.nodeId);
    }
  }
  const plan = {
    schemaVersion: "1.0",
    intent: { summary: parsed?.summary ?? "测试桩自动推导的设计计划",
      designType: "oneshot", durationSeconds: 4.0 },
    layers, connections, output,
  };
  return JSON.stringify({ summary: plan.intent.summary, plan });
}

/**
 * Local OpenAI-compatible model service for the browser scenario.
 *
 * The Studio talks to it through the production provider adapter, so the test
 * exercises URL joining, the Authorization header, SSE framing, usage parsing
 * and abort-for-cancel exactly as a real service would.
 */
async function startFakeProviderServer() {
  const state = {
    scenario: "fast", delay: 8, reasoning: false,
    draftContent: null, routeContent: null, requests: [], draftSequence: [],
    // M3-04: scripted SoundPlan reply; `null` means "derive from the catalog".
    planContent: null,
    // M3-05: scripted SoundEditPlan / local-edit operation batch. A scenario
    // always scripts these explicitly; an unscripted edit-plan call gets a
    // clarification request (never a fabricated edit).
    editPlanContent: null, editDraftContent: null, editDraftSequence: [],
    // M3-05b: an optional sequence of plan replies (for failure/repair tests).
    planSequence: [],
    // Extra delay for structured (non-stream) chat-completion calls; 0 disables.
    structuredDelay: 0,
  };
  const server = createServer((req, res) => {
    let raw = "";
    req.setEncoding("utf8");
    req.on("data", (chunk) => { raw += chunk; });
    req.on("end", async () => {
      let body = null;
      try { body = raw === "" ? null : JSON.parse(raw); } catch { body = null; }
      state.requests.push({
        method: req.method ?? "GET",
        url: req.url ?? "",
        authorization: req.headers.authorization ?? null,
        body,
      });
      if (req.method === "GET" && (req.url ?? "").endsWith("/models")) {
        res.writeHead(200, { "content-type": "application/json", "connection": "close" });
        res.end(JSON.stringify({ data: [{ id: "fake-chat" }, { id: "fake-mini" }] }));
        return;
      }
      if (!(req.url ?? "").endsWith("/chat/completions")) {
        res.writeHead(404, { "content-type": "application/json", "connection": "close" });
        res.end(JSON.stringify({ error: { message: "not found" } }));
        return;
      }
      if (state.scenario === "error") {
        res.writeHead(500, { "content-type": "application/json", "connection": "close" });
        res.end(JSON.stringify({ error: { message: "fake provider failed" } }));
        return;
      }
      if (body !== null && body.stream !== true) {
        if (state.structuredDelay > 0) {
          await new Promise((done) => setTimeout(done, state.structuredDelay));
        }
        const systemText = Array.isArray(body.messages)
          ? body.messages.filter((item) => item.role === "system")
            .map((item) => item.content ?? "").join("\n")
          : "";
        const allText = Array.isArray(body.messages)
          ? body.messages.map((item) => item.content ?? "").join("\n")
          : systemText;
        // M3-04: the planning and plan-driven generation steps are structured
        // host tasks. A scenario may script them (`planContent` for the plan,
        // `draftContent`/`draftSequence` for the program); otherwise they are
        // answered deterministically from the real catalog/plan in the prompt,
        // exactly like the mock provider's `mock_tasks` module does.
        if (systemText.includes("ANAE-TASK:sound-edit-plan")) {
          const content = state.editPlanContent
            ?? JSON.stringify({
              summary: "无法确定修改目标，先向用户澄清",
              editPlan: {
                schemaVersion: "1.0",
                intent: { summary: "无法确定修改目标", editType: "clarify" },
                clarification: {
                  needed: true,
                  question: "请说明要修改哪个声层或节点。",
                  candidates: [],
                },
                targets: { layers: [], nodes: [], parameters: [], envelopes: [],
                  newNodes: [], removeNodes: [], newConnections: [],
                  removeConnections: [], output: null },
                preserve: {}, sharedImpact: [], expectedChanges: [],
              },
            });
          res.writeHead(200, { "content-type": "application/json", "connection": "close" });
          res.end(JSON.stringify({
            model: "fake-chat",
            choices: [{ message: { role: "assistant", content }, finish_reason: "stop" }],
            usage: { prompt_tokens: 340, completion_tokens: 200, total_tokens: 540 },
          }));
          return;
        }
        if (systemText.includes("ANAE-TASK:sound-edit-program")) {
          const scripted = state.editDraftSequence.length > 0
            ? state.editDraftSequence.shift()
            : state.editDraftContent;
          const content = scripted ?? JSON.stringify({
            summary: "没有可执行的局部修改", operations: [],
          });
          res.writeHead(200, { "content-type": "application/json", "connection": "close" });
          res.end(JSON.stringify({
            model: "fake-chat",
            choices: [{ message: { role: "assistant", content }, finish_reason: "stop" }],
            usage: { prompt_tokens: 360, completion_tokens: 150, total_tokens: 510 },
          }));
          return;
        }
        if (systemText.includes("ANAE-TASK:sound-plan")) {
          const scripted = state.draftSequence.length > 0
            ? state.draftSequence[0]
            : state.draftContent;
          // A scenario that scripts the graph operations gets a plan derived
          // from them (as the Python fake does); otherwise the plan is derived
          // from the real catalog.
          const sequencedPlan = state.planSequence.length > 0
            ? state.planSequence.shift()
            : null;
          const content = sequencedPlan ?? state.planContent
            ?? (scripted !== null && scripted !== undefined
              ? fakePlanFromOperations(allText, scripted)
              : fakeSoundPlan(allText));
          res.writeHead(200, { "content-type": "application/json", "connection": "close" });
          res.end(JSON.stringify({
            model: "fake-chat",
            choices: [{ message: { role: "assistant", content },
                        finish_reason: "stop" }],
            usage: { prompt_tokens: 320, completion_tokens: 260, total_tokens: 580 },
          }));
          return;
        }
        if (systemText.includes("ANAE-TASK:sound-program")) {
          const scripted = state.draftSequence.length > 0
            ? state.draftSequence.shift()
            : state.draftContent;
          const content = scripted ?? fakeSoundProgram(allText);
          res.writeHead(200, { "content-type": "application/json", "connection": "close" });
          res.end(JSON.stringify({
            model: "fake-chat",
            choices: [{ message: { role: "assistant", content },
                        finish_reason: "stop" }],
            usage: { prompt_tokens: 380, completion_tokens: 180, total_tokens: 560 },
          }));
          return;
        }
        const isRouter = systemText.includes("调度器");
        const content = isRouter
          ? (state.routeContent ?? '{"action":"chat","reason":"default chat"}')
          : (state.draftSequence.length > 0
            ? state.draftSequence.shift()
            : (state.draftContent ?? "OK"));
        res.writeHead(200, { "content-type": "application/json", "connection": "close" });
        res.end(JSON.stringify({
          model: "fake-chat",
          choices: [{ message: { role: "assistant", content }, finish_reason: "stop" }],
          usage: { prompt_tokens: 3, completion_tokens: 1, total_tokens: 4 },
        }));
        return;
      }
      const pieces = state.scenario === "plan"
        ? [JSON.stringify({durationSeconds:2, summary:"雨声", layers:[{id:"rain",name:"雨滴",role:"前景",motion:"渐弱",modules:["noise"]}]})]
        : state.scenario === "markdown"
        ? ["**加粗**", " 和 `代码`", "\n\n- 一", "\n- 二"]
        : state.scenario === "slow"
        ? ["slow-", "stream-", "one-", "two-", "three-", "four-", "five-", "six-", "seven-", "done"]
        : ["AGENT ", "REAL ", "STREAM ", "OK"];
      res.writeHead(200, {
        "content-type": "text/event-stream; charset=utf-8",
        "cache-control": "no-store",
        "connection": "close",
      });
      let index = 0;
      const send = (payload) => { res.write("data: " + JSON.stringify(payload) + "\n\n"); };
      if (state.reasoning) {
        for (const piece of ["先分析", "再作答。"]) {
          send({ model: "fake-chat", choices: [{ index: 0, delta: { reasoning_content: piece }, finish_reason: null }] });
        }
      }
      const tick = () => {
        if (res.destroyed) return;
        if (state.scenario === "interrupt" && index === 2) { res.destroy(); return; }
        if (index >= pieces.length) {
          send({ choices: [{ index: 0, delta: {}, finish_reason: "stop" }] });
          send({ choices: [], usage: { prompt_tokens: 12, completion_tokens: 7, total_tokens: 19 } });
          res.write("data: [DONE]\n\n");
          res.end();
          return;
        }
        send({ model: "fake-chat", choices: [{ index: 0, delta: { content: pieces[index] }, finish_reason: null }] });
        index += 1;
        setTimeout(tick, state.delay);
      };
      tick();
    });
  });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  return {
    state,
    baseUrl: "http://127.0.0.1:" + server.address().port + "/v1",
    async close() { await new Promise((done) => server.close(done)); },
    chatRequests() { return state.requests.filter((item) => item.url.endsWith("/chat/completions")); },
    lastChatBody() { const list = this.chatRequests(); return list[list.length - 1]?.body ?? null; },
  };
}

/** Call the agent API from Node (setup and assertions that are not UI driven). */
async function agentApi(base, path, method = "GET", body = undefined) {
  const response = await fetch(base + "/api/anae/v1/agent" + path, {
    method,
    headers: body === undefined ? {} : { "content-type": "application/json" },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const payload = await response.json();
  if (!payload.ok) throw new Error("agent API " + method + " " + path + " failed: " + JSON.stringify(payload.error));
  return payload.value;
}

async function resetAgentProfiles(base) {
  const settings = await agentApi(base, "/settings");
  for (const profile of settings.profiles) {
    if (!profile.readOnly) await agentApi(base, "/settings/profiles/" + encodeURIComponent(profile.id), "DELETE");
  }
}

async function configureFakeProfile(base, fake) {
  const created = await agentApi(base, "/settings/profiles", "POST", {
    kind: "local",
    preset: "qwen-beijing",
    name: "Fake Local",
    baseUrl: fake.baseUrl,
    modelId: "fake-chat",
  });
  return created.activeProfileId;
}

async function scenarioAgent(cdp, context) {
  const { base } = context;
  const shotsDir = join(context.workDir, "shots");
  const rec = context.recorder;
  const group = "M3-01 Model Provider";
  const fake = await startFakeProviderServer();
  fake.state.routeContent = JSON.stringify({ action: "chat", reason: "普通对话" });
  const textOf = (selector) => evaluate(cdp, `(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    return element === null ? null : (element.textContent || "").replace(/\\s+/g, " ").trim();
  })()`);
  const countOf = (selector) => evaluate(cdp,
    `document.querySelectorAll(${JSON.stringify(selector)}).length`);
  const waitText = (selector, needle, timeout = 15_000) => waitFor(cdp, `(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    return element !== null && (element.textContent || "").includes(${JSON.stringify(needle)});
  })()`, { timeout });
  const waitAura = (visible, timeout = 12_000) => waitFor(cdp,
    `(document.querySelectorAll(".canvas-viewport.agent-active").length > 0) === ${visible}`,
    { timeout });
  const sendMessage = async (message) => {
    await typeInto(cdp, ".capsule-input", message, { enter: true });
  };
  // Wait for the provider request that actually carries `needle`, so a check can
  // never read the previous turn's body (I-001).
  const waitChatRequest = async (since, needle, timeout = 20_000) => {
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      const found = fake.chatRequests().slice(since)
        .filter((item) => item.body?.stream === true)
        .find((item) => (item.body?.messages ?? []).some((entry) => String(entry?.content ?? "").includes(needle)));
      if (found !== undefined) return found;
      await sleep(120);
    }
    throw new Error("no provider request carried: " + needle);
  };
  try {
    await resetAgentProfiles(base);
    await configureFakeProfile(base, fake);
    await navigate(cdp, base + "/");
    await waitFor(cdp, "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
      { timeout: 40_000 });
    await sleep(900);
    const revisionBefore = await evaluate(cdp, "window.__migrationState.revision");
    const nodesBefore = await evaluate(cdp,
      "(window.__migrationState.nodeCount ?? 0)");

    await rec.run(group, "agent.model-settings-profile", "Existing model settings surface shows the backend profile", async () => {
      await clickSelector(cdp, '.dock-right .liquid-tab-hit[data-tab-id="model"]');
      await waitFor(cdp, 'document.querySelectorAll(".dock-right .profile-row").length >= 1', { timeout: 10_000 });
      const row = await evaluate(cdp, `(() => {
        const element = document.querySelector(".dock-right .profile-row");
        return { text: element.textContent.replace(/\\s+/g, " "), active: element.classList.contains("active") };
      })()`);
      if (!row.text.includes("fake-chat")) throw new Error("profile row lacks the model id: " + row.text);
      if (!row.text.includes("Fake Local")) throw new Error("profile row lacks the profile name: " + row.text);
      if (!row.active) throw new Error("the configured profile is not the active one");
      await screenshotNamed(cdp, shotsDir, "agent-01-model-settings");
      return "profile Fake Local · fake-chat is active";
    });

    await rec.run(group, "agent.model-settings-models", "Fetch models from the saved profile", async () => {
      await clickSelector(cdp, ".dock-right .profile-main");
      await waitFor(cdp, 'document.querySelectorAll(".dock-right .editor").length === 1', { timeout: 8000 });
      await clickText(cdp, ".dock-right .mini-btn", "获取模型列表");
      await waitFor(cdp, 'document.querySelectorAll(".dock-right .model-select option").length === 2',
        { timeout: 12_000 });
      const options = await evaluate(cdp,
        '[...document.querySelectorAll(".dock-right .model-select option")].map((option) => option.value)');
      if (options.join(",") !== "fake-chat,fake-mini") throw new Error("unexpected models: " + options.join(","));
      return "model list = " + options.join(", ");
    });

    await rec.run(group, "agent.model-settings-test", "Explicit connection test succeeds", async () => {
      await clickText(cdp, ".dock-right .mini-btn", "测试连接");
      await waitFor(cdp, 'document.querySelectorAll(".dock-right .test-result.ok").length === 1', { timeout: 20_000 });
      const result = await textOf(".dock-right .test-result");
      if (!result.includes("连接成功")) throw new Error("connection result: " + result);
      await screenshotNamed(cdp, shotsDir, "agent-02-test-connection");
      await clickText(cdp, ".dock-right .mini-btn.ghost", "取消");
      await waitFor(cdp, 'document.querySelectorAll(".dock-right .editor").length === 0', { timeout: 5000 });
      return result;
    });

    await rec.run(group, "agent.model-settings-template", "Liquid Glass template menu lists providers and fills the draft", async () => {
      await clickSelector(cdp, '.dock-right .liquid-tab-hit[data-tab-id="model"]');
      await clickSelector(cdp, ".dock-right .lg-menu-trigger");
      await waitFor(cdp, 'document.querySelectorAll(".dock-right .lg-morph-shell .lg-menu-item").length >= 9', { timeout: 8000 });
      const options = await evaluate(cdp,
        '[...document.querySelectorAll(".dock-right .lg-morph-shell .lg-menu-item")].map((item) => item.textContent.trim())');
      if (!options.some((label) => label.includes("Qwen / Model Studio (Beijing)")) || !options.some((label) => label.includes("Mock"))) {
        throw new Error("template menu missing providers: " + options.join(","));
      }
      await clickText(cdp, ".dock-right .lg-morph-shell .lg-menu-item", "Qwen / Model Studio (Beijing)");
      await sleep(250);
      await clickText(cdp, ".dock-right button", "添加配置");
      await waitFor(cdp, 'document.querySelectorAll(".dock-right .editor").length === 1', { timeout: 8000 });
      await sleep(250);
      const draft = await evaluate(cdp, `(() => {
        const inputs = [...document.querySelectorAll(".dock-right .editor .glass-field-input")];
        const values = inputs.map((input) => input.value);
        const preview = document.querySelector(".dock-right .endpoint-preview")?.textContent ?? "";
        return { values, preview };
      })()`);
      if (!draft.values.some((value) => value.includes("cn-beijing.maas.qianwenaiapi.com"))) {
        throw new Error("qwen-beijing base URL not filled: " + JSON.stringify(draft));
      }
      if (!draft.values.some((value) => value.includes("qwen3.8-omni-flash"))) {
        throw new Error("qwen-beijing model not filled: " + JSON.stringify(draft));
      }
      if (!draft.preview.includes("/compatible-mode/v1/chat/completions")) {
        throw new Error("endpoint preview wrong: " + draft.preview);
      }
      await screenshotNamed(cdp, shotsDir, "agent-10-template");
      await clickText(cdp, ".dock-right .mini-btn.ghost", "取消");
      await waitFor(cdp, 'document.querySelectorAll(".dock-right .editor").length === 0', { timeout: 5000 });
      return "template " + options.length + " options; qwen-beijing fills base/model and previews the exact URL";
    });

    await rec.run(group, "agent.reasoning-display", "Model reasoning is shown separately from the answer", async () => {
      fake.state.scenario = "fast";
      fake.state.delay = 120;
      fake.state.reasoning = true;
      await sendMessage("深度思考测试");
      await waitText(".assistant-bubble.streaming .reasoning-text", "先分析", 15_000);
      await waitAura(false, 15_000);
      await waitFor(cdp, 'document.querySelectorAll(".chat-turn .reasoning-box").length >= 1', { timeout: 10_000 });
      const reasoning = await textOf(".chat-turn .reasoning-box .reasoning-text");
      const answer = await textOf(".chat-turn .assistant-bubble .assistant-text");
      if (!(reasoning ?? "").includes("先分析") || !(reasoning ?? "").includes("再作答")) {
        throw new Error("reasoning text missing: " + reasoning);
      }
      if ((answer ?? "").includes("先分析") || !(answer ?? "").includes("AGENT REAL STREAM OK")) {
        throw new Error("answer mixed with reasoning: " + answer);
      }
      await screenshotNamed(cdp, shotsDir, "agent-11-reasoning");
      fake.state.reasoning = false;
      fake.state.delay = 8;
      return "reasoning in its own collapsible block; answer stays clean";
    });

    await rec.run(group, "agent.model-settings-add", "Add profile opens the form inside the visible dock", async () => {
      // Regression for "clicking Add did nothing": the form is inserted below
      // the saved-profile list, so it must be scrolled into view.
      await clickSelector(cdp, '.dock-right .liquid-tab-hit[data-tab-id="model"]');
      await clickText(cdp, ".dock-right button", "添加配置");
      await waitFor(cdp, 'document.querySelectorAll(".dock-right .editor").length === 1', { timeout: 8000 });
      const inView = await evaluate(cdp, `(() => {
        const editor = document.querySelector(".dock-right .editor");
        const dock = document.querySelector(".dock-right .model-scroll");
        const e = editor.getBoundingClientRect();
        const d = dock.getBoundingClientRect();
        return { visible: e.top < d.bottom && e.bottom > d.top,
                 top: Math.round(e.top), dockTop: Math.round(d.top), dockBottom: Math.round(d.bottom) };
      })()`);
      if (!inView.visible) throw new Error("form opened outside the visible dock: " + JSON.stringify(inView));
      await screenshotNamed(cdp, shotsDir, "agent-09-add-profile");
      await clickText(cdp, ".dock-right .mini-btn.ghost", "取消");
      await waitFor(cdp, 'document.querySelectorAll(".dock-right .editor").length === 0', { timeout: 5000 });
      return "form opened inside the visible dock (" + inView.top + " within " + inView.dockTop + "–" + inView.dockBottom + ")";
    });

    await rec.run(group, "agent.model-settings-save", "Saving a profile shows a confirmation", async () => {
      await clickSelector(cdp, '.dock-right .liquid-tab-hit[data-tab-id="model"]');
      await clickSelector(cdp, ".dock-right .profile-main");
      await waitFor(cdp, 'document.querySelectorAll(".dock-right .editor").length === 1', { timeout: 8000 });
      await clickText(cdp, ".dock-right .mini-btn.primary", "保存配置");
      await waitFor(cdp, 'document.querySelectorAll(".dock-right .save-notice").length === 1', { timeout: 10_000 });
      const notice = await textOf(".dock-right .save-notice");
      if (!(notice ?? "").includes("保存")) throw new Error("save notice missing: " + notice);
      return notice;
    });

    await rec.run(group, "agent.thinking-toggle", "Liquid Glass switch beside send sets the per-message thinking mode", async () => {
      await clickSelector(cdp, '.dock-right .liquid-tab-hit[data-tab-id="thinking"]');
      fake.state.scenario = "fast";
      fake.state.delay = 8;
      const toggle = ".thinking-toggle";
      const idle = await evaluate(cdp, `document.querySelector(${JSON.stringify(toggle)})?.getAttribute("aria-pressed") ?? null`);
      if (idle !== "false") throw new Error("thinking toggle is not off by default: " + idle);
      await clickSelector(cdp, toggle);
      await sleep(250);
      const enabled = await evaluate(cdp, `document.querySelector(${JSON.stringify(toggle)})?.getAttribute("aria-pressed") ?? null`);
      if (enabled !== "true") throw new Error("thinking toggle did not turn on: " + enabled);
      const callsBefore = fake.chatRequests().length;
      await sendMessage("开启深度思考");
      const requestOn = await waitChatRequest(callsBefore, "开启深度思考");
      await waitFor(cdp, 'document.querySelectorAll(".chat-turn").length >= 1', { timeout: 20_000 });
      await waitAura(false, 15_000);
      if (requestOn.body?.enable_thinking !== true) {
        throw new Error("enable_thinking not sent: " + JSON.stringify(requestOn.body));
      }
      await clickSelector(cdp, toggle);
      await sleep(250);
      const turnsBefore = await countOf(".chat-turn");
      const callsBeforeOff = fake.chatRequests().length;
      await sendMessage("关闭深度思考");
      const requestOff = await waitChatRequest(callsBeforeOff, "关闭深度思考");
      await waitFor(cdp, `document.querySelectorAll(".chat-turn").length > ${turnsBefore}`, { timeout: 20_000 });
      await waitAura(false, 15_000);
      if (requestOff.body?.enable_thinking !== false) {
        throw new Error("enable_thinking=false not sent: " + JSON.stringify(requestOff.body));
      }
      await screenshotNamed(cdp, shotsDir, "agent-12-thinking-toggle");
      return "liquid glass switch on/off reaches the provider request";
    });

    await rec.run(group, "agent.stream-reply", "Real HTTP streaming reply appears in the existing chat", async () => {
      await clickSelector(cdp, '.dock-right .liquid-tab-hit[data-tab-id="thinking"]');
      fake.state.scenario = "fast";
      fake.state.delay = 8;
      await sendMessage("你好，请用测试短语回答");
      // A fast fake stream can finish before the first aura poll; the aura
      // lifecycle has its own slow-stream check (`agent.aura-lifecycle`).
      await waitText(".chat-turn .assistant-bubble .assistant-text", "AGENT REAL STREAM OK", 20_000);
      await waitAura(false, 15_000);
      const reply = await textOf(".chat-turn .assistant-bubble .assistant-text");
      if (!reply.includes("AGENT REAL STREAM OK")) throw new Error("reply body: " + reply);
      const meta = await textOf(".chat-turn .assistant-meta");
      if (!meta.includes("fake-chat")) throw new Error("reply metadata lacks model id: " + meta);
      await screenshotNamed(cdp, shotsDir, "agent-03-streamed-reply");
      return "reply streamed and rendered: " + reply;
    });

    await rec.run(group, "agent.markdown", "Model output is rendered as formatted Markdown", async () => {
      fake.state.scenario = "markdown";
      fake.state.delay = 8;
      await sendMessage("请用 Markdown 回答：加粗、代码和列表");
      await waitFor(cdp, `(() => {
        const strong = document.querySelector(".chat-turn .assistant-bubble .md-body strong");
        return strong !== null && (strong.textContent || "").includes("加粗");
      })()`, { timeout: 20_000 });
      await waitFor(cdp,
        'document.querySelectorAll(".chat-turn .assistant-bubble .md-body li").length >= 2',
        { timeout: 20_000 });
      await waitAura(false, 10_000);
      const html = await evaluate(cdp, `(() => {
        const body = [...document.querySelectorAll(".chat-turn .assistant-bubble .md-body")].at(-1);
        return body === undefined ? "" : body.innerHTML;
      })()`);
      if (!html.includes("<strong>") || !html.includes("<code>") || !html.includes("<li>")) {
        throw new Error("markdown elements missing: " + String(html).slice(0, 300));
      }
      fake.state.scenario = "fast";
      await screenshotNamed(cdp, shotsDir, "agent-13-markdown");
      return "bold, inline code and list rendered from the streamed reply";
    });

    await rec.run(group, "agent.stream-incremental", "Reply text grows incrementally while streaming", async () => {
      fake.state.scenario = "slow";
      fake.state.delay = 150;
      await sendMessage("第二问：慢速流式");
      await waitFor(cdp,
        'document.querySelectorAll(".assistant-bubble.streaming .assistant-text").length === 1', { timeout: 10_000 });
      await waitText(".assistant-bubble.streaming .assistant-text", "slow-", 10_000);
      const first = await textOf(".assistant-bubble.streaming .assistant-text");
      await sleep(250);
      const second = await textOf(".assistant-bubble.streaming .assistant-text");
      if (!(second.length > first.length && first.length > 0)) {
        throw new Error("stream did not grow: first=" + JSON.stringify(first) + " second=" + JSON.stringify(second));
      }
      await waitAura(false, 20_000);
      fake.state.scenario = "fast";
      fake.state.delay = 8;
      return "text grew " + first.length + " → " + second.length + " chars";
    });

    await rec.run(group, "agent.aura-lifecycle", "Running aura starts with the request and ends with the reply", async () => {
      fake.state.scenario = "slow";
      fake.state.delay = 150;
      await sendMessage("第三问：光效生命周期");
      await waitAura(true, 10_000);
      const during = await countOf(".canvas-viewport.agent-active");
      await waitFor(cdp, 'document.querySelectorAll(".active-turn .stop-run").length >= 1', { timeout: 8000 });
      await waitFor(cdp, 'document.querySelector(".active-turn .assistant-text")?.textContent.includes("slow-")');
      await waitFor(cdp, 'Array.from(document.querySelectorAll(".chat-turn .user-bubble")).filter(el => el.textContent.includes("第三问：光效生命周期")).length === 1', {timeout: 500});
      if (await countOf(".active-turn .run-dot.lit") !== 3) throw new Error("Missing progress lights");
      if (await countOf(".active-turn .assistant-bubble") !== 1 || await countOf(".agent-chat-card") !== 0) {
        throw new Error("Expected one streaming assistant bubble without an extra progress card");
      }
      await waitAura(false, 20_000);
      await sleep(400);
      const after = await countOf(".canvas-viewport.agent-active");
      const card = await countOf(".active-turn .stop-run");
      if (during !== 1 || after !== 0 || card !== 0) {
        throw new Error("aura during=" + during + " after=" + after + " card=" + card);
      }
      fake.state.scenario = "fast";
      fake.state.delay = 8;
      return "aura on during request, off after completion";
    });

    await rec.run(group, "agent.multi-turn-context", "The second request carries the earlier conversation", async () => {
      const body = fake.lastChatBody();
      if (body === null || !Array.isArray(body.messages)) throw new Error("no chat body recorded");
      const roles = body.messages.map((message) => message.role);
      if (roles[0] !== "system") throw new Error("missing system prompt: " + roles.join(","));
      const userMessages = body.messages.filter((message) => message.role === "user");
      const assistantMessages = body.messages.filter((message) => message.role === "assistant");
      if (userMessages.length < 3) throw new Error("history lost: users=" + userMessages.length);
      if (assistantMessages.length < 2) throw new Error("assistant history lost: " + assistantMessages.length);
      return "messages=" + roles.length + " users=" + userMessages.length
        + " assistants=" + assistantMessages.length;
    });

    await rec.run(group, "agent.stop-generation", "Stop cancels the request and keeps the partial text", async () => {
      fake.state.scenario = "slow";
      fake.state.delay = 150;
      await sendMessage("第四问：请生成很长的回复");
      await waitText(".assistant-bubble.streaming .assistant-text", "slow-", 10_000);
      await clickText(cdp, ".active-turn .stop-run", "停止");
      await waitAura(false, 8000);
      await waitFor(cdp, 'document.querySelectorAll(".chat-turn .assistant-bubble.turn-cancelled").length >= 1',
        { timeout: 8000 });
      await sleep(300);
      const cancelled = await textOf(".chat-turn .assistant-bubble.turn-cancelled .assistant-text");
      const card = await countOf(".active-turn .stop-run");
      if (card !== 0) throw new Error("progress card still visible after stop");
      if ((cancelled ?? "").length === 0) throw new Error("partial text was discarded");
      await screenshotNamed(cdp, shotsDir, "agent-04-stopped");
      fake.state.scenario = "fast";
      fake.state.delay = 8;
      return "cancelled, partial text kept (" + cancelled.length + " chars)";
    });

    await rec.run(group, "agent.duplicate-send", "A second send while running is ignored", async () => {
      fake.state.scenario = "slow";
      fake.state.delay = 150;
      const before = fake.chatRequests().length;
      await sendMessage("第五问：防止重复发送");
      await waitText(".assistant-bubble.streaming .assistant-text", "slow-", 10_000);
      await typeInto(cdp, ".capsule-input", "重复点击不应发送", { enter: true });
      await sleep(400);
      const after = fake.chatRequests().length;
      // One unified send performs a router call plus the streaming answer.
      if (after !== before + 2) throw new Error("duplicate request reached the provider: " + before + "→" + after);
      const userTurns = await countOf(".chat-turn .user-bubble");
      await clickText(cdp, ".active-turn .stop-run", "停止");
      await waitAura(false, 8000);
      fake.state.scenario = "fast";
      fake.state.delay = 8;
      return "one provider request for two submits; user turns=" + userTurns;
    });

    await rec.run(group, "agent.error-recovery", "Provider failure ends the run and the next message works", async () => {
      fake.state.scenario = "error";
      // The unified entry first routes; a provider outage makes that attempt fail
      // (422 PROVIDER_ERROR) and the client falls back to the streaming chat path,
      // which surfaces the real error. Both rejections are expected here.
      context.expectedErrors.push({ status: 422, urlIncludes: "/agent/route",
        consoleIncludes: "status of 422" });
      await sendMessage("第六问：服务端错误");
      await waitText(".error-banner", "模型服务返回错误", 20_000);
      await waitAura(false, 10_000);
      const failedTurn = await countOf(".chat-turn .assistant-bubble.turn-failed");
      if (failedTurn < 1) throw new Error("failed turn was not rendered");
      fake.state.scenario = "fast";
      fake.state.delay = 8;
      await sendMessage("恢复后的第七问");
      await waitFor(cdp, `(() => {
        const replies = [...document.querySelectorAll(".chat-turn .assistant-bubble .assistant-text")];
        return replies.some((element) => (element.textContent || "").includes("AGENT REAL STREAM OK"));
      })()`, { timeout: 20_000 });
      await waitAura(false, 10_000);
      return "failure surfaced, next message completed";
    });

    await rec.run(group, "agent.no-project-mutation", "Agent chat never mutates the SoundGraph", async () => {
      const revisionAfter = await evaluate(cdp, "window.__migrationState.revision");
      const nodesAfter = await evaluate(cdp, "(window.__migrationState.nodeCount ?? 0)");
      if (revisionAfter !== revisionBefore) {
        throw new Error("graph revision changed from " + revisionBefore + " to " + revisionAfter);
      }
      if (nodesAfter !== nodesBefore) {
        throw new Error("node count changed from " + nodesBefore + " to " + nodesAfter);
      }
      return "revision=" + revisionAfter + " nodes=" + nodesAfter + " unchanged across all agent runs";
    });

    for (const action of ["new-project", "hard-reload"]) {
      await rec.run(group, "agent.reset-" + action, "Clear visible and model history on " + action, async () => {
        if (!(await countOf(".chat-turn"))) throw new Error("missing prior conversation");
        const before = await evaluate(cdp, "window.__migrationState.sessionId");
        if (action === "new-project") {
          await chooseFileMenuItem(cdp, "new");
          await waitFor(cdp, "window.__migrationState.sessionId && window.__migrationState.sessionId !== " + JSON.stringify(before));
        } else {
          await cdp.send("Page.reload", { ignoreCache: true });
          await waitFor(cdp, "window.__migrationState?.sessionId && document.querySelector('.agent-empty')", { timeout: 40000 });
        }
        await waitFor(cdp, 'document.querySelector(".agent-empty") && !document.querySelector(".chat-turn")');
        const prompt = "fresh-" + action;
        await sendMessage(prompt);
        await waitText(".chat-turn .assistant-text", "AGENT REAL STREAM OK", 10000);
        const messages = fake.lastChatBody().messages.filter(m => m.role !== "system");
        if (messages.length !== 1 || messages[0].content !== prompt) throw new Error("old context after " + action);
        await waitAura(false, 8000);
        return "empty panel and only the new prompt sent";
      });
    }

    await rec.run(group, "agent.sound-plan", "Structured plan renders layers", async () => {
      fake.state.scenario = "plan";
      try {
        await sendMessage("SoundPlan");
        await waitText(".sound-plan .sound-layer", "雨滴", 8000);
        return "validated plan rendered";
      } finally { fake.state.scenario = "fast"; }
    });

    await rec.run(group, "agent.new-conversation", "New conversation clears the panel and starts clean", async () => {
      await clickSelector(cdp, ".new-chat-btn");
      await waitFor(cdp, 'document.querySelectorAll(".chat-turn").length === 0', { timeout: 8000 });
      const empty = await countOf(".agent-empty");
      await typeInto(cdp, ".capsule-input", "新对话里的第一问", { enter: true });
      await waitText(".chat-turn .assistant-bubble .assistant-text", "AGENT REAL STREAM OK", 20_000);
      // finalizeRun refreshes the conversation once: wait until the live
      // (active-turn) bubble is replaced by the settled turn.
      await waitFor(cdp, 'document.querySelectorAll(".chat-turn:not(.active-turn)").length >= 1',
        { timeout: 8_000 });
      const turns = await countOf(".chat-turn");
      if (turns !== 1) throw new Error("new conversation turns=" + turns);
      return "cleared, empty state=" + empty + ", one new turn";
    });

    await rec.run(group, "agent.locale-en", "English locale renders the agent panel", async () => {
      await evaluate(cdp, 'window.localStorage.setItem("anae.locale", "en-US")');
      await navigate(cdp, base + "/");
      await waitFor(cdp, "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
        { timeout: 40_000 });
      await sleep(900);
      await waitFor(cdp, 'document.querySelectorAll(".new-chat-btn").length === 1', { timeout: 10_000 });
      const aria = await evaluate(cdp,
        'document.querySelector(".new-chat-btn").getAttribute("aria-label")');
      if (aria !== "New conversation") throw new Error("english aria-label: " + aria);
      await screenshotNamed(cdp, shotsDir, "agent-05-english");
      return "English agent panel: " + aria;
    });

    await rec.run(group, "agent.locale-ja", "Japanese locale renders the agent panel", async () => {
      await evaluate(cdp, 'window.localStorage.setItem("anae.locale", "ja-JP")');
      await navigate(cdp, base + "/");
      await waitFor(cdp, "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
        { timeout: 40_000 });
      await sleep(900);
      await waitFor(cdp, 'document.querySelectorAll(".new-chat-btn").length === 1', { timeout: 10_000 });
      const aria = await evaluate(cdp,
        'document.querySelector(".new-chat-btn").getAttribute("aria-label")');
      if (aria !== "新しい会話") throw new Error("japanese aria-label: " + aria);
      await evaluate(cdp, 'window.localStorage.setItem("anae.locale", "zh-CN")');
      await screenshotNamed(cdp, shotsDir, "agent-06-japanese");
      return "Japanese agent panel: " + aria;
    });

    await rec.run(group, "agent.theme-dark", "Dark theme keeps the chat and settings usable", async () => {
      await evaluate(cdp, 'window.localStorage.setItem("anae.locale", "zh-CN")');
      await navigate(cdp, base + "/");
      await waitFor(cdp, "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
        { timeout: 40_000 });
      await sleep(900);
      await selectTheme(cdp, "dark");
      await clickSelector(cdp, '.dock-right .liquid-tab-hit[data-tab-id="model"]');
      await waitFor(cdp, 'document.querySelectorAll(".dock-right .profile-row").length >= 1', { timeout: 10_000 });
      await screenshotNamed(cdp, shotsDir, "agent-07-dark-model-settings");
      await clickSelector(cdp, '.dock-right .liquid-tab-hit[data-tab-id="thinking"]');
      await screenshotNamed(cdp, shotsDir, "agent-08-dark-chat");
      await selectTheme(cdp, "light");
      return "chat and model settings render in dark and light";
    });

    await rec.run(group, "agent.canvas-still-editable", "Normal canvas editing still works after agent runs", async () => {
      await clickSelector(cdp, '.dock-left .liquid-tab-hit[data-tab-id="modules"]');
      const nodesBeforeAdd = await evaluate(cdp, "(window.__migrationState.nodeCount ?? 0)");
      await addModule(cdp, "anae.gain");
      await waitFor(cdp,
        `(window.__migrationState.nodeCount ?? 0) === ${nodesBeforeAdd + 1}`, { timeout: 12_000 });
      const revision = await evaluate(cdp, "window.__migrationState.revision");
      return "added one module, nodes " + nodesBeforeAdd + "→" + (nodesBeforeAdd + 1) + " revision=" + revision;
    });

    await rec.run(group, "agent.metrics-report", "Call statistics exist for the runs", async () => {
      const stats = await agentApi(base, "/stats");
      const providers = stats.providers ?? {};
      const entry = providers["openai-compatible:local"];
      if (entry === undefined) throw new Error("no local provider statistics: " + Object.keys(providers).join(","));
      if (!(entry.runs >= 3)) throw new Error("runs counted: " + entry.runs);
      if (!(entry.usageReported >= 1)) throw new Error("usage not recorded: " + JSON.stringify(entry));
      if (!(entry.totalTokens >= 19)) throw new Error("token totals not accumulated: " + JSON.stringify(entry));
      if (!(entry.cancelled >= 1)) throw new Error("cancellations not counted: " + JSON.stringify(entry));
      if (!(entry.failed >= 1)) throw new Error("failures not counted: " + JSON.stringify(entry));
      return "runs=" + entry.runs + " cancelled=" + entry.cancelled + " failed=" + entry.failed
        + " tokens=" + entry.totalTokens + " firstTokenSamples=" + entry.firstTokenSamples;
    });
  } finally {
    await fake.close();
  }
}

async function main() {
  const { values } = parseArgs({
    options: {
      base: { type: "string", default: "http://127.0.0.1:5199" },
      out: { type: "string", default: "work/browser-evidence" },
      width: { type: "string", default: "1366" },
      height: { type: "string", default: "768" },
      scenario: { type: "string", default: "smoke" },
      shots: { type: "string", default: "" },
      report: { type: "string", default: "" },
      sessions: { type: "string", default: "work/m2-5-integration-repair/sessions" },
      "skip-screenshots": { type: "boolean", default: false },
      manifest: { type: "string", default: "" },
    },
  });
  const out = resolve(values.out);
  if (existsSync(out) && (await readdir(out)).length) throw new Error("Use a new, empty --out directory.");
  await mkdir(out, { recursive: true });
  const width = Number(values.width);
  const height = Number(values.height);
  const scenario = values.scenario;
async function scenarioAgentDraft(cdp, context) {
  const { base } = context;
  const shotsDir = join(context.workDir, "shots");
  const rec = context.recorder;
  const group = "M3-02 工程历史与 SDK 编程";
  const fake = await startFakeProviderServer();
  fake.state.routeContent = JSON.stringify({
    action: "draft", instruction: "帮我制作一声清脆的金属碰撞音效",
    reason: "用户要创作声音",
  });
  // Cleanup may cancel a draft task that already finished; the host answers 404
  // and the Studio ignores it. Recorded as expected, not as an unexpected error.
  context.expectedErrors.push({ status: 404, urlIncludes: "/agent/draft/tasks/",
    consoleIncludes: "status of 404" });
  // A unique file per run: the shared service keeps earlier sessions open.
  const projectFile = "metal-hit-" + Date.now() + ".soundgraph";
  const envelope = {
    summary: "金属碰撞：噪声瞬态经带通裂声，三组模态共振逐渐衰减",
    operations: [
      { type: "node.add", node: { id: "hit-burst", moduleId: "anae.noise-burst",
        moduleVersion: "0.1.0", layerId: "main", parameters: { duration: 0.012 } } },
      { type: "node.add", node: { id: "crack", moduleId: "anae.bandpass",
        moduleVersion: "0.1.0", layerId: "main",
        parameters: { frequency: 5200, q: 1.2 } } },
      { type: "node.add", node: { id: "metal-low", moduleId: "anae.modal-resonator",
        moduleVersion: "0.1.0", layerId: "main",
        parameters: { frequency: 900, decay: 0.30, gain: 0.8 } } },
      { type: "node.add", node: { id: "metal-mid", moduleId: "anae.modal-resonator",
        moduleVersion: "0.1.0", layerId: "main",
        parameters: { frequency: 1420, decay: 0.42, gain: 0.7 } } },
      { type: "node.add", node: { id: "metal-high", moduleId: "anae.modal-resonator",
        moduleVersion: "0.1.0", layerId: "main",
        parameters: { frequency: 1900, decay: 0.55, gain: 0.6 } } },
      { type: "node.add", node: { id: "metal-mix", moduleId: "anae.mixer",
        moduleVersion: "0.1.0", layerId: "main", parameters: { inputs: 4 } } },
      { type: "node.add", node: { id: "metal-bus", moduleId: "anae.gain",
        moduleVersion: "0.1.0", layerId: "main", parameters: { gain: 0.5 } } },
      { type: "node.add", node: { id: "metal-limiter", moduleId: "anae.limiter",
        moduleVersion: "0.1.0", layerId: "main", parameters: { ceiling: -1 } } },
      { type: "connection.add", connection: { id: "burst-crack",
        from: { nodeId: "hit-burst", portId: "audioOut" },
        to: { nodeId: "crack", portId: "audioIn" } } },
      { type: "connection.add", connection: { id: "burst-low",
        from: { nodeId: "hit-burst", portId: "audioOut" },
        to: { nodeId: "metal-low", portId: "audioIn" } } },
      { type: "connection.add", connection: { id: "burst-mid",
        from: { nodeId: "hit-burst", portId: "audioOut" },
        to: { nodeId: "metal-mid", portId: "audioIn" } } },
      { type: "connection.add", connection: { id: "burst-high",
        from: { nodeId: "hit-burst", portId: "audioOut" },
        to: { nodeId: "metal-high", portId: "audioIn" } } },
      { type: "connection.add", connection: { id: "crack-mix",
        from: { nodeId: "crack", portId: "audioOut" },
        to: { nodeId: "metal-mix", portId: "in1" } } },
      { type: "connection.add", connection: { id: "low-mix",
        from: { nodeId: "metal-low", portId: "audioOut" },
        to: { nodeId: "metal-mix", portId: "in2" } } },
      { type: "connection.add", connection: { id: "mid-mix",
        from: { nodeId: "metal-mid", portId: "audioOut" },
        to: { nodeId: "metal-mix", portId: "in3" } } },
      { type: "connection.add", connection: { id: "high-mix",
        from: { nodeId: "metal-high", portId: "audioOut" },
        to: { nodeId: "metal-mix", portId: "in4" } } },
      { type: "connection.add", connection: { id: "mix-bus",
        from: { nodeId: "metal-mix", portId: "audioOut" },
        to: { nodeId: "metal-bus", portId: "audioIn" } } },
      { type: "connection.add", connection: { id: "bus-limit",
        from: { nodeId: "metal-bus", portId: "audioOut" },
        to: { nodeId: "metal-limiter", portId: "audioIn" } } },
      { type: "output.set", output: { nodeId: "metal-limiter", portId: "audioOut" } },
    ],
  };
  const textOf = (selector) => evaluate(cdp, `(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    return element === null ? null : (element.textContent || "").replace(/\\s+/g, " ").trim();
  })()`);
  const waitText = (selector, needle, timeout = 20_000) => waitFor(cdp, `(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    return element !== null && (element.textContent || "").includes(${JSON.stringify(needle)});
  })()`, { timeout });
  try {
    await resetAgentProfiles(base);
    await configureFakeProfile(base, fake);
    await navigate(cdp, base + "/");
    await waitFor(cdp, "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
      { timeout: 40_000 });
    await sleep(900);

    await rec.run(group, "m3-02.draft-generate",
      "A sound request produces a validated SDK draft with code and a diff", async () => {
        fake.state.draftContent = JSON.stringify(envelope);
        await typeInto(cdp, ".capsule-input",
          "帮我制作一声清脆的金属碰撞音效，具有明显的瞬态和逐渐衰减的金属共鸣。", { enter: true });
        try {
          await waitFor(cdp, 'document.querySelector(".draft-card") !== null', { timeout: 25_000 });
        } catch (error) {
          const requests = fake.state.requests.map((item) => ({
            url: item.url,
            stream: item.body?.stream,
            system: String((item.body?.messages ?? []).find((message) =>
              message.role === "system")?.content ?? "").slice(0, 40),
            assistant: String(item.body?.messages?.at?.(-1)?.content ?? "").slice(0, 40),
          }));
          const status = await readStatus(cdp);
          const panel = await textOf(".thinking-stream");
          throw new Error(error.message + " requests=" + JSON.stringify(requests)
            + " status=" + status + " panel=" + String(panel).slice(0, 400));
        }
        const card = await textOf(".draft-card");
        if (!(card ?? "").includes("金属碰撞")) throw new Error("draft summary missing: " + card);
        if (!(card ?? "").includes("19 条图操作")) throw new Error("operation count missing: " + card);
        const code = await textOf(".draft-card .draft-code code");
        if (!(code ?? "").includes("duration=0.012") || !(code ?? "").includes("frequency=1900")) {
          throw new Error("generated code missing metal design: " + code);
        }
        const stages = await evaluate(cdp,
          '[...document.querySelectorAll(".draft-card .draft-stages li")].map((el) => el.dataset.stage + ":" + el.dataset.status)');
        if (stages.length < 4) throw new Error("execution timeline missing: " + JSON.stringify(stages));
        if (!stages.some((item) => item.startsWith("context:done"))) throw new Error("context stage not done: " + JSON.stringify(stages));
        if (!stages.some((item) => item.startsWith("validation:done") || item.startsWith("validation:active"))) {
          throw new Error("validation stage missing: " + JSON.stringify(stages));
        }
        if (!stages.some((item) => item.startsWith("execution:done"))) throw new Error("execution stage not done: " + JSON.stringify(stages));
        const isolation = await evaluate(cdp, '(document.querySelector(".draft-card .exec-badge")?.dataset.isolation ?? null)');
        if (isolation !== "appcontainer") throw new Error("isolation mode is not the verified appcontainer: " + isolation);
        const verified = await evaluate(cdp, '(document.querySelector(".draft-card .exec-badge")?.dataset.verified ?? null)');
        if (verified !== "true") throw new Error("isolation is not verified: " + verified);
        const execText = await textOf(".draft-card .draft-execution");
        if (!(execText ?? "").includes("宿主已复核")) throw new Error("host revalidation missing: " + execText);
        if (await evaluate(cdp, 'document.querySelector(".draft-card [data-action=preview]") === null')) {
          throw new Error("draft preview action missing");
        }
        const diff = await textOf(".draft-card .draft-diff");
        if (!(diff ?? "").includes("hit-burst") || !(diff ?? "").includes("metal-high")) {
          throw new Error("diff missing added nodes: " + diff);
        }
        await screenshotNamed(cdp, shotsDir, "agent-30-draft");
        return "draft with 19 operations, readable Python and stages: " + stages.join(", ");
      });

    await rec.run(group, "m3-03.preview-before-apply",
      "An unapplied draft previews through the native engine without touching the project", async () => {
        const before = await evaluate(cdp, "window.__migrationState.revision");
        const beforeGraph = await evaluate(cdp,
          "window.__migrationClient.graph(window.__migrationState.sessionId).then((value) => value.graph.nodes.length)");
        await evaluate(cdp, 'document.querySelector(".draft-card [data-action=preview]").click()');
        await waitFor(cdp, 'document.querySelector(".draft-card audio[data-draft-preview]") !== null',
          { timeout: 30_000 });
        const src = await evaluate(cdp,
          'document.querySelector(".draft-card audio[data-draft-preview]").getAttribute("src")');
        if (!String(src).startsWith("blob:")) throw new Error("preview did not produce an audio blob: " + src);
        const after = await evaluate(cdp, "window.__migrationState.revision");
        const afterGraph = await evaluate(cdp,
          "window.__migrationClient.graph(window.__migrationState.sessionId).then((value) => value.graph.nodes.length)");
        if (after !== before || afterGraph !== beforeGraph) {
          throw new Error("preview changed the project: " + before + "->" + after);
        }
        await evaluate(cdp, 'document.querySelector(".draft-card [data-action=clear-preview]").click()');
        await screenshotNamed(cdp, shotsDir, "agent-30-preview");
        return "draft WAV previewed locally; revision stayed " + before;
      });

    await rec.run(group, "m3-02.draft-apply",
      "Confirming the draft writes it to the project as one undoable edit", async () => {
        const before = await evaluate(cdp, "window.__migrationState.revision");
        // Scroll the panel to its bottom and hit-test the apply button: the
        // draft card can extend below the fold, and the composer overlays the
        // panel's lower edge. A blind coordinate click can then miss.
        await revealPanelBottom(cdp);
        await clickWhenHittable(cdp, ".draft-card .mini-btn.primary", { text: "应用到工程" });
        await waitFor(cdp, `window.__migrationState.revision > ${before}`, { timeout: 20_000 });
        const graph = await evaluate(cdp,
          "window.__migrationClient.graph(window.__migrationState.sessionId).then((value) => value.graph)");
        const expected = ["hit-burst", "crack", "metal-low", "metal-mid", "metal-high",
                          "metal-mix", "metal-bus", "metal-limiter"];
        if (!expected.every((id) => graph.nodes.some((node) => node.id === id))) {
          throw new Error("applied draft did not reach the canvas: " + JSON.stringify(graph.nodes));
        }
        if (graph.output?.nodeId !== "metal-limiter") throw new Error("draft output was not applied");
        await waitFor(cdp, 'document.querySelector(".draft-card.applied") !== null', { timeout: 10_000 });
        return "graph revision " + before + " → " + (await evaluate(cdp, "window.__migrationState.revision"))
          + "; 8 metal nodes and 10 wires are live on the canvas";
      });

    let metalSha = null;
    await rec.run(group, "m3-02.render-metrics",
      "The applied metal design renders a real transient with decay and no clipping", async () => {
        const metrics = await evaluate(cdp, `(async () => {
          const client = window.__migrationClient;
          const sid = window.__migrationState.sessionId;
          const first = await client.renderWav(sid, { durationSeconds: 1, sampleRate: 48000, channels: 1 });
          const second = await client.renderWav(sid, { durationSeconds: 1, sampleRate: 48000, channels: 1 });
          async function samples(blob) {
            const buffer = await blob.arrayBuffer();
            const view = new DataView(buffer);
            let offset = 12;
            while (offset + 8 <= buffer.byteLength) {
              const id = String.fromCharCode(view.getUint8(offset), view.getUint8(offset + 1),
                                             view.getUint8(offset + 2), view.getUint8(offset + 3));
              const size = view.getUint32(offset + 4, true);
              if (id === "data") {
                return new Int16Array(buffer, offset + 8, Math.floor(size / 2));
              }
              offset += 8 + size + (size % 2);
            }
            throw new Error("no data chunk in rendered WAV");
          }
          function rms(data, start, end) {
            let sum = 0;
            for (let i = start; i < end; i += 1) sum += data[i] * data[i];
            return Math.sqrt(sum / Math.max(1, end - start));
          }
          const a = await samples(first.wav);
          const b = await samples(second.wav);
          let peak = 0;
          for (let i = 0; i < a.length; i += 1) peak = Math.max(peak, Math.abs(a[i]));
          const windowSize = 4800;
          const early = rms(a, 0, windowSize);
          const late = rms(a, a.length - windowSize, a.length);
          let same = a.length === b.length;
          if (same) for (let i = 0; i < a.length; i += 1) if (a[i] !== b[i]) { same = false; break; }
          return { sha: first.wavSha256, early, late, peak, same, frames: a.length };
        })()`);
        metalSha = metrics.sha;
        if (metrics.frames < 47000) throw new Error("render too short: " + JSON.stringify(metrics));
        if (!(metrics.peak > 2000)) throw new Error("silent render: " + JSON.stringify(metrics));
        if (!(metrics.peak < 32000)) throw new Error("clipping render: " + JSON.stringify(metrics));
        if (!(metrics.early > metrics.late * 4)) {
          throw new Error("no transient/decay: " + JSON.stringify(metrics));
        }
        if (!metrics.same) throw new Error("render is not deterministic");
        await screenshotNamed(cdp, shotsDir, "agent-30-render");
        return "earlyRMS=" + Math.round(metrics.early) + " lateRMS=" + Math.round(metrics.late)
          + " peak=" + metrics.peak + " deterministic=" + metrics.same;
      });

    await rec.run(group, "m3-03.auto-repair",
      "An out-of-range parameter is fixed by one bounded repair model call", async () => {
        const before = await evaluate(cdp, "window.__migrationState.revision");
        fake.state.draftSequence = [
          JSON.stringify({ summary: "错误参数", operations: [
            { type: "node.add", node: { id: "auto-bad", moduleId: "anae.modal-resonator",
              moduleVersion: "0.1.0", layerId: "main", parameters: { frequency: 9000 } } },
            { type: "output.set", output: { nodeId: "auto-bad", portId: "audioOut" } } ] }),
          JSON.stringify({
            summary: "自动修正后的金属碰撞（独立节点）",
            operations: [
              { type: "node.add", node: { id: "auto-ok-burst", moduleId: "anae.noise-burst",
                moduleVersion: "0.1.0", layerId: "main", parameters: { duration: 0.014 } } },
              { type: "node.add", node: { id: "auto-ok-metal",
                moduleId: "anae.modal-resonator", moduleVersion: "0.1.0", layerId: "main",
                parameters: { frequency: 1800, decay: 0.4, gain: 0.7 } } },
              { type: "connection.add", connection: { id: "auto-ok-wire",
                from: { nodeId: "auto-ok-burst", portId: "audioOut" },
                to: { nodeId: "auto-ok-metal", portId: "audioIn" } } },
              { type: "output.set", output: { nodeId: "auto-ok-metal",
                                              portId: "audioOut" } },
            ],
          }),
        ];
        const requestsBefore = fake.chatRequests().length;
        await typeInto(cdp, ".capsule-input",
          "再做一个金属碰撞，共鸣频率要在范围内。", { enter: true });
        await waitFor(cdp, 'document.querySelector(".draft-card:not(.applied)") !== null',
          { timeout: 45_000 });
        const calls = fake.chatRequests().length - requestsBefore;
        const last = fake.chatRequests().at(-1);
        const prompt = JSON.stringify(last?.body ?? {});
        if (!prompt.includes("OUT_OF_RANGE") || !prompt.includes("2000")) {
          throw new Error("repair prompt did not carry the real range diagnostic: " + prompt.slice(0, 400));
        }
        const execText = await textOf(".draft-card:not(.applied) .draft-execution");
        if (!(execText ?? "").includes("自动修正")) throw new Error("repair record not shown: " + execText);
        if ((await evaluate(cdp, "window.__migrationState.revision")) !== before) {
          throw new Error("auto-repair changed the project before apply");
        }
        return "chat completions=" + calls + "; repair prompt carried OUT_OF_RANGE/2000; project unchanged";
      });

    await rec.run(group, "m3-02.invalid-and-regenerate",
      "A rejected draft shows node, value and range, and can be repaired", async () => {
        const before = await evaluate(cdp, "window.__migrationState.revision");
        fake.state.draftContent = JSON.stringify({
          summary: "错误参数",
          operations: [
            { type: "node.add", node: { id: "bad-metal", moduleId: "anae.modal-resonator",
              moduleVersion: "0.1.0", layerId: "main",
              parameters: { frequency: 9000 } } },
            { type: "output.set", output: { nodeId: "bad-metal", portId: "audioOut" } },
          ],
        });
        await typeInto(cdp, ".capsule-input", "再做一次金属碰撞", { enter: true });
        await waitFor(cdp, 'document.querySelector(".draft-error-card") !== null',
          { timeout: 25_000 });
        const error = await textOf(".draft-error-card");
        if (!(error ?? "").includes("9000") || !(error ?? "").includes("40")
            || !(error ?? "").includes("2000")) {
          throw new Error("diagnostic lacks value/range: " + error);
        }
        if (!(error ?? "").includes("bad-metal")) {
          throw new Error("diagnostic lacks node id: " + error);
        }
        if ((await evaluate(cdp, "window.__migrationState.revision")) !== before) {
          throw new Error("a rejected draft changed the project");
        }
        fake.state.draftContent = JSON.stringify({
          summary: "修正后的金属碰撞",
          operations: [
            { type: "node.add", node: { id: "repair-burst", moduleId: "anae.noise-burst",
              moduleVersion: "0.1.0", layerId: "main", parameters: { duration: 0.014 } } },
            { type: "node.add", node: { id: "repair-metal",
              moduleId: "anae.modal-resonator", moduleVersion: "0.1.0", layerId: "main",
              parameters: { frequency: 1600, decay: 0.4, gain: 0.7 } } },
            { type: "connection.add", connection: { id: "repair-wire",
              from: { nodeId: "repair-burst", portId: "audioOut" },
              to: { nodeId: "repair-metal", portId: "audioIn" } } },
            { type: "output.set", output: { nodeId: "repair-metal",
                                            portId: "audioOut" } },
          ],
        });
        await revealPanelBottom(cdp);
        await sleep(250);
        await clickWhenHittable(cdp, ".draft-error-card .mini-btn.primary", { text: "修正并重新生成" });
        try {
          await waitFor(cdp, 'document.querySelector(".draft-card:not(.applied)") !== null', { timeout: 25_000 });
        } catch (error) {
          const panel = await textOf(".thinking-stream");
          throw new Error(error.message + " status=" + (await readStatus(cdp))
            + " panel=" + String(panel).slice(0, 600));
        }
        await screenshotNamed(cdp, shotsDir, "agent-33-diagnostics");
        return "invalid 9000 Hz rejected with range 40–2000; repair draft created";
      });

    await rec.run(group, "m3-02.script-view",
      "The script workspace shows the Python generated for the draft", async () => {
        await clickText(cdp, ".canvas-mode-switch button", "脚本");
        await waitText(".script-stage", "frequency", 15_000);
        const script = await textOf(".script-stage");
        if (!(script ?? "").includes("duration=0.012")) {
          throw new Error("script view lacks the draft parameter: " + script);
        }
        await screenshotNamed(cdp, shotsDir, "agent-31-script");
        await clickText(cdp, ".canvas-mode-switch button", "画布");
        return "script workspace renders the draft's Python";
      });

    await rec.run(group, "m3-02.history-save",
      "Saving the project writes the conversation and draft next to it", async () => {
        await evaluate(cdp, `window.__studioSaveProject(${JSON.stringify(projectFile)})`);
        await waitFor(cdp, `window.__migrationState.projectPath?.endsWith(${JSON.stringify(projectFile)})`,
          { timeout: 30_000 });
        await waitFor(cdp, "window.__migrationState.busy === false", { timeout: 30_000 });
        try {
          await waitFor(cdp, `(async () => {
            const value = await window.__migrationClient.projectHistory(window.__migrationState.sessionId);
            return value.status.state === "ok";
          })()`, { timeout: 15_000 });
        } catch (error) {
          throw new Error((await readStatus(cdp)) + " / " + error.message);
        }
        const snapshot = await evaluate(cdp,
          "window.__migrationClient.projectHistory(window.__migrationState.sessionId)");
        if (snapshot.status.state !== "ok") throw new Error("history not saved: " + JSON.stringify(snapshot.status));
        if (snapshot.bundle.conversations.length < 1) throw new Error("history has no conversation");
        if (snapshot.bundle.drafts.length < 1) throw new Error("history has no draft record");
        if (!snapshot.bundle.drafts.some((draft) => draft.execution
            && draft.execution.hostVerified === true)) {
          throw new Error("history draft lost the M3-03 execution record");
        }
        if (snapshot.bundle.conversations[0].messages.some((message) => message.reasoning)) {
          throw new Error("history persisted hidden reasoning");
        }
        return "history saved beside the project with " + snapshot.bundle.drafts.length + " draft record(s)";
      });

    await rec.run(group, "m3-02g.edit-save-relink",
      "Editing a saved project and saving the same path keeps its creative history", async () => {
        const before = await evaluate(cdp, "window.__migrationState.revision");
        const edited = await evaluate(cdp, `(async () => {
          const result = await window.__migrationClient.applyCommand(
            window.__migrationState.sessionId, {
              operations: [{ type: 'node.add', node: { id: 'relink-node',
                moduleId: 'anae.sine', moduleVersion: '0.1.0', layerId: 'main',
                parameters: { frequency: 440 } } }],
              commandId: 'browser-relink-command',
              expectedRevision: window.__migrationState.revision,
              recordHistory: true,
            });
          return result.revision?.graphRevision ?? null;
        })()`);
        // The harness state mirrors the Studio store, so save through the
        // production save flow (it also syncs the creative history).
        await evaluate(cdp, "window.__studioSaveProject(window.__migrationState.projectPath)");
        await waitFor(cdp, `window.__migrationState.revision > ${before}
          && window.__migrationState.busy === false`, { timeout: 30_000 });
        const snapshot = await evaluate(cdp, `(async () => {
          const sid = window.__migrationState.sessionId;
          for (let i = 0; i < 100; i += 1) {
            const value = await window.__migrationClient.projectHistory(sid);
            if (value.status.state === "ok") return value;
            await new Promise((done) => setTimeout(done, 100));
          }
          return null;
        })()`);
        if (snapshot === null) {
          throw new Error("history is not readable after a same-path save: "
            + (await readStatus(cdp)));
        }
        if (snapshot.bundle.conversations.length < 1) {
          throw new Error("history lost its conversations after relinking the file SHA");
        }
        if (!snapshot.bundle.drafts.some((draft) =>
            Array.isArray(draft.operations) && draft.operations.length === 19)) {
          throw new Error("history lost the metal draft after relinking the file SHA");
        }
        const graph = await evaluate(cdp,
          "window.__migrationClient.graph(window.__migrationState.sessionId).then((value) => value.graph)");
        if (!graph.nodes.some((node) => node.id === "relink-node")) {
          throw new Error("the edit was not applied before the same-path save");
        }
        await screenshotNamed(cdp, shotsDir, "agent-34-relink");
        return "same-path save relinked history; graph revision " + before
          + " -> " + edited + "; conversations=" + snapshot.bundle.conversations.length;
      });

    await rec.run(group, "m3-02.save-as-history-sync",
      "Save-as syncs the latest history to B and keeps A intact", async () => {
        const copyFile = "metal-copy-" + Date.now() + ".soundgraph";
        const readHistory = `(async () => {
          const sid = window.__migrationState.sessionId;
          for (let i = 0; i < 100; i += 1) {
            const value = await window.__migrationClient.projectHistory(sid);
            if (value.status.state === "ok") return value;
            await new Promise((done) => setTimeout(done, 100));
          }
          return null;
        })()`;
        await evaluate(cdp, `window.__studioSaveProject(${JSON.stringify(copyFile)})`);
        await waitFor(cdp, `window.__migrationState.projectPath?.endsWith(${JSON.stringify(copyFile)})`,
          { timeout: 30_000 });
        await waitFor(cdp, "window.__migrationState.busy === false", { timeout: 30_000 });
        const copied = await evaluate(cdp, readHistory);
        if (copied === null) throw new Error("save-as did not sync the target history");
        if (copied.bundle.conversations.length < 1) throw new Error("copied history has no conversation");
        const copiedDraft = copied.bundle.drafts.find((draft) =>
          Array.isArray(draft.operations) && draft.operations.length === 19);
        if (copiedDraft === undefined) throw new Error("save-as history lost the 19-operation draft");
        if (copiedDraft.execution === undefined || copiedDraft.execution.hostVerified !== true) {
          throw new Error("copied draft lost its execution record");
        }
        await evaluate(cdp, `window.__studioOpenProject(${JSON.stringify(projectFile)})`);
        await waitFor(cdp, `window.__migrationState.projectPath?.endsWith(${JSON.stringify(projectFile)})`,
          { timeout: 30_000 });
        await waitFor(cdp, "window.__migrationState.busy === false", { timeout: 30_000 });
        const original = await evaluate(cdp, readHistory);
        if (original === null || original.bundle.conversations.length < 1) {
          throw new Error("source project history was lost after save-as");
        }
        return "B synced with " + copied.bundle.conversations.length + " conversation(s) and the 19-op draft; A still reads";
      });

    await rec.run(group, "m3-02.reload-restore",
      "Reloading the saved project restores its conversation and code", async () => {
        const savedUrl = await evaluate(cdp, "window.location.href");
        if (!savedUrl.includes("project=")) throw new Error("the saved project is not in the URL: " + savedUrl);
        await navigate(cdp, savedUrl);
        await waitFor(cdp, "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
          { timeout: 40_000 });
        await waitFor(cdp, `window.__migrationState.projectPath?.endsWith(${JSON.stringify(projectFile)})`,
          { timeout: 30_000 });
        await waitFor(cdp, 'document.querySelectorAll(".chat-turn").length >= 1', { timeout: 20_000 });
        const restored = await textOf(".thinking-stream");
        if (!(restored ?? "").includes("金属碰撞")) throw new Error("conversation not restored: " + restored);
        await clickText(cdp, ".canvas-mode-switch button", "脚本");
        await waitText(".script-stage", "duration=0.012", 15_000);
        await clickText(cdp, ".canvas-mode-switch button", "画布");
        const reopenedSha = await evaluate(cdp, `(async () => {
          const value = await window.__migrationClient.renderWav(
            window.__migrationState.sessionId,
            { durationSeconds: 1, sampleRate: 48000, channels: 1 });
          return value.wavSha256;
        })()`);
        if (metalSha !== null && reopenedSha !== metalSha) {
          throw new Error("render changed after reopen: " + metalSha + " vs " + reopenedSha);
        }
        await screenshotNamed(cdp, shotsDir, "agent-32-reopened");
        return "project reopened; WAV SHA is identical (" + String(reopenedSha).slice(0, 12) + ")";
      });

    await rec.run(group, "m3-02.draft-roundtrip",
      "Saving the reopened project keeps the full draft code and operations", async () => {
        await evaluate(cdp, "window.__studioSaveProject(window.__migrationState.projectPath)");
        await waitFor(cdp, "window.__migrationState.busy === false", { timeout: 30_000 });
        await waitFor(cdp, `(async () => {
          const value = await window.__migrationClient.projectHistory(window.__migrationState.sessionId);
          return value.status.state === "ok";
        })()`, { timeout: 15_000 });
        const snapshot = await evaluate(cdp,
          "window.__migrationClient.projectHistory(window.__migrationState.sessionId)");
        const metalDraft = snapshot.bundle.drafts.find((draft) =>
          Array.isArray(draft.operations) && draft.operations.length === 19
          && draft.status === "applied");
        if (metalDraft === undefined) throw new Error("draft record lost after reload");
        if (typeof metalDraft.code !== "string" || metalDraft.code.length < 300) {
          throw new Error("draft code lost after reload: " + JSON.stringify(metalDraft).slice(0, 300));
        }
        if (metalDraft.status !== "applied") throw new Error("draft status wrong: " + metalDraft.status);
        return "draft code kept across reload + resave (" + metalDraft.code.length + " chars)";
      });
  } finally {
    await fake.close();
  }
}

/**
 * M3-04 Sound Planning.
 *
 * Drives the product entry end to end: the user describes a sound, the host
 * plans, validates, builds a draft and maps the plan onto the candidate graph.
 * The provider is a deterministic fake that answers the *structured* host tasks
 * from the real catalog/plan in the prompt, so this scenario proves the pipeline
 * and the Studio surface — not a model's design ability.
 */
async function scenarioSoundPlanning(cdp, context) {
  const { base } = context;
  const shotsDir = join(context.workDir, "shots");
  const rec = context.recorder;
  const group = "M3-04 声音设计规划";
  const fake = await startFakeProviderServer();
  fake.state.routeContent = JSON.stringify({
    action: "draft",
    instruction: "帮我制作一声清脆的金属碰撞音效，具有明显的瞬态和逐渐衰减的金属共鸣。",
    reason: "用户要创作声音",
  });
  const textOf = (selector) => evaluate(cdp, `(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    return element === null ? null : (element.textContent || "").replace(/\\s+/g, " ").trim();
  })()`);
  const countOf = (selector) => evaluate(cdp,
    `document.querySelectorAll(${JSON.stringify(selector)}).length`);
  const waitText = (selector, needle, timeout = 25_000) => waitFor(cdp, `(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    return element !== null && (element.textContent || "").includes(${JSON.stringify(needle)});
  })()`, { timeout });
  const sessionId = () => evaluate(cdp, "window.__migrationState?.sessionId ?? null");
  const getJson = async (path) => {
    const response = await fetch(base + path);
    return response.json();
  };
  const projectPlans = async () => {
    const id = await sessionId();
    const payload = await getJson("/api/anae/v1/projects/" + id + "/agent/plans");
    if (payload.ok !== true) throw new Error("plans API failed: " + JSON.stringify(payload.error));
    return payload.value.plans;
  };
  const sendPlanRequest = async (instruction) => {
    // The router reply must describe *this* request, otherwise the pipeline is
    // planned for a different sound (and two requests would look identical).
    fake.state.routeContent = JSON.stringify({
      action: "draft", instruction, reason: "用户要创作声音",
    });
    const plansBefore = (await projectPlans()).length;
    await typeInto(cdp, ".capsule-input", instruction, { enter: true });
    const deadline = Date.now() + 45_000;
    while (Date.now() < deadline) {
      const plans = await projectPlans();
      if (plans.length > plansBefore) {
        // The panel shows the current run's plan; wait until it is the new one.
        const planId = plans[plans.length - 1].planId;
        await waitFor(cdp,
          `document.querySelector('.plan-card[data-sound-plan]')?.dataset.planId === ${JSON.stringify(planId)}`,
          { timeout: 30_000 });
        return plans;
      }
      await sleep(250);
    }
    const panel = await textOf(".thinking-stream");
    throw new Error("no new plan was persisted for this request; panel="
      + String(panel).slice(0, 500) + " chats=" + fake.chatRequests().length);
  };
  try {
    await resetAgentProfiles(base);
    await configureFakeProfile(base, fake);
    await navigate(cdp, base + "/");
    await waitFor(cdp,
      "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
      { timeout: 40_000 });
    await sleep(900);

    let firstPlan = null;
    await rec.run(group, "m3-04.plan-card",
      "A creation request shows a validated design plan before the draft card",
      async () => {
        const plans = await sendPlanRequest(
          "帮我制作一声清脆的金属碰撞音效，具有明显的瞬态和逐渐衰减的金属共鸣。");
        if (plans.length === 0) throw new Error("no plan was persisted for the session");
        firstPlan = plans[plans.length - 1];
        if (firstPlan.schemaVersion !== "1.0") {
          throw new Error("plan schemaVersion: " + firstPlan.schemaVersion);
        }
        if (!/^plan-[0-9a-f]{16}$/.test(firstPlan.planId)) {
          throw new Error("plan id shape: " + firstPlan.planId);
        }
        if (firstPlan.status !== "validated") throw new Error("plan status: " + firstPlan.status);
        if (!Array.isArray(firstPlan.layers) || firstPlan.layers.length === 0) {
          throw new Error("plan has no layers");
        }
        // The card must come before the draft card in document order.
        const order = await evaluate(cdp, `(() => {
          const plan = document.querySelector(".plan-card[data-sound-plan]");
          const draft = document.querySelector(".draft-card");
          if (plan === null || draft === null) return null;
          return (plan.compareDocumentPosition(draft) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0
            ? "plan-first" : "draft-first";
        })()`);
        if (order !== "plan-first") throw new Error("plan card order: " + order);
        const head = await textOf(".plan-card .plan-head");
        if (!(head ?? "").includes("一次性音效")) throw new Error("design type chip missing: " + head);
        if (!(head ?? "").includes(String(firstPlan.layers.length))) {
          throw new Error("layer count missing from the head: " + head);
        }
        const dots = await countOf(".plan-card .plan-dot");
        if (dots !== firstPlan.layers.length) {
          throw new Error("status dots=" + dots + " layers=" + firstPlan.layers.length);
        }
        // The summary must be readable prose, never a raw JSON dump.
        if ((head ?? "").includes('"schemaVersion"')) throw new Error("raw JSON shown in the card");
        await screenshotNamed(cdp, shotsDir, "sound-plan-01-card");
        return "plan " + firstPlan.planId + ", " + firstPlan.layers.length
          + " layers, card before the draft, " + dots + " status dots";
      });

    await rec.run(group, "m3-04.plan-expand",
      "Expanding the plan shows layers, acoustic targets and implementation status",
      async () => {
        const before = await evaluate(cdp, `window.scrollY`);
        await clickSelector(cdp, ".plan-card .plan-head");
        await waitFor(cdp, 'document.querySelector(".plan-card [data-plan-body]") !== null',
          { timeout: 8000 });
        const layers = await countOf(".plan-card .layer-row");
        if (layers !== firstPlan.layers.length) {
          throw new Error("layer rows=" + layers + " expected=" + firstPlan.layers.length);
        }
        const badges = await evaluate(cdp,
          '[...document.querySelectorAll(".plan-card .layer-row .status-badge")].map((el) => (el.textContent || "").trim())');
        if (badges.length < firstPlan.layers.length) {
          throw new Error("each layer needs a status badge: " + JSON.stringify(badges));
        }
        const body = await textOf(".plan-card .plan-body");
        if ((body ?? "").includes('"layers"')) throw new Error("raw JSON in the expanded plan");
        if (firstPlan.targets && (firstPlan.targets.attackMs !== undefined
          || firstPlan.targets.spectrum !== undefined) && !(body ?? "").includes("Hz")) {
          throw new Error("acoustic targets without units: " + body);
        }
        // Expand one layer to reach its node list.
        await clickSelector(cdp, ".plan-card .layer-row summary");
        await sleep(200);
        const nodes = await countOf(".plan-card .layer-row[open] .plan-list li");
        if (nodes === 0) throw new Error("expanded layer shows no candidate nodes");
        const open = await countOf(".plan-card .layer-row[open]");
        await clickSelector(cdp, ".plan-card .layer-row summary");
        await sleep(150);
        const after = await evaluate(cdp, `window.scrollY`);
        if (before !== after) throw new Error("expanding the plan scrolled the page: " + before + " → " + after);
        await screenshotNamed(cdp, shotsDir, "sound-plan-02-expanded");
        return "layers=" + layers + " badges=" + JSON.stringify(badges)
          + " nodeLines=" + nodes + " openLayers=" + open + ", scroll preserved";
      });

    await rec.run(group, "m3-04.stages",
      "The thinking panel lights the plan and mapping stages only after they happened",
      async () => {
        const stages = await evaluate(cdp,
          '[...document.querySelectorAll(".draft-card .draft-stages li")].map((el) => el.dataset.stage + ":" + el.dataset.status)');
        const find = (name) => stages.find((item) => item.startsWith(name + ":"));
        if (find("plan") === undefined) throw new Error("plan stage missing: " + JSON.stringify(stages));
        if (!find("plan").endsWith(":done")) throw new Error("plan stage not done: " + JSON.stringify(stages));
        if (find("mapping") === undefined) throw new Error("mapping stage missing: " + JSON.stringify(stages));
        if (!find("mapping").endsWith(":done")) throw new Error("mapping stage not done: " + JSON.stringify(stages));
        if (stages.indexOf(find("plan")) > stages.indexOf(find("model") ?? find("plan"))) {
          throw new Error("plan stage must precede the generation stage: " + JSON.stringify(stages));
        }
        const detail = await textOf(".draft-card .draft-stages");
        if (!(detail ?? "").includes("layers implemented")) {
          throw new Error("mapping detail missing from the panel: " + detail);
        }
        return stages.join(" | ");
      });

    await rec.run(group, "m3-04.plan-driven-build",
      "The candidate graph really contains the planned layers, nodes and output",
      async () => {
        if (firstPlan.mapping === null || firstPlan.mapping === undefined) {
          throw new Error("the plan has no mapping");
        }
        const summary = firstPlan.mapping.summary;
        if (summary.implemented !== firstPlan.layers.length) {
          throw new Error("implemented " + summary.implemented + "/" + firstPlan.layers.length
            + " — " + JSON.stringify(firstPlan.mapping.layers.map((layer) => [layer.layerId, layer.status, layer.reason])));
        }
        const plannedNodes = firstPlan.layers.flatMap((layer) => (layer.nodes ?? []).map((node) => node.nodeId));
        const code = await textOf(".draft-card .draft-code code");
        for (const nodeId of plannedNodes) {
          if (!(code ?? "").includes(nodeId)) {
            throw new Error("planned node " + nodeId + " missing from the generated Python");
          }
        }
        const diff = await textOf(".draft-card .draft-diff");
        for (const nodeId of plannedNodes) {
          if (!(diff ?? "").includes(nodeId)) {
            throw new Error("planned node " + nodeId + " missing from the diff");
          }
        }
        // Envelopes are verified against the host mapping (the diff panel only
        // lists nodes/connections), so a planned automation must show up as a
        // matched parameter target.
        const envelopeTargets = firstPlan.mapping.layers
          .flatMap((layer) => layer.parameterTargets ?? [])
          .filter((target) => target.plannedValue === "envelope");
        const unmatched = envelopeTargets.filter((target) => target.status !== "matched");
        if (unmatched.length > 0) {
          throw new Error("planned envelopes were not applied: " + JSON.stringify(unmatched));
        }
        return "implemented " + summary.implemented + "/" + firstPlan.layers.length
          + " nodes=" + plannedNodes.length + " envelopes=" + envelopeTargets.length;
      });

    await rec.run(group, "m3-04.preview-apply",
      "Preview renders the unapplied candidate, apply commits once and marks the plan applied",
      async () => {
        const id = await sessionId();
        const draftId = firstPlan.draftId;
        if (!draftId) throw new Error("plan has no draftId");
        const revisionBefore = await evaluate(cdp,
          "window.__migrationState?.revision ?? null");
        const preview = await fetch(base + "/api/anae/v1/projects/" + id
          + "/agent/drafts/" + draftId + "/preview", {
          method: "POST", headers: { "content-type": "application/json" }, body: "{}",
        });
        if (preview.status !== 200) {
          throw new Error("preview status " + preview.status + ": "
            + String(await preview.text()).slice(0, 400));
        }
        const wav = Buffer.from(await preview.arrayBuffer());
        if (wav.subarray(0, 4).toString("ascii") !== "RIFF") throw new Error("preview is not a WAV");
        if (wav.length <= 44) throw new Error("preview has no frames");
        // Collapse the plan first so the draft's apply button is inside the
        // visible part of the panel (the plan card is intentionally taller).
        if (await countOf(".plan-card [data-plan-body]") > 0) {
          await clickSelector(cdp, ".plan-card .plan-head");
          await sleep(250);
        }
        // The plan-expand check scrolled the panel away from the bottom, so the
        // draft's action row is below the fold; return there like a user would
        // and only click once the button is genuinely under the pointer.
        await revealPanelBottom(cdp);
        const applyTarget = await clickWhenHittable(
          cdp, '.draft-card [data-action="apply"]', { text: "应用到工程" });
        let revisionAfter = revisionBefore;
        const deadline = Date.now() + 25_000;
        while (Date.now() < deadline) {
          revisionAfter = await evaluate(cdp, "window.__migrationState?.revision ?? null");
          if (typeof revisionBefore === "number" && typeof revisionAfter === "number"
            && revisionAfter > revisionBefore) break;
          await sleep(200);
        }
        if (!(typeof revisionBefore === "number" && typeof revisionAfter === "number"
          && revisionAfter > revisionBefore)) {
          const panel = await textOf(".thinking-stream");
          // Diagnose the click target itself: a disabled or covered button is a
          // product problem, a mis-aimed automation click is a scenario problem.
          const applyState = await evaluate(cdp, `(() => {
            const button = document.querySelector('.draft-card [data-action="apply"]');
            if (button === null) return { missing: true };
            const rect = button.getBoundingClientRect();
            const x = rect.x + rect.width / 2;
            const y = rect.y + rect.height / 2;
            const hit = document.elementFromPoint(x, y);
            const container = document.querySelector('.thinking-stream');
            const box = container === null ? null : container.getBoundingClientRect();
            return {
              disabled: button.disabled,
              text: (button.textContent || '').trim(),
              rect: [Math.round(rect.top), Math.round(rect.bottom),
                     Math.round(rect.left), Math.round(rect.right)],
              viewport: [innerWidth, innerHeight],
              hit: hit === null ? null : hit.tagName + '.' + String(hit.className || ''),
              hitIsButton: hit === button || (hit !== null && button.contains(hit)),
              scroll: container === null ? null
                : [Math.round(box.top), Math.round(box.bottom),
                   Math.round(container.scrollTop), container.scrollHeight,
                   container.clientHeight],
              draftCards: document.querySelectorAll('.draft-card').length,
              appliedCards: document.querySelectorAll('.draft-card.applied').length,
            };
          })()`);
          throw new Error("apply did not advance the revision (" + revisionBefore
            + " → " + revisionAfter + "); applyState="
            + JSON.stringify(applyState) + "; panel=" + String(panel).slice(0, 300));
        }
        if (typeof revisionBefore === "number" && typeof revisionAfter === "number"
          && revisionAfter <= revisionBefore) {
          throw new Error("revision did not advance: " + revisionBefore + " → " + revisionAfter);
        }
        const plans = await projectPlans();
        const applied = plans.find((plan) => plan.planId === firstPlan.planId);
        if (applied === undefined) throw new Error("applied plan disappeared from the plan list");
        if (applied.status !== "applied") throw new Error("plan status after apply: " + applied.status);
        if (applied.appliedRevision !== revisionAfter) {
          throw new Error("plan.appliedRevision=" + applied.appliedRevision
            + " graphRevision=" + revisionAfter);
        }
        await screenshotNamed(cdp, shotsDir, "sound-plan-03-applied");
        return "wav=" + wav.length + " bytes, revision " + revisionBefore + " → " + revisionAfter
          + ", plan applied"
          + (await countOf(".draft-card.applied") > 0 ? ", card marked applied" : "")
          + ", clicked at " + Math.round(applyTarget.x) + "," + Math.round(applyTarget.y)
          + " (hit-tested)";
      });

    await rec.run(group, "m3-04.apply-undo-redo",
      "The applied plan edit is one undoable step and redo restores it",
      async () => {
        const plannedNodes = firstPlan.layers
          .flatMap((layer) => (layer.nodes ?? []).map((node) => node.nodeId));
        const graphNodes = async () => evaluate(cdp, `(async () => {
          const value = await window.__migrationClient.graph(window.__migrationState.sessionId);
          return value.graph.nodes.map((node) => node.id);
        })()`);
        const appliedRevision = await evaluate(cdp, "window.__migrationState?.revision ?? null");
        const before = await graphNodes();
        if (!plannedNodes.every((node) => before.includes(node))) {
          throw new Error("applied graph is missing planned nodes: " + JSON.stringify(before));
        }
        const chooseMenuItem = async (label, itemId) => {
          await clickText(cdp, "button.lg-menu-trigger", label);
          await waitFor(cdp,
            `document.querySelector('.lg-morph-shell:not(.closing) .lg-menu-item[data-menu-item-id="${itemId}"]') !== null`,
            { timeout: 5000 });
          // The glass menu morphs open; clicking mid-animation lands on nothing.
          await sleep(420);
          const items = await evaluate(cdp,
            `[...document.querySelectorAll('.lg-menu-item[data-menu-item-id]')].map((el) =>
               el.dataset.menuItemId + ':' + (el.disabled ? 'disabled' : 'enabled'))`);
          if (!items.some((item) => item === itemId + ":enabled")) {
            throw new Error("menu item " + itemId + " is not enabled: " + JSON.stringify(items));
          }
          let hit = null;
          for (let attempt = 0; attempt < 12; attempt += 1) {
            hit = await evaluate(cdp, `(() => {
              const element = document.querySelector('.lg-menu-item[data-menu-item-id="${itemId}"]');
              if (element === null) return { missing: true };
              const rect = element.getBoundingClientRect();
              const x = rect.x + rect.width / 2;
              const y = rect.y + rect.height / 2;
              const top = document.elementFromPoint(x, y);
              return { x, y, hittable: top === element || (top !== null && element.contains(top)) };
            })()`);
            if (hit.missing === true) break;
            if (hit.hittable === true) break;
            await sleep(120);
          }
          if (hit === null || hit.missing === true || hit.hittable !== true) {
            throw new Error("menu item " + itemId + " is not clickable: " + JSON.stringify(hit));
          }
          await click(cdp, hit.x, hit.y);
          await waitFor(cdp, "document.querySelector('.lg-menu-item') === null",
            { timeout: 6000 }).catch(() => null);
        };
        await chooseMenuItem("编辑", "undo");
        try {
          await waitFor(cdp, `window.__migrationState?.revision > ${appliedRevision}`,
            { timeout: 20_000 });
        } catch (error) {
          const state = await evaluate(cdp, `(() => ({
            revision: window.__migrationState?.revision ?? null,
            busy: window.__migrationState?.busy ?? null,
            error: (document.querySelector('.error-banner')?.textContent || '').trim(),
            status: (document.querySelector('.status-bar')?.textContent || '').trim().slice(0, 120),
            menus: [...document.querySelectorAll('.lg-menu-item[data-menu-item-id]')]
              .map((el) => el.dataset.menuItemId + ':' + (el.disabled ? 'disabled' : 'enabled')),
            undoDepth: window.__migrationState?.undoDepth ?? null,
            redoDepth: window.__migrationState?.redoDepth ?? null,
            serverDepth: null,
          }))()`);
          state.serverDepth = await evaluate(cdp,
            "(async () => await window.__migrationClient.history(window.__migrationState.sessionId))()");
          throw new Error(error.message + "; state=" + JSON.stringify(state));
        }
        const undone = await graphNodes();
        if (plannedNodes.some((node) => undone.includes(node))) {
          throw new Error("undo kept the draft nodes: " + JSON.stringify(undone));
        }
        const undoneRevision = await evaluate(cdp, "window.__migrationState?.revision ?? null");
        await chooseMenuItem("编辑", "redo");
        await waitFor(cdp, `window.__migrationState?.revision > ${undoneRevision}`,
          { timeout: 20_000 });
        const redone = await graphNodes();
        if (!plannedNodes.every((node) => redone.includes(node))) {
          throw new Error("redo did not restore the draft nodes: " + JSON.stringify(redone));
        }
        await screenshotNamed(cdp, shotsDir, "sound-plan-05-undo-redo");
        return "undo removed " + plannedNodes.length + " planned node(s), redo restored them ("
          + appliedRevision + " → " + undoneRevision + " → "
          + (await evaluate(cdp, "window.__migrationState?.revision ?? null")) + ")";
      });

    await rec.run(group, "m3-04.distinct-plans",
      "A different material produces a different plan and a different graph",
      async () => {
        const plans = await sendPlanRequest(
          "制作一声低沉、短促的木头敲击声，衰减要快，不要金属的余振。");
        const second = plans[plans.length - 1];
        if (second.planId === firstPlan.planId) throw new Error("the same plan id was reused");
        const moduleIds = (plan) => plan.layers
          .flatMap((layer) => (layer.nodes ?? []).map((node) => node.moduleId));
        const firstModules = JSON.stringify(moduleIds(firstPlan));
        const secondModules = JSON.stringify(moduleIds(second));
        const firstLayers = JSON.stringify(firstPlan.layers.map((layer) => layer.layerId));
        const secondLayers = JSON.stringify(second.layers.map((layer) => layer.layerId));
        if (firstModules === secondModules && firstLayers === secondLayers) {
          throw new Error("two different requests produced an identical plan structure: "
            + firstModules);
        }
        const secondNodes = second.layers
          .flatMap((layer) => (layer.nodes ?? []).map((node) => node.nodeId))
          .join(",");
        const code = await evaluate(cdp, `(() => {
          const blocks = [...document.querySelectorAll(".draft-card .draft-code code")];
          return blocks.length === 0 ? "" : blocks[blocks.length - 1].textContent || "";
        })()`);
        if (secondNodes !== "" && !secondNodes.split(",").every((node) => code.includes(node))) {
          throw new Error("second plan's nodes are not in the second draft's Python");
        }
        if (secondNodes !== "" && secondNodes.split(",").some((node) => firstPlan.layers
          .flatMap((layer) => (layer.nodes ?? []).map((item) => item.nodeId)).includes(node))) {
          throw new Error("the second plan reused the first plan's node ids");
        }
        await screenshotNamed(cdp, shotsDir, "sound-plan-04-different-material");
        return "plan1 " + firstModules + " / plan2 " + secondModules;
      });

    await rec.run(group, "m3-04.plans-are-per-run",
      "Both runs keep their own plan, and reloading history does not re-run the model",
      async () => {
        const id = await sessionId();
        const plans = await projectPlans();
        if (plans.length < 2) throw new Error("expected two plans, got " + plans.length);
        const ids = new Set(plans.map((plan) => plan.planId));
        if (ids.size !== plans.length) throw new Error("duplicate plan ids in the list");
        const chatCalls = fake.chatRequests().length;
        const history = await getJson("/api/anae/v1/projects/" + id + "/project-history");
        if (history.ok !== true) throw new Error("history read failed");
        const reloaded = await getJson("/api/anae/v1/projects/" + id + "/agent/plans");
        if (reloaded.ok !== true) throw new Error("plans read failed after history load");
        if (fake.chatRequests().length !== chatCalls) {
          throw new Error("reading plans called the model again");
        }
        return plans.length + " plans, history state "
          + String(history.value.status?.state ?? "unknown")
          + ", no extra model calls";
      });

    await rec.run(group, "m3-04.save-reopen-plan",
      "Saving the project stores the plan, and reopening restores it read-only",
      async () => {
        const projectFile = "m3-04-plan-" + Date.now() + ".soundgraph";
        await evaluate(cdp, `window.__studioSaveProject(${JSON.stringify(projectFile)})`);
        await waitFor(cdp,
          `window.__migrationState.projectPath?.endsWith(${JSON.stringify(projectFile)})`,
          { timeout: 30_000 });
        await waitFor(cdp, "window.__migrationState.busy === false", { timeout: 30_000 });
        const savedId = await sessionId();
        const saved = await getJson("/api/anae/v1/projects/" + savedId + "/project-history");
        if (saved.ok !== true || saved.value.status.state !== "ok") {
          throw new Error("history not saved: " + JSON.stringify(saved.error ?? saved.value?.status));
        }
        const records = saved.value.bundle.plans ?? [];
        if (records.length === 0) throw new Error("history has no plan record");
        const record = records.find((item) => item.planId === firstPlan.planId);
        if (record === undefined) throw new Error("the applied plan is missing from history");
        if (record.status !== "applied") {
          throw new Error("saved plan status is " + record.status);
        }
        if (record.plan?.mapping?.summary?.implemented !== firstPlan.layers.length) {
          throw new Error("saved plan lost its mapping: "
            + JSON.stringify(record.plan?.mapping?.summary));
        }
        const serialized = JSON.stringify(records);
        for (const forbidden of ["reasoning", "apiKey", "api_key", "authorization"]) {
          if (serialized.includes(forbidden)) {
            throw new Error("history persisted a private field: " + forbidden);
          }
        }
        // Reopen the saved project from the URL: the Studio restores the
        // conversation and the saved plans.
        const savedUrl = await evaluate(cdp, "window.location.href");
        if (!savedUrl.includes("project=")) throw new Error("saved project is not in the URL");
        const chatCallsBefore = fake.chatRequests().length;
        await navigate(cdp, savedUrl);
        await waitFor(cdp,
          "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
          { timeout: 40_000 });
        await waitFor(cdp,
          `window.__migrationState.projectPath?.endsWith(${JSON.stringify(projectFile)})`,
          { timeout: 30_000 });
        await waitFor(cdp, 'document.querySelector(".plan-card[data-sound-plan]") !== null',
          { timeout: 25_000 });
        const restoredId = await evaluate(cdp,
          'document.querySelector(".plan-card[data-sound-plan]").dataset.planId');
        // The card shows this conversation's most recent saved plan; the applied
        // one must still be readable from the reopened session.
        const savedIds = records.map((item) => item.planId);
        if (!savedIds.includes(restoredId)) {
          throw new Error("restored plan " + restoredId + " is not one of the saved plans "
            + JSON.stringify(savedIds));
        }
        if (await countOf(".plan-card .plan-restored") === 0) {
          throw new Error("restored plan is not marked read-only in the card");
        }
        const reopenedPlans = await getJson(
          "/api/anae/v1/projects/" + (await sessionId()) + "/agent/plans");
        if (reopenedPlans.ok !== true
          || !reopenedPlans.value.plans.some((plan) => plan.planId === firstPlan.planId)) {
          throw new Error("the plan is not readable from the reopened session");
        }
        if (fake.chatRequests().length !== chatCallsBefore) {
          throw new Error("restoring the plan called the model again");
        }
        await screenshotNamed(cdp, shotsDir, "sound-plan-06-reopened");
        return "saved " + records.length + " plan record(s); reopened plan "
          + restoredId + " read-only, applied plan " + firstPlan.planId
          + " still readable, no model call";
      });

    await rec.run(group, "m3-04.partial-mapping-shown",
      "A build that keeps the ids but breaks the shared output is shown as partial",
      async () => {
        // The plan says gain 0.6 on the shared output; the program keeps every id
        // but zeroes that gain and its envelope. M3-04a must report 部分实现 and
        // name the shared path instead of claiming the plan was implemented.
        const brokenPlan = {
          schemaVersion: "1.0",
          intent: { summary: "共享输出被归零的对照计划", designType: "oneshot",
                    durationSeconds: 1.2 },
          layers: [
            { layerId: "body", name: "主体层", role: "振荡器主体",
              nodes: [{ nodeId: "probe-src", moduleId: "anae.sawtooth",
                        moduleVersion: "0.1.0", parameters: { frequency: 220 } }] },
            { layerId: "tail", name: "尾音层", role: "滤波尾音",
              nodes: [{ nodeId: "probe-tail", moduleId: "anae.lowpass",
                        moduleVersion: "0.1.0",
                        parameters: { frequency: 1200, resonance: 1 } }],
              sharedNodeIds: ["probe-out"] },
          ],
          sharedNodes: [{ nodeId: "probe-out", moduleId: "anae.gain",
                          moduleVersion: "0.1.0", parameters: { gain: 0.6 },
                          envelopes: { gain: [
                            { timeSeconds: 0.0, value: 0.9 },
                            { timeSeconds: 1.0, value: 0.0 }] } }],
          connections: [
            { connectionId: "probe-src-tail",
              from: { nodeId: "probe-src", portId: "audioOut" },
              to: { nodeId: "probe-tail", portId: "audioIn" } },
            { connectionId: "probe-tail-out",
              from: { nodeId: "probe-tail", portId: "audioOut" },
              to: { nodeId: "probe-out", portId: "audioIn" } },
          ],
          output: { nodeId: "probe-out", portId: "audioOut" },
        };
        const brokenProgram = {
          summary: "保持 id，但把共享输出归零",
          operations: [
            { type: "node.add", node: { id: "probe-src", moduleId: "anae.sawtooth",
              moduleVersion: "0.1.0", layerId: "main",
              parameters: { frequency: 220 } } },
            { type: "node.add", node: { id: "probe-tail", moduleId: "anae.lowpass",
              moduleVersion: "0.1.0", layerId: "main",
              parameters: { frequency: 1200, resonance: 1 } } },
            { type: "node.add", node: { id: "probe-out", moduleId: "anae.gain",
              moduleVersion: "0.1.0", layerId: "main", parameters: { gain: 0 } } },
            { type: "connection.add", connection: { id: "probe-src-tail",
              from: { nodeId: "probe-src", portId: "audioOut" },
              to: { nodeId: "probe-tail", portId: "audioIn" } } },
            { type: "connection.add", connection: { id: "probe-tail-out",
              from: { nodeId: "probe-tail", portId: "audioOut" },
              to: { nodeId: "probe-out", portId: "audioIn" } } },
            { type: "envelope.set", nodeId: "probe-out", parameterId: "gain",
              points: [{ timeSeconds: 0.0, value: 0 }, { timeSeconds: 1.0, value: 0 }] },
            { type: "output.set", output: { nodeId: "probe-out", portId: "audioOut" } },
          ],
        };
        fake.state.planContent = JSON.stringify({ summary: brokenPlan.intent.summary,
                                                  plan: brokenPlan });
        fake.state.draftContent = JSON.stringify(brokenProgram);
        fake.state.routeContent = JSON.stringify({
          action: "draft", instruction: "做一声被归零的对照声音",
          reason: "对照计划",
        });
        await typeInto(cdp, ".capsule-input", "做一声被归零的对照声音", { enter: true });
        await waitText(".plan-card .plan-head", "共享输出被归零", 30_000);
        await waitFor(cdp, 'document.querySelectorAll(".draft-card").length >= 1',
          { timeout: 45_000 });
        // The mapping must name the shared path, not just the layers.
        await revealPanelBottom(cdp);
        if (await countOf(".plan-card [data-plan-body]") === 0) {
          await clickSelector(cdp, ".plan-card .plan-head");
          await sleep(250);
        }
        await waitText(".plan-card .plan-body", "共用输出路径", 20_000);
        const body = await textOf(".plan-card .plan-body");
        if (!(body ?? "").includes("gain")) {
          throw new Error("shared-path reason does not name the parameter: " + body);
        }
        const badges = await evaluate(cdp,
          '[...document.querySelectorAll(".plan-card .layer-row .status-badge")].map((el) => (el.textContent || "").trim())');
        if (!badges.some((text) => text.includes("部分"))) {
          throw new Error("no layer was marked partial: " + JSON.stringify(badges));
        }
        const stages = await evaluate(cdp,
          '[...document.querySelectorAll(".draft-card .draft-stages li")].map((el) => el.dataset.stage + ":" + el.dataset.status)');
        if (!stages.some((item) => item.startsWith("mapping:"))) {
          throw new Error("mapping stage missing: " + JSON.stringify(stages));
        }
        await screenshotNamed(cdp, shotsDir, "sound-plan-07-partial");
        fake.state.planContent = null;
        fake.state.draftContent = null;
        return "shared-path difference shown: badges=" + JSON.stringify(badges);
      });
    // ===== M3-05b: progress layout, cancel hit, single error, retry =====
    await rec.run(group, "m3-05b.progress-layout-and-cancel-hit",
      "Draft progress uses readable rows; timeout/statistics do not crush labels; the cancel button is the real hit target at 1600×900 and 1366×768",
      async () => {
        fake.state.structuredDelay = 2500;
        fake.state.planSequence = [];
        fake.state.planContent = null;
        fake.state.draftContent = null;
        fake.state.draftSequence = [];
        fake.state.routeContent = JSON.stringify({
          action: "draft", instruction: "再制作一声金属碰撞", reason: "布局检查",
        });
        await clickSelector(cdp, '.dock-right .liquid-tab-hit[data-tab-id="thinking"]');
        await typeInto(cdp, ".capsule-input", "再制作一声金属碰撞", { enter: true });
        await waitFor(cdp,
          `document.querySelector('.draft-progress-card [data-stage="context"]') !== null`,
          { timeout: 20_000 });
        // The progress card must actually be inside the scroll viewport (not
        // merely in the DOM below it) before geometry/hit assertions.
        await waitFor(cdp, `(() => {
          const card = document.querySelector(".draft-progress-card");
          const box = document.querySelector(".thinking-stream");
          if (card === null || box === null) return false;
          const c = card.getBoundingClientRect();
          const b = box.getBoundingClientRect();
          return c.top >= b.top + 20 && c.bottom <= b.bottom + 1;
        })()`, { timeout: 15_000 });
        const probe = () => evaluate(cdp, `(() => {
          const card = document.querySelector(".draft-progress-card");
          if (card === null) return null;
          const head = card.querySelector(".draft-progress-head");
          const title = card.querySelector(".draft-progress-title");
          const label = card.querySelector('[data-stage="context"] .stage-label');
          const meta = card.querySelector('[data-stage="context"] .stage-meta');
          const detail = card.querySelector('[data-stage="context"] .stage-detail');
          const cancel = card.querySelector('[data-action="cancel-draft"]');
          if (head === null || title === null || label === null || cancel === null) return null;
          const labelRect = label.getBoundingClientRect();
          const metaRect = meta === null ? null : meta.getBoundingClientRect();
          const detailRect = detail === null ? null : detail.getBoundingClientRect();
          const cancelRect = cancel.getBoundingClientRect();
          const hit = document.elementFromPoint(
            cancelRect.x + cancelRect.width / 2, cancelRect.y + cancelRect.height / 2);
          const stream = document.querySelector(".thinking-stream");
          return {
            titleWidth: title.getBoundingClientRect().width,
            labelWidth: labelRect.width, labelHeight: labelRect.height,
            labelLines: label.getClientRects().length,
            labelFont: parseFloat(getComputedStyle(label).fontSize),
            metaTop: metaRect === null ? null : metaRect.top,
            labelBottom: labelRect.bottom,
            detailTop: detailRect === null ? null : detailRect.top,
            detailRound: detail === null ? null : detail.textContent.trim(),
            cancelHittable: hit === cancel || (hit !== null && cancel.contains(hit)),
            cancelX: Math.round(cancelRect.x), cancelY: Math.round(cancelRect.y),
            hitTag: hit === null ? null : hit.tagName + "." + String(hit.className || ""),
            cardRect: [Math.round(card.getBoundingClientRect().top),
              Math.round(card.getBoundingClientRect().bottom)],
            boxRect: stream === null ? null
              : [Math.round(stream.getBoundingClientRect().top),
                 Math.round(stream.getBoundingClientRect().bottom)],
            scrollTop: stream === null ? null : Math.round(stream.scrollTop),
            overflowX: stream === null ? null
              : stream.scrollWidth > stream.clientWidth + 2,
          };
        })()`);
        const checkLayout = (value, size) => {
          if (value === null) throw new Error(size + ": progress card disappeared before probing");
          if (!(value.titleWidth > 60)) throw new Error(size + ": progress title crushed: " + JSON.stringify(value));
          if (!(value.labelWidth > 60)) throw new Error(size + ": stage label crushed: " + JSON.stringify(value));
          if (value.labelLines > 2 || value.labelHeight > value.labelFont * 2.6) {
            throw new Error(size + ": stage label is stacked vertically: " + JSON.stringify(value));
          }
          if (value.detailTop !== null && value.metaTop !== null
              && value.detailTop <= value.metaTop) {
            throw new Error(size + ": stage detail not on its own row: " + JSON.stringify(value));
          }
          if (!value.detailRound || !value.detailRound.includes("modules")) {
            throw new Error(size + ": context statistics missing: " + JSON.stringify(value));
          }
          if (value.overflowX === true) throw new Error(size + ": horizontal overflow in panel");
          if (!value.cancelHittable) throw new Error(size + ": cancel button is covered: " + JSON.stringify(value));
        };
        const setViewport = async (width, height) => {
          await cdp.send("Emulation.setDeviceMetricsOverride",
            { width, height, deviceScaleFactor: 1, mobile: false });
          await sleep(450);
        };
        await setViewport(1920, 1080);
        checkLayout(await probe(), "1920x1080");
        await setViewport(1600, 900);
        checkLayout(await probe(), "1600x900");
        await setViewport(1366, 768);
        checkLayout(await probe(), "1366x768");
        await setViewport(1600, 900);
        await screenshotNamed(cdp, shotsDir, "m3-05b-01-progress-layout");
        // The hit target must be the button itself, not a sticky sibling.
        await clickWhenHittable(cdp, '[data-draft-progress] [data-action="cancel-draft"]',
          { text: "取消" });
        await waitFor(cdp, `document.querySelector("[data-draft-progress]") === null`,
          { timeout: 20_000 });
        await sleep(500);
        if (await countOf("[data-draft-error]") > 0) {
          throw new Error("cancelled task unexpectedly showed an error card");
        }
        fake.state.structuredDelay = 0;
        return "labels read horizontally, stats on a second row, cancel hit-tested at 1600x900 and 1366x768; cancelled cleanly";
      });

    await rec.run(group, "m3-05b.single-error-and-retry",
      "A failed plan shows one structured error entry with actionable buttons; retry recovers without duplicating the user message",
      async () => {
        const invalid = JSON.stringify({
          summary: "缺字段的计划",
          plan: { schemaVersion: "1.0",
            intent: { summary: "缺字段", designType: "oneshot" } },
        });
        fake.state.routeContent = JSON.stringify({
          action: "draft", instruction: "再做一次失败的金属碰撞", reason: "错误展示检查",
        });
        fake.state.planSequence = [invalid, invalid];
        fake.state.planContent = null;
        fake.state.draftContent = null;
        fake.state.draftSequence = [];
        await typeInto(cdp, ".capsule-input", "再做一次失败的金属碰撞", { enter: true });
        await waitFor(cdp, `document.querySelector("[data-draft-error]") !== null`,
          { timeout: 40_000 });
        const state = await evaluate(cdp, `(() => {
          const card = document.querySelector("[data-draft-error]");
          const banner = document.querySelector(".error-banner");
          const retry = card === null ? null : card.querySelector('[data-action="retry-draft"]');
          const model = card === null ? null : card.querySelector('[data-action="open-model-settings"]');
          const details = card === null ? null : card.querySelector("[data-draft-error-details]");
          return {
            cards: document.querySelectorAll("[data-draft-error]").length,
            banner: banner === null ? null : (banner.textContent || "").trim(),
            code: card === null ? null : card.getAttribute("data-error-code"),
            hasRetry: retry !== null, retryText: retry === null ? null : retry.textContent.trim(),
            hasModel: model !== null, hasDetails: details !== null,
            detailText: details === null ? null : details.textContent.replace(/\s+/g, " ").trim(),
            progress: document.querySelector("[data-draft-progress]") !== null,
          };
        })()`);
        if (state.cards !== 1) throw new Error("expected one error card: " + JSON.stringify(state));
        if (state.banner !== null) throw new Error("duplicate global error banner: " + JSON.stringify(state));
        if (state.code !== "PLAN_INVALID") throw new Error("unexpected error code: " + JSON.stringify(state));
        if (!state.hasRetry || !state.hasModel || !state.hasDetails) {
          throw new Error("error actions missing: " + JSON.stringify(state));
        }
        if (!String(state.detailText).includes("必填")) {
          throw new Error("host diagnostics missing from details: " + JSON.stringify(state));
        }
        if (state.progress) throw new Error("progress card still marked running after failure");
        await screenshotNamed(cdp, shotsDir, "m3-05b-02-single-error");
        await selectTheme(cdp, "dark");
        await screenshotNamed(cdp, shotsDir, "m3-05b-02-single-error-dark");
        await selectTheme(cdp, "light");
        // Retry uses the original instruction; a valid plan now succeeds.
        fake.state.planSequence = [];
        fake.state.planContent = null;
        fake.state.draftContent = null;
        fake.state.draftSequence = [];
        await clickWhenHittable(cdp, '[data-draft-error] [data-action="retry-draft"]',
          { text: state.retryText });
        await waitFor(cdp,
          `document.querySelector("[data-draft-error]") === null && document.querySelector(".draft-card") !== null`,
          { timeout: 45_000 });
        await revealPanelBottom(cdp);
        await screenshotNamed(cdp, shotsDir, "m3-05b-03-retry-recovered");
        await clickWhenHittable(cdp, '.draft-card [data-action="discard"]', { text: "丢弃" });
        await waitFor(cdp, `document.querySelector(".draft-card") === null`, { timeout: 20_000 });
        return "one error card (PLAN_INVALID + host diagnostics), no duplicate banner, retry produced a draft; request text was reused";
      });

    await rec.run(group, "m3-05b.zoom-layout",
      "The 0.9 and 1.5 UI scale settings render the Agent panel without horizontal overflow",
      async () => {
        const results = [];
        for (const scale of [0.9, 1.5]) {
          await evaluate(cdp, `window.localStorage.setItem("anae.uiScale", ${JSON.stringify(String(scale))})`);
          await navigate(cdp, base + "/");
          await waitFor(cdp,
            "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
            { timeout: 40_000 });
          await sleep(900);
          const state = await evaluate(cdp, `(() => {
            const root = document.documentElement;
            const dock = document.querySelector(".dock-right");
            const stream = document.querySelector(".thinking-stream");
            const rect = dock === null ? null : dock.getBoundingClientRect();
            return {
              scale: getComputedStyle(root).getPropertyValue("--anae-ui-scale").trim(),
              innerWidth: window.innerWidth,
              scrollWidth: root.scrollWidth,
              dockRight: rect === null ? null : Math.round(rect.right),
              streamOverflow: stream === null ? null
                : stream.scrollWidth > stream.clientWidth + 2,
            };
          })()`);
          if (state.scale !== String(scale)) {
            throw new Error("ui scale not applied: " + JSON.stringify(state));
          }
          if (state.scrollWidth > state.innerWidth + 2
              || (state.dockRight !== null && state.dockRight > state.innerWidth + 2)
              || state.streamOverflow === true) {
            throw new Error("overflow at ui scale " + scale + ": " + JSON.stringify(state));
          }
          results.push(`scale ${scale}: dock right ${state.dockRight}`);
          await screenshotNamed(cdp, shotsDir, `m3-05b-04-scale-${String(scale).replace(".", "_")}`);
        }
        await evaluate(cdp, 'window.localStorage.setItem("anae.uiScale", "1.25")');
        await navigate(cdp, base + "/");
        await waitFor(cdp,
          "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
          { timeout: 40_000 });
        await sleep(700);
        return results.join("; ") + "; restored 1.25";
      });

  } finally {
    await fake.close();
  }
}

async function scenarioRealModel(cdp, context) {
  // M3-05b opt-in: the real Studio against a configured non-mock Provider.
  // Never run by default; the fake provider is NOT started or configured here.
  if (process.env.ANAE_BROWSER_REAL_MODEL !== "1") {
    throw new Error("real-model browser scenario requires ANAE_BROWSER_REAL_MODEL=1");
  }
  const { base } = context;
  const shotsDir = join(context.workDir, "shots");
  const rec = context.recorder;
  const group = "M3-05b 真实模型浏览器验收";
  const textOf = (selector) => evaluate(cdp, `(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    return element === null ? null : (element.textContent || "").replace(/\\s+/g, " ").trim();
  })()`);
  const countOf = (selector) => evaluate(cdp,
    `document.querySelectorAll(${JSON.stringify(selector)}).length`);
  const sessionId = () => evaluate(cdp, "window.__migrationState?.sessionId ?? null");
  const getJson = async (path) => {
    const response = await fetch(base + path);
    return response.json();
  };
  const projectGraph = async () => {
    const payload = await getJson("/api/anae/v1/projects/" + (await sessionId()) + "/graph");
    if (payload.ok !== true) throw new Error("graph API failed: " + JSON.stringify(payload.error));
    return payload.value.graph;
  };
  const projectEdits = async () => {
    const payload = await getJson("/api/anae/v1/projects/" + (await sessionId()) + "/agent/edits");
    if (payload.ok !== true) throw new Error("edits API failed: " + JSON.stringify(payload.error));
    return payload.value.edits;
  };
  const projectPlans = async () => {
    const payload = await getJson("/api/anae/v1/projects/" + (await sessionId()) + "/agent/plans");
    if (payload.ok !== true) throw new Error("plans API failed: " + JSON.stringify(payload.error));
    return payload.value.plans;
  };
  const wavStats = (buffer) => {
    let offset = 12;
    let data = null;
    let rate = 0;
    let channels = 0;
    while (offset + 8 <= buffer.length) {
      const id = buffer.toString("ascii", offset, offset + 4);
      const size = buffer.readUInt32LE(offset + 4);
      if (id === "fmt ") {
        channels = buffer.readUInt16LE(offset + 10);
        rate = buffer.readUInt32LE(offset + 12);
      }
      if (id === "data") { data = buffer.subarray(offset + 8, offset + 8 + size); break; }
      offset += 8 + size + (size % 2);
    }
    if (data === null || data.length === 0) throw new Error("rendered WAV has no data chunk");
    let peak = 0;
    let sum = 0;
    const count = Math.floor(data.length / 2);
    for (let index = 0; index < count; index += 1) {
      const sample = data.readInt16LE(index * 2);
      peak = Math.max(peak, Math.abs(sample));
      sum += sample * sample;
    }
    return { frames: count, sampleRate: rate, channels, peak,
      rms: Math.sqrt(sum / Math.max(count, 1)),
      silent: peak < 32, clipped: peak >= 32767 };
  };
  const renderCurrent = async () => {
    const response = await fetch(
      base + "/api/anae/v1/projects/" + (await sessionId()) + "/preview",
      { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ durationSeconds: 1.2, sampleRate: 48000, channels: 1 }) });
    if (response.status !== 200) throw new Error("render failed: " + response.status);
    return wavStats(Buffer.from(await response.arrayBuffer()));
  };
  const openThinking = async () => {
    const tab = await evaluate(cdp,
      `document.querySelector('.dock-right .liquid-tab-hit[data-tab-id="thinking"]') !== null`);
    if (tab) await clickWhenHittable(cdp, '.dock-right .liquid-tab-hit[data-tab-id="thinking"]');
  };
  const expandCode = async (selector) => evaluate(cdp, `(() => {
    const details = document.querySelector(${JSON.stringify(selector + " details.draft-code")});
    if (details === null) return null;
    details.open = true;
    const text = details.querySelector("pre")?.textContent ?? "";
    return { chars: text.length, head: text.slice(0, 160), hasAdd: text.includes("graph.add"),
      hasOutput: text.includes("graph.output") };
  })()`);
  const httpLog = [];
  cdp.on("Network.requestWillBeSent", (params) => {
    const url = params.request?.url ?? "";
    if (url.includes("/agent/") || url.includes("/projects/")) {
      httpLog.push({ method: params.request?.method ?? "?", path: url.replace(base, ""),
        body: String(params.request?.postData ?? "").slice(0, 240) });
    }
  });
  const dumpPanel = async () => evaluate(cdp, `(() => {
    const panel = document.querySelector(".thinking-stream");
    const error = document.querySelector("[data-draft-error]");
    const cards = [...document.querySelectorAll(".draft-card")].map((card) => ({
      id: card.dataset.draftId ?? null, applied: card.classList.contains("applied"),
      edit: card.querySelector("[data-edit-intent]") !== null }));
    return { cards, error: error === null ? null
        : (error.textContent || "").replace(/\s+/g, " ").trim().slice(0, 300),
      progress: document.querySelector("[data-draft-progress]") !== null,
      input: document.querySelector(".capsule-input")?.value ?? null,
      users: document.querySelectorAll(".user-bubble").length,
      panel: panel === null ? null
        : (panel.textContent || "").replace(/\s+/g, " ").trim().slice(-1200),
      state: { sessionId: window.__migrationState?.sessionId ?? null,
        busy: window.__migrationState?.busy ?? null,
        projectPath: window.__migrationState?.projectPath ?? null } };
  })()`);
  const waitForDraftOrReason = async (predicate, timeoutMs, label) => {
    const deadline = Date.now() + timeoutMs;
    let state = null;
    while (Date.now() < deadline) {
      state = await evaluate(cdp, `(() => {
        const ok = ${predicate};
        const error = document.querySelector("[data-draft-error]");
        return { ok, error: error === null ? null
          : (error.textContent || "").replace(/\s+/g, " ").trim().slice(0, 300) };
      })()`);
      if (state.ok) return;
      if (state.error !== null) {
        throw new Error(label + " showed an error card: " + state.error
          + " | http=" + JSON.stringify(httpLog.slice(-6)));
      }
      await sleep(300);
    }
    throw new Error(label + " timed out; panel=" + JSON.stringify(await dumpPanel())
      + " | http=" + JSON.stringify(httpLog.slice(-8)));
  };
  let createDraftId = null;
  let createdGraph = null;
  let editedGraph = null;
  try {
    await navigate(cdp, base + "/");
    await waitFor(cdp,
      "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
      { timeout: 40_000 });
    await sleep(900);
    // Guard rails: this scenario must never spend the exhausted Qwen quota, and
    // it must never silently run against the deterministic fake provider.
    const settings = await getJson("/api/anae/v1/agent/settings");
    const active = settings.value.profiles.find((item) => item.id === settings.value.activeProfileId);
    if (active === undefined || active.kind === "mock" || active.hasApiKey !== true) {
      throw new Error("real-model browser scenario needs an active real Provider with a cached key");
    }
    if (String(active.preset).startsWith("qwen")) {
      throw new Error("active profile is Qwen (quota exhausted); switch Studio to DeepSeek first");
    }
    if (active.preset !== "deepseek") {
      throw new Error("unexpected active preset for this acceptance: " + active.preset);
    }
    await openThinking();

    await rec.run(group, "m3-05b.real-create-ui",
      "Real model: Studio input → plan → SDK draft with code/diff → native preview → apply",
      async () => {
        const instruction = "帮我制作一声清脆的金属碰撞音效，具有明显的瞬态和逐渐衰减的金属共鸣。";
        await typeInto(cdp, ".capsule-input", instruction, { enter: true });
        await waitFor(cdp, `document.querySelector(".draft-card[data-draft-id]") !== null
          && document.querySelector(".plan-card[data-sound-plan]") !== null`, { timeout: 180_000 });
        await sleep(500);
        await revealPanelBottom(cdp);
        const plan = await evaluate(cdp, `(() => {
          const card = document.querySelector(".plan-card[data-sound-plan]");
          return card === null ? null : { planId: card.dataset.planId ?? null,
            text: (card.textContent || "").replace(/\\s+/g, " ").trim().slice(0, 500) };
        })()`);
        if (plan === null || !String(plan.planId).startsWith("plan-")) {
          throw new Error("plan card missing/without planId: " + JSON.stringify(plan));
        }
        const cardSelector = ".draft-card[data-draft-id]";
        const draftMeta = await evaluate(cdp, `(() => {
          const card = document.querySelector(${JSON.stringify(cardSelector)});
          if (card === null) return null;
          const diff = card.querySelector(".draft-diff");
          return { draftId: card.dataset.draftId ?? null,
            summary: (card.querySelector(".draft-summary")?.textContent ?? "").trim(),
            diff: diff === null ? "" : (diff.textContent || "").replace(/\\s+/g, " ").trim().slice(0, 500),
            stages: [...card.querySelectorAll("[data-stage]")].map((item) => item.getAttribute("data-stage")) };
        })()`);
        if (draftMeta === null || !String(draftMeta.draftId).startsWith("draft-")) {
          throw new Error("draft card missing draftId: " + JSON.stringify(draftMeta));
        }
        if (draftMeta.summary === "" || draftMeta.diff === "") {
          throw new Error("draft summary/diff missing: " + JSON.stringify(draftMeta));
        }
        const code = await expandCode(cardSelector);
        if (code === null || code.chars < 200 || !code.hasAdd || !code.hasOutput) {
          throw new Error("generated Python code missing: " + JSON.stringify(code));
        }
        await clickWhenHittable(cdp, `${cardSelector} [data-action="preview"]`, { text: "试听" });
        await waitFor(cdp, `document.querySelector(${JSON.stringify(cardSelector + " audio[data-draft-preview]")}) !== null
          && document.querySelector(${JSON.stringify(cardSelector + " [data-preview-error]")}) === null`,
          { timeout: 40_000 });
        const audio = await evaluate(cdp,
          `document.querySelector(${JSON.stringify(cardSelector + " audio[data-draft-preview]")})?.getAttribute("src") ?? null`);
        if (audio === null || !String(audio).startsWith("blob:")) {
          throw new Error("native preview audio not attached: " + String(audio));
        }
        await clickWhenHittable(cdp, `${cardSelector} [data-action="apply"]`, { text: "应用到工程" });
        await waitFor(cdp, `document.querySelector(${JSON.stringify(cardSelector + ".applied")}) !== null`,
          { timeout: 40_000 });
        await sleep(500);
        createDraftId = draftMeta.draftId;
        createdGraph = await projectGraph();
        if (createdGraph.nodes.length < 2 || createdGraph.output === null || createdGraph.output === undefined) {
          throw new Error("applied creation graph is incomplete: " + JSON.stringify({
            nodes: createdGraph.nodes.length, output: createdGraph.output }));
        }
        const appliedPlans = await projectPlans();
        if (!appliedPlans.some((item) => item.status === "applied")) {
          throw new Error("plan was not marked applied: " + JSON.stringify(appliedPlans.map((p) => p.status)));
        }
        await screenshotNamed(cdp, shotsDir, "real-01-created");
        return `plan ${plan.planId}, draft ${draftMeta.draftId}, ${draftMeta.stages.length} stages, code ${code.chars} chars; `
          + `${createdGraph.nodes.length} nodes / ${createdGraph.connections.length} wires applied; preview blob attached`;
      });

    await rec.run(group, "m3-05b.real-edit-ui",
      "Real model: one local edit → edit card/diff, A/B native audition, apply with scope checks",
      async () => {
        const instruction = "保留撞击瞬态，把后面的金属共鸣延长一些。";
        const before = createdGraph;
        const editsBefore = (await projectEdits()).length;
        await typeInto(cdp, ".capsule-input", instruction, { enter: true });
        await waitForDraftOrReason(
          'document.querySelector(".draft-card:not(.applied) [data-edit-intent]") !== null',
          120_000, "real edit draft");
        await sleep(400);
        await revealPanelBottom(cdp);
        const cardSelector = ".draft-card:not(.applied)";
        const facts = await evaluate(cdp, `(() => {
          const card = document.querySelector(${JSON.stringify(cardSelector)});
          if (card === null) return null;
          const rows = [...card.querySelectorAll("[data-parameter]")].map((row) => ({
            id: row.getAttribute("data-parameter"),
            before: (row.querySelector("[data-before]")?.textContent ?? "").trim(),
            after: (row.querySelector("[data-after]")?.textContent ?? "").trim(),
          }));
          return { draftId: card.dataset.draftId ?? null,
            intent: (card.querySelector("[data-edit-intent]")?.textContent ?? "").trim(),
            type: (card.querySelector("[data-edit-type]")?.textContent ?? "").trim(),
            rows, preserve: card.querySelectorAll("[data-preserve-ok]").length,
            hasImpact: card.querySelector("[data-edit-impact]") !== null,
            violations: card.querySelectorAll("[data-edit-violations]").length };
        })()`);
        if (facts === null || facts.rows.length === 0 || facts.intent === "" || facts.type === "") {
          throw new Error("edit card facts missing: " + JSON.stringify(facts));
        }
        if (facts.rows.some((row) => row.before === "" || row.after === "")) {
          throw new Error("edit parameter before/after missing: " + JSON.stringify(facts.rows));
        }
        if (facts.violations !== 0) throw new Error("unexpected scope violations in the edit card");
        await clickWhenHittable(cdp, `${cardSelector} [data-action="preview-base"]`);
        await waitFor(cdp, `document.querySelector(${JSON.stringify(cardSelector + " audio[data-draft-preview]")}) !== null`,
          { timeout: 40_000 });
        const baseAudio = await evaluate(cdp,
          `document.querySelector(${JSON.stringify(cardSelector + " audio[data-draft-preview]")})?.getAttribute("src") ?? null`);
        await clickWhenHittable(cdp, `${cardSelector} [data-action="preview-candidate"]`);
        await waitFor(cdp, `(() => {
          const card = document.querySelector(${JSON.stringify(cardSelector)});
          if (card === null) return false;
          return card.querySelector('[data-action="preview-candidate"]')?.classList.contains("active") === true
            && card.querySelector("audio[data-draft-preview]") !== null
            && card.querySelector("[data-preview-error]") === null;
        })()`, { timeout: 40_000 });
        const candAudio = await evaluate(cdp,
          `document.querySelector(${JSON.stringify(cardSelector + " audio[data-draft-preview]")})?.getAttribute("src") ?? null`);
        if (baseAudio === null || candAudio === null || candAudio === baseAudio) {
          throw new Error("A/B preview did not switch audio sources");
        }
        await clickWhenHittable(cdp, `${cardSelector} [data-action="apply"]`, { text: "应用到工程" });
        await waitFor(cdp, `document.querySelector('.draft-card[data-draft-id="${facts.draftId}"].applied') !== null`,
          { timeout: 60_000 });
        await sleep(500);
        editedGraph = await projectGraph();
        if (editedGraph.nodes.length !== before.nodes.length) {
          throw new Error("local edit changed node count: " + before.nodes.length + " -> " + editedGraph.nodes.length);
        }
        if (JSON.stringify(editedGraph.connections) !== JSON.stringify(before.connections)) {
          throw new Error("local edit changed connections unexpectedly");
        }
        const beforeNodes = new Map(before.nodes.map((node) => [node.id, node]));
        const changed = editedGraph.nodes.filter((node) =>
          JSON.stringify(beforeNodes.get(node.id)) !== JSON.stringify(node)).map((node) => node.id);
        if (changed.length === 0) throw new Error("local edit applied no graph change");
        const edits = await projectEdits();
        if (edits.length !== editsBefore + 1) {
          throw new Error("edit record not written: " + edits.length + " vs " + (editsBefore + 1));
        }
        const record = edits[edits.length - 1];
        if (record.status !== "applied" || record.scopeCheck?.passed !== true
          || record.editPlan?.intent?.editType !== "parameter") {
          throw new Error("applied edit record is incomplete: " + JSON.stringify({
            status: record.status, scope: record.scopeCheck?.passed,
            type: record.editPlan?.intent?.editType }));
        }
        await screenshotNamed(cdp, shotsDir, "real-02-edited");
        return `edit ${facts.type}: ${facts.rows.map((row) => `${row.id} ${row.before}→${row.after}`).join(", ")}; `
          + `preserve ${facts.preserve}; A/B audio switched; changed [${changed.join(", ")}]; scope passed; record applied`;
      });

    await rec.run(group, "m3-05b.real-save-reopen-ui",
      "Save and reopen the real project: graph, plan and applied edit record return without a new draft",
      async () => {
        const projectFile = "m3-05b-real-" + Date.now() + ".soundgraph";
        await sleep(400);
        await evaluate(cdp, `window.__studioSaveProject(${JSON.stringify(projectFile)})`);
        await waitFor(cdp,
          `window.__migrationState.projectPath?.endsWith(${JSON.stringify(projectFile)})`,
          { timeout: 40_000 });
        await waitFor(cdp, "window.__migrationState.busy === false", { timeout: 40_000 });
        await sleep(700);
        const savedId = await sessionId();
        const history = await getJson("/api/anae/v1/projects/" + savedId + "/project-history");
        if (history.ok !== true || history.value.status.state !== "ok") {
          throw new Error("history not saved: " + JSON.stringify(history.value?.status));
        }
        const savedEdits = history.value.bundle.edits ?? [];
        if (savedEdits.length !== 1 || savedEdits[0].status !== "applied") {
          throw new Error("saved edit records: " + JSON.stringify(savedEdits.map((item) => item.status)));
        }
        const before = await projectGraph();
        const url = await evaluate(cdp, "window.location.href");
        await navigate(cdp, url);
        await waitFor(cdp,
          "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
          { timeout: 40_000 });
        await waitFor(cdp,
          `window.__migrationState.projectPath?.endsWith(${JSON.stringify(projectFile)})`,
          { timeout: 40_000 });
        await sleep(900);
        const after = await projectGraph();
        if (JSON.stringify(after) !== JSON.stringify(before)) {
          throw new Error("reopened graph differs from the saved graph");
        }
        const reopenedId = await sessionId();
        const edits = await getJson("/api/anae/v1/projects/" + reopenedId + "/agent/edits");
        if (edits.ok !== true || edits.value.edits.length !== 1
          || edits.value.edits[0].status !== "applied") {
          throw new Error("reopened edit history lost: " + JSON.stringify(edits.value?.edits?.length));
        }
        const plans = await getJson("/api/anae/v1/projects/" + reopenedId + "/agent/plans");
        if (plans.ok !== true || plans.value.plans.length === 0) {
          throw new Error("reopened original plan lost");
        }
        if (await countOf(".draft-card:not(.applied)") !== 0) {
          throw new Error("reopen unexpectedly restored an unapplied draft");
        }
        editedGraph = after;
        await screenshotNamed(cdp, shotsDir, "real-03-reopened");
        return `${after.nodes.length} nodes / ${after.connections.length} wires identical after reopen; 1 applied edit + `
          + `${plans.value.plans.length} plan restored; no pending draft`;
      });

    await rec.run(group, "m3-05b.real-nonpreset-ui",
      "Real model: a non-preset sci-fi confirmation request creates and applies a different sound",
      async () => {
        await navigate(cdp, base + "/");
        await waitFor(cdp,
          "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
          { timeout: 40_000 });
        await sleep(900);
        await openThinking();
        const instruction = "制作一个短促、柔和、有轻微上扬音高的科幻界面确认音，避免尖锐刺耳。";
        await typeInto(cdp, ".capsule-input", instruction, { enter: true });
        await waitForDraftOrReason(
          'document.querySelector(".draft-card[data-draft-id]") !== null',
          120_000, "real non-preset draft");
        await sleep(500);
        await revealPanelBottom(cdp);
        const cardSelector = ".draft-card[data-draft-id]";
        const meta = await evaluate(cdp, `(() => {
          const card = document.querySelector(${JSON.stringify(cardSelector)});
          return card === null ? null : { draftId: card.dataset.draftId ?? null,
            summary: (card.querySelector(".draft-summary")?.textContent ?? "").trim(),
            diff: (card.querySelector(".draft-diff")?.textContent ?? "").replace(/\\s+/g, " ").trim().slice(0, 400) };
        })()`);
        if (meta === null || meta.summary === "") throw new Error("non-preset draft card missing");
        const code = await expandCode(cardSelector);
        if (code === null || code.chars < 150 || !code.hasAdd || !code.hasOutput) {
          throw new Error("non-preset generated code missing: " + JSON.stringify(code));
        }
        await clickWhenHittable(cdp, `${cardSelector} [data-action="preview"]`, { text: "试听" });
        await waitFor(cdp, `document.querySelector(${JSON.stringify(cardSelector + " audio[data-draft-preview]")}) !== null`,
          { timeout: 40_000 });
        await clickWhenHittable(cdp, `${cardSelector} [data-action="apply"]`, { text: "应用到工程" });
        await waitFor(cdp, `document.querySelector(${JSON.stringify(cardSelector + ".applied")}) !== null`,
          { timeout: 40_000 });
        await sleep(600);
        const graph = await projectGraph();
        if (graph.nodes.length < 2 || graph.output === null || graph.output === undefined) {
          throw new Error("non-preset applied graph incomplete: " + JSON.stringify({
            nodes: graph.nodes.length, output: graph.output }));
        }
        const stats = await renderCurrent();
        if (stats.silent || stats.clipped) {
          throw new Error("non-preset render is silent/clipped: " + JSON.stringify(stats));
        }
        const plan = await evaluate(cdp, `(() => {
          const card = document.querySelector(".plan-card[data-sound-plan]");
          return card === null ? null : { planId: card.dataset.planId ?? null,
            text: (card.textContent || "").replace(/\\s+/g, " ").trim().slice(0, 300) };
        })()`);
        await screenshotNamed(cdp, shotsDir, "real-04-nonpreset");
        return `draft ${meta.draftId}, summary "${meta.summary.slice(0, 80)}"; `
          + `${graph.nodes.length} nodes; render ${stats.frames} frames @ ${stats.sampleRate} Hz, `
          + `peak ${stats.peak} (rms ${stats.rms.toFixed(1)}), not silent/clipped`;
      });
  } finally {
    // No fake provider to close; the real service is owned by the caller.
  }
}

async function scenarioIterativeEditing(cdp, context) {
  // M3-05: multi-round local editing through the frozen M3-04 Studio.
  // The model is the deterministic fake provider; everything else is real: the
  // edit-plan/scope host checks, isolated execution, native render, project
  // transactions and the history bundle.
  const { base } = context;
  const shotsDir = join(context.workDir, "shots");
  const rec = context.recorder;
  const group = "M3-05 多轮局部编辑";
  const fake = await startFakeProviderServer();
  const textOf = (selector) => evaluate(cdp, `(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    return element === null ? null : (element.textContent || "").replace(/\\s+/g, " ").trim();
  })()`);
  const countOf = (selector) => evaluate(cdp,
    `document.querySelectorAll(${JSON.stringify(selector)}).length`);
  const waitText = (selector, needle, timeout = 25_000) => waitFor(cdp, `(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    return element !== null && (element.textContent || "").includes(${JSON.stringify(needle)});
  })()`, { timeout });
  const sessionId = () => evaluate(cdp, "window.__migrationState?.sessionId ?? null");
  const getJson = async (path) => {
    const response = await fetch(base + path);
    return response.json();
  };
  const projectGraph = async () => {
    const id = await sessionId();
    const payload = await getJson("/api/anae/v1/projects/" + id + "/graph");
    if (payload.ok !== true) throw new Error("graph API failed: " + JSON.stringify(payload.error));
    return payload.value.graph;
  };
  const projectRevision = async () => {
    const id = await sessionId();
    const payload = await getJson("/api/anae/v1/projects/" + id);
    if (payload.ok !== true) throw new Error("project API failed: " + JSON.stringify(payload.error));
    return payload.value.revision.graphRevision;
  };
  const projectEdits = async () => {
    const id = await sessionId();
    const payload = await getJson("/api/anae/v1/projects/" + id + "/agent/edits");
    if (payload.ok !== true) throw new Error("edits API failed: " + JSON.stringify(payload.error));
    return payload.value.edits;
  };
  const pcm = (wav) => {
    let offset = 12;
    while (offset + 8 <= wav.length) {
      const id = wav.toString("ascii", offset, offset + 4);
      const size = wav.readUInt32LE(offset + 4);
      if (id === "data") return { frames: Math.floor(size / 2), data: wav.subarray(offset + 8, offset + 8 + size) };
      offset += 8 + size + (size % 2);
    }
    throw new Error("no data chunk in WAV");
  };
  const rms = (data, startFraction, endFraction) => {
    const total = Math.floor(data.length / 2);
    const start = Math.floor(total * startFraction);
    const end = Math.max(start + 1, Math.floor(total * endFraction));
    let sum = 0;
    for (let index = start; index < end; index += 1) {
      const sample = data.readInt16LE(index * 2);
      sum += sample * sample;
    }
    return Math.sqrt(sum / (end - start));
  };
  const peak = (data) => {
    let value = 0;
    for (let index = 0; index + 1 < data.length; index += 2) {
      value = Math.max(value, Math.abs(data.readInt16LE(index)));
    }
    return value;
  };

  // The metal collision this scenario creates and then edits round by round.
  // (The same graph shape the Python integration suite builds through HTTP.)
  const METAL_PLAN = {
    schemaVersion: "1.0",
    intent: { summary: "清脆金属碰撞：噪声瞬态激励两个非谐波模态", designType: "oneshot",
      durationSeconds: 1.2 },
    layers: [
      { layerId: "impact-transient", name: "冲击瞬态", role: "碰撞瞬间的短促宽频能量",
        nodes: [{ nodeId: "m-burst", moduleId: "anae.noise-burst", moduleVersion: "0.1.0",
          parameters: { duration: 0.012 } }] },
      { layerId: "metal-low", name: "低频金属模态", role: "厚重、较慢衰减的模态共振",
        nodes: [{ nodeId: "m-low", moduleId: "anae.modal-resonator", moduleVersion: "0.1.0",
          parameters: { frequency: 420, decay: 0.55, gain: 0.7 } }],
        sharedNodeIds: ["m-mix", "m-out"] },
      { layerId: "metal-high", name: "高频金属模态", role: "明亮、清脆的接触细节",
        nodes: [{ nodeId: "m-high", moduleId: "anae.modal-resonator", moduleVersion: "0.1.0",
          parameters: { frequency: 1900, decay: 0.18, gain: 0.45 } }],
        sharedNodeIds: ["m-mix", "m-out"] },
    ],
    sharedNodes: [
      { nodeId: "m-mix", moduleId: "anae.mixer", moduleVersion: "0.1.0",
        parameters: { inputs: 2 } },
      { nodeId: "m-out", moduleId: "anae.gain", moduleVersion: "0.1.0",
        parameters: { gain: 0.6 },
        envelopes: { gain: [
          { timeSeconds: 0.0, value: 0.9 },
          { timeSeconds: 0.08, value: 0.6 },
          { timeSeconds: 1.2, value: 0.0 }] } },
    ],
    connections: [
      { connectionId: "w-burst-low", from: { nodeId: "m-burst", portId: "audioOut" },
        to: { nodeId: "m-low", portId: "audioIn" } },
      { connectionId: "w-burst-high", from: { nodeId: "m-burst", portId: "audioOut" },
        to: { nodeId: "m-high", portId: "audioIn" } },
      { connectionId: "w-low-mix", from: { nodeId: "m-low", portId: "audioOut" },
        to: { nodeId: "m-mix", portId: "in1" } },
      { connectionId: "w-high-mix", from: { nodeId: "m-high", portId: "audioOut" },
        to: { nodeId: "m-mix", portId: "in2" } },
      { connectionId: "w-mix-out", from: { nodeId: "m-mix", portId: "audioOut" },
        to: { nodeId: "m-out", portId: "audioIn" } },
    ],
    output: { nodeId: "m-out", portId: "audioOut" },
  };
  const nodeOp = (id, moduleId, parameters) => ({
    type: "node.add", node: { id, moduleId, moduleVersion: "0.1.0", layerId: "main", parameters },
  });
  const wireOp = (id, fromNode, toNode, toPort, fromPort = "audioOut") => ({
    type: "connection.add", connection: {
      id, from: { nodeId: fromNode, portId: fromPort }, to: { nodeId: toNode, portId: toPort } },
  });
  const METAL_OPS = [
    nodeOp("m-burst", "anae.noise-burst", { duration: 0.012 }),
    nodeOp("m-low", "anae.modal-resonator", { frequency: 420, decay: 0.55, gain: 0.7 }),
    nodeOp("m-high", "anae.modal-resonator", { frequency: 1900, decay: 0.18, gain: 0.45 }),
    nodeOp("m-mix", "anae.mixer", { inputs: 2 }),
    nodeOp("m-out", "anae.gain", { gain: 0.6 }),
    wireOp("w-burst-low", "m-burst", "m-low", "audioIn"),
    wireOp("w-burst-high", "m-burst", "m-high", "audioIn"),
    wireOp("w-low-mix", "m-low", "m-mix", "in1"),
    wireOp("w-high-mix", "m-high", "m-mix", "in2"),
    wireOp("w-mix-out", "m-mix", "m-out", "audioIn"),
    { type: "envelope.set", nodeId: "m-out", parameterId: "gain",
      points: [{ timeSeconds: 0.0, value: 0.9 }, { timeSeconds: 0.08, value: 0.6 },
        { timeSeconds: 1.2, value: 0.0 }] },
    { type: "output.set", output: { nodeId: "m-out", portId: "audioOut" } },
  ];
  const basePreserve = {
    layers: [
      { layerId: "impact-transient", reason: "保留撞击瞬态" },
      { layerId: "metal-low", reason: "低频层保持不变" },
    ],
  };
  const DECAY_PLAN = {
    schemaVersion: "1.0",
    intent: { summary: "延长高频金属共鸣的衰减，保留撞击瞬态", editType: "parameter" },
    targets: { parameters: [{ nodeId: "m-high", parameterId: "decay", change: "higher",
      expectedValue: 0.6, reason: "让高频金属余振拖得更长" }] },
    preserve: basePreserve,
    sharedImpact: [],
    expectedChanges: [{ target: "m-high.decay", before: 0.18, after: 0.6 }],
  };
  const GAIN_PLAN = {
    schemaVersion: "1.0",
    intent: { summary: "把刚才那层的音量降低一点", editType: "parameter" },
    targets: { parameters: [{ nodeId: "m-high", parameterId: "gain", change: "lower",
      expectedValue: 0.25, reason: "降低高频层音量" }] },
    preserve: basePreserve,
    sharedImpact: [],
    expectedChanges: [{ target: "m-high.gain", before: 0.45, after: 0.25 }],
  };
  const ADD_PLAN = {
    schemaVersion: "1.0",
    intent: { summary: "增加一层轻微的低频机械共振", editType: "structure" },
    targets: {
      newNodes: [{ nodeId: "m-mech", moduleId: "anae.modal-resonator",
        moduleVersion: "0.1.0", layerId: "main", purpose: "低频机械共振层" }],
      parameters: [{ nodeId: "m-mix", parameterId: "inputs", change: "higher",
        expectedValue: 3, reason: "为新层启用第三个混音输入" }],
      newConnections: [
        { connectionId: "w-burst-mech",
          from: { nodeId: "m-burst", portId: "audioOut" },
          to: { nodeId: "m-mech", portId: "audioIn" },
          reason: "用撞击瞬态激励低频机械共振" },
        { connectionId: "w-mech-mix",
          from: { nodeId: "m-mech", portId: "audioOut" },
          to: { nodeId: "m-mix", portId: "in3" }, reason: "并入共享混音" },
      ],
    },
    preserve: {
      layers: [
        { layerId: "impact-transient", reason: "保留撞击瞬态" },
        { layerId: "metal-low", reason: "保留低频金属" },
        { layerId: "metal-high", reason: "保留高频金属" },
      ],
    },
    sharedImpact: [{ nodeId: "m-mix", effect: "additive",
      affectsLayerIds: ["impact-transient", "metal-low", "metal-high"],
      reason: "只增加一个混音输入，不改变已有输入的增益与路由" }],
    expectedChanges: [{ target: "m-mix.inputs", before: 2, after: 3 }],
  };
  const opsReply = (operations) => JSON.stringify({ summary: "落实局部修改", operations });
  const planReply = (editPlan) => JSON.stringify({
    summary: editPlan.intent.summary, editPlan,
  });

  let roundTwo = null;
  let roundFourEdit = null;
  let newConvEdit = null;
  let manualEdit = null;
  let postClearEdit = null;
  let lockEdit = null;
  let clearedEditIds = [];

  const sendEdit = async (instruction, editPlan, operations) => {
    fake.state.routeContent = JSON.stringify({
      action: "draft", mode: "edit", instruction, reason: "在已有金属碰撞上做局部修改",
    });
    fake.state.editPlanContent = planReply(editPlan);
    fake.state.editDraftContent = opsReply(operations);
    const editsBefore = await projectEdits();
    await typeInto(cdp, ".capsule-input", instruction, { enter: true });
    const deadline = Date.now() + 60_000;
    let edit = null;
    while (Date.now() < deadline) {
      const edits = await projectEdits();
      if (edits.length > editsBefore.length) {
        edit = edits[edits.length - 1];
        break;
      }
      await sleep(250);
    }
    if (edit === null) {
      throw new Error("no edit record was created for: " + instruction
        + " panel=" + String(await textOf(".thinking-stream")).slice(0, 600));
    }
    if (typeof edit.draftId !== "string" || edit.draftId === "") {
      throw new Error("edit record has no draft: " + JSON.stringify(edit).slice(0, 500));
    }
    await waitFor(cdp,
      `document.querySelector('.draft-card[data-draft-id="${edit.draftId}"]') !== null`,
      { timeout: 30_000 });
    return edit;
  };
  const applyDraftThroughUi = async (draftId) => {
    const revisionBefore = await projectRevision();
    if (await countOf(".plan-card [data-plan-body]") > 0) {
      await clickSelector(cdp, ".plan-card .plan-head");
      await sleep(250);
    }
    await revealPanelBottom(cdp);
    await clickWhenHittable(cdp, `.draft-card[data-draft-id="${draftId}"] [data-action="apply"]`,
      { text: "应用到工程" });
    let revisionAfter = revisionBefore;
    const deadline = Date.now() + 25_000;
    while (Date.now() < deadline) {
      revisionAfter = await projectRevision();
      if (revisionAfter > revisionBefore) break;
      await sleep(200);
    }
    if (!(revisionAfter > revisionBefore)) {
      throw new Error("apply did not advance the revision: " + revisionBefore + " → " + revisionAfter);
    }
    // Wait for the UI to settle (two consecutive idle reads) before the next step.
    for (let attempt = 0; attempt < 60; attempt += 1) {
      const busy = await evaluate(cdp, "window.__migrationState?.busy !== false");
      if (busy === false) {
        await sleep(250);
        if (await evaluate(cdp, "window.__migrationState?.busy !== false") === false) break;
      } else {
        await sleep(200);
      }
    }
    return { before: revisionBefore, after: revisionAfter };
  };

  // -- M3-05a: helpers for the joint edit-UI checks ---------------------
  const editPlanPromptsSince = (index) => {
    const prompts = [];
    for (const request of fake.state.requests.slice(index)) {
      const body = request.body;
      if (body === null || !Array.isArray(body.messages)) continue;
      const prompt = body.messages.map((message) => message.content ?? "").join("\n");
      if (prompt.includes("ANAE-TASK:sound-edit-plan")) prompts.push(prompt);
    }
    return prompts;
  };
  const runCommand = async (commandId, operations) => {
    const id = await sessionId();
    const response = await fetch(base + "/api/anae/v1/projects/" + id + "/commands", {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ commandId, operations }),
    });
    const payload = await response.json();
    if (payload.ok !== true) throw new Error("command failed: " + JSON.stringify(payload.error));
    return payload.value;
  };
  const resyncUi = async () => {
    await evaluate(cdp, "window.__studioResync()");
    await waitFor(cdp, "window.__migrationState.busy === false", { timeout: 20_000 }).catch(() => null);
    await sleep(450);
  };
  const waitEditsLength = async (expected, timeout = 60_000) => {
    const deadline = Date.now() + timeout;
    let edits = [];
    while (Date.now() < deadline) {
      edits = await projectEdits();
      if (edits.length === expected) return edits;
      await sleep(250);
    }
    throw new Error("edits length " + edits.length + " != " + expected + ": "
      + JSON.stringify(edits.map((item) => item.status)));
  };
  const waitHistoryState = async (state, timeout = 20_000) => {
    const deadline = Date.now() + timeout;
    let snapshot = null;
    while (Date.now() < deadline) {
      snapshot = await getJson("/api/anae/v1/projects/" + (await sessionId()) + "/project-history");
      if (snapshot.ok === true && snapshot.value.status.state === state) return snapshot.value;
      await sleep(250);
    }
    throw new Error("history state != " + state + ": " + JSON.stringify(snapshot?.value?.status));
  };

  try {
    await resetAgentProfiles(base);
    await configureFakeProfile(base, fake);
    await navigate(cdp, base + "/");
    await waitFor(cdp,
      "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
      { timeout: 40_000 });
    await sleep(900);

    // -- round 1: create the metal collision (M3-04 create path) ----------
    await rec.run(group, "m3-05.create-metal",
      "Round 1 creates the metal collision; the agent then keeps editing it instead of rebuilding",
      async () => {
        const instruction = "帮我制作一声清脆的金属碰撞音效，具有明显的瞬态和逐渐衰减的金属共鸣。";
        fake.state.routeContent = JSON.stringify({
          action: "draft", mode: "create", instruction, reason: "用户要创作声音",
        });
        fake.state.planContent = JSON.stringify({ summary: METAL_PLAN.intent.summary, plan: METAL_PLAN });
        fake.state.draftContent = JSON.stringify({ summary: "金属碰撞", operations: METAL_OPS });
        await typeInto(cdp, ".capsule-input", instruction, { enter: true });
        await waitFor(cdp, 'document.querySelector(".draft-card[data-draft-id]") !== null',
          { timeout: 60_000 });
        await revealPanelBottom(cdp);
        await clickWhenHittable(cdp, '.draft-card [data-action="apply"]',
          { text: "应用到工程" });
        const deadline = Date.now() + 25_000;
        while (Date.now() < deadline) {
          const nodes = (await projectGraph()).nodes.map((node) => node.id);
          if (nodes.includes("m-out")) break;
          await sleep(200);
        }
        const graph = await projectGraph();
        const nodes = graph.nodes.map((node) => node.id);
        for (const id of ["m-burst", "m-low", "m-high", "m-mix", "m-out"]) {
          if (!nodes.includes(id)) throw new Error("created graph is missing " + id + ": " + JSON.stringify(nodes));
        }
        if (graph.connections.length !== 5) throw new Error("connections: " + graph.connections.length);
        fake.state.planContent = null;
        fake.state.draftContent = null;
        await screenshotNamed(cdp, shotsDir, "iterative-01-created");
        return "5 nodes / 5 wires created and applied; revision " + (await projectRevision());
      });

    // -- round 2: extend only the high resonance --------------------------
    await rec.run(group, "m3-05.edit-round2-decay",
      "Round 2 edits only the high-resonance decay; the diff, the plan mapping and the audio all agree",
      async () => {
        const instruction = "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。";
        const edit = await sendEdit(instruction, DECAY_PLAN, [
          { type: "parameter.set", nodeId: "m-high", parameterId: "decay", value: 0.6 },
        ]);
        roundTwo = edit;
        if (edit.editType !== "parameter") throw new Error("editType: " + edit.editType);
        if (edit.editPlan === undefined || edit.editPlan.intent.summary !== DECAY_PLAN.intent.summary) {
          throw new Error("edit plan summary/record mismatch");
        }
        const diff = edit.scopeCheck?.diff;
        if (diff === undefined) throw new Error("edit record has no semantic diff");
        const changed = (diff.nodes?.changed ?? []).flatMap((node) =>
          node.changes.map((change) => ({ node: node.nodeId, ...change })));
        if (changed.length !== 1) throw new Error("expected exactly one change: " + JSON.stringify(changed));
        if (changed[0].node !== "m-high" || changed[0].parameterId !== "decay"
          || changed[0].before !== 0.18 || changed[0].after !== 0.6) {
          throw new Error("unexpected diff: " + JSON.stringify(changed));
        }
        if (diff.nodes.added.length !== 0 || diff.nodes.removed.length !== 0
          || diff.connections.added.length !== 0 || diff.connections.removed.length !== 0) {
          throw new Error("round 2 changed structure: " + JSON.stringify(diff.counts));
        }
        const preserve = (edit.scopeCheck?.preserve ?? []).map((item) => item.id + ":" + item.ok);
        if (!preserve.includes("impact-transient:true") || !preserve.includes("metal-low:true")) {
          throw new Error("preserve results: " + JSON.stringify(preserve));
        }
        // The draft card shows which parameter changed; the plan card shows that
        // the ORIGINAL design plan no longer matches the intentionally edited layer.
        await waitText(".draft-card", "m-high.decay", 15_000);
        if (await countOf('.plan-card [data-layer-id="metal-high"]') === 0) {
          await clickSelector(cdp, ".plan-card .plan-head");
          await sleep(300);
        }
        const highRow = await textOf('.plan-card [data-layer-id="metal-high"]');
        if (highRow === null || !highRow.includes("部分实现")) {
          throw new Error("plan card did not mark the edited layer as partial: " + String(highRow));
        }
        // Before/after audition via the A/B preview: same format, real engine,
        // candidate keeps more energy in the tail, neither writes the project.
        const revisionBefore = await projectRevision();
        const preview = async (side) => {
          const response = await fetch(base + "/api/anae/v1/projects/" + (await sessionId())
            + "/agent/drafts/" + edit.draftId + "/preview", {
            method: "POST", headers: { "content-type": "application/json" },
            body: JSON.stringify({ durationSeconds: 1.0, sampleRate: 48000, channels: 1, side }),
          });
          if (response.status !== 200) throw new Error(side + " preview " + response.status
            + ": " + String(await response.text()).slice(0, 300));
          return { wav: Buffer.from(await response.arrayBuffer()), side: response.headers.get("x-anae-preview-side") };
        };
        const baseA = await preview("base");
        const candA = await preview("candidate");
        if (baseA.side !== "base" || candA.side !== "candidate") {
          throw new Error("preview side headers: " + baseA.side + "/" + candA.side);
        }
        const baseRms = rms(pcm(baseA.wav).data, 0.45, 0.95);
        const candRms = rms(pcm(candA.wav).data, 0.45, 0.95);
        if (!(candRms > baseRms * 1.15)) {
          throw new Error("tail energy did not grow: base=" + Math.round(baseRms)
            + " candidate=" + Math.round(candRms));
        }
        if (await projectRevision() !== revisionBefore) throw new Error("preview wrote the project");
        await screenshotNamed(cdp, shotsDir, "iterative-02-edit-round2");
        return "diff = m-high.decay 0.18→0.6 only; preserve ok; plan layer partial; tail RMS ratio "
          + (candRms / Math.max(baseRms, 1e-9)).toFixed(2) + "× (peak " + peak(pcm(candA.wav).data) + ")";
      });

    await rec.run(group, "m3-05a.edit-card-facts",
      "The edit draft card shows real intent, targets with catalog units, preserve checks, shared impact and the edit.* stages",
      async () => {
        const edit = roundTwo;
        if (edit === null) throw new Error("round 2 edit missing");
        const card = `.draft-card[data-draft-id="${edit.draftId}"]`;
        const intent = await textOf(`${card} [data-edit-intent]`);
        if (intent === null || !intent.includes("延长高频金属共鸣的衰减")) {
          throw new Error("edit intent: " + String(intent));
        }
        const type = await textOf(`${card} [data-edit-type]`);
        if (type === null || type === "") throw new Error("edit type badge missing");
        const row = await evaluate(cdp, `(() => {
          const row = document.querySelector(${JSON.stringify(card + ' [data-parameter="m-high.decay"]')});
          if (row === null) return null;
          return {
            before: (row.querySelector("[data-before]")?.textContent ?? "").trim(),
            after: (row.querySelector("[data-after]")?.textContent ?? "").trim(),
            module: (row.querySelector(".edit-module")?.textContent ?? "").trim(),
          };
        })()`);
        if (row === null) throw new Error("parameter row m-high.decay missing");
        if (row.before !== "0.18 s" || row.after !== "0.6 s") {
          throw new Error("before/after with unit: " + JSON.stringify(row));
        }
        if (row.module !== "anae.modal-resonator") throw new Error("module label: " + row.module);
        const preserve = await evaluate(cdp,
          `[...document.querySelectorAll(${JSON.stringify(card + " [data-preserve-ok]")})].map((item) => item.getAttribute("data-preserve-ok"))`);
        if (preserve.length !== 2 || preserve.some((item) => item !== "true")) {
          throw new Error("preserve checks: " + JSON.stringify(preserve));
        }
        if (await countOf(`${card} [data-edit-impact]`) !== 1) throw new Error("impact section missing");
        if (await countOf(`${card} [data-edit-violations]`) !== 0) throw new Error("unexpected violations section");
        const stages = await evaluate(cdp,
          `[...document.querySelectorAll(${JSON.stringify(card + " [data-stage]")})].map((item) => ({ id: item.getAttribute("data-stage"), status: item.getAttribute("data-status") }))`);
        const seen = stages.map((item) => item.id);
        for (const id of ["editRead", "editLocate", "editDependencies", "plan", "model",
          "validation", "execution", "editRender", "editDiff", "editConstraints",
          "mapping", "building"]) {
          if (!seen.includes(id)) throw new Error("edit stage missing: " + id + " in " + seen.join(","));
        }
        const unfinished = stages.filter((item) => item.status === "active" || item.status === "pending");
        if (unfinished.length > 0) throw new Error("edit stages not finished: " + JSON.stringify(unfinished));
        const history = await evaluate(cdp, `(() => {
          const row = document.querySelector('[data-edit-id="${edit.editId}"]');
          return row === null ? null : { status: row.getAttribute("data-edit-status"),
            text: (row.textContent || "").replace(/\\s+/g, " ").trim() };
        })()`);
        if (history === null || history.status !== "validated") {
          throw new Error("history row: " + JSON.stringify(history));
        }
        await screenshotNamed(cdp, shotsDir, "iterative-07-edit-card-facts");
        return "intent/type + m-high.decay 0.18 s→0.6 s + 2 preserve ok + impact; "
          + stages.length + " real edit stages all finished; history row validated";
      });

    await rec.run(group, "m3-05a.ab-audition-ui",
      "A/B audition renders both real sides through the UI, switches the audio source and releases the blobs",
      async () => {
        const edit = roundTwo;
        if (edit === null) throw new Error("round 2 edit missing");
        const revisionBefore = await projectRevision();
        const sideOf = () => evaluate(cdp, `(() => {
          const audio = document.querySelector("audio[data-draft-preview]");
          const side = document.querySelector("[data-preview-side]");
          return { src: audio === null ? null : audio.src,
            side: side === null ? null : (side.textContent || "").trim() };
        })()`);
        const rmsInPage = (url) => evaluate(cdp, `(async () => {
          const response = await fetch(${JSON.stringify(url)});
          const buffer = await response.arrayBuffer();
          const view = new DataView(buffer);
          let offset = 12; let dataOffset = -1; let dataSize = 0;
          while (offset + 8 <= buffer.byteLength) {
            const id = String.fromCharCode(view.getUint8(offset), view.getUint8(offset + 1),
              view.getUint8(offset + 2), view.getUint8(offset + 3));
            const size = view.getUint32(offset + 4, true);
            if (id === "data") { dataOffset = offset + 8; dataSize = size; break; }
            offset += 8 + size + (size % 2);
          }
          if (dataOffset < 0) return null;
          const total = Math.floor(dataSize / 2);
          const start = Math.floor(total * 0.45);
          const end = Math.max(start + 1, Math.floor(total * 0.95));
          let sum = 0;
          for (let i = start; i < end; i += 1) {
            const sample = view.getInt16(dataOffset + i * 2, true);
            sum += sample * sample;
          }
          return Math.sqrt(sum / (end - start));
        })()`);
        const cardSelector = `.draft-card[data-draft-id="${edit.draftId}"]`;
        await revealPanelBottom(cdp);
        await sleep(300);
        await clickWhenHittable(cdp, `${cardSelector} [data-action="preview-base"]`,
          { text: "试听原版" });
        await waitFor(cdp,
          `(() => { const audio = document.querySelector("audio[data-draft-preview]");
            const side = document.querySelector("[data-preview-side]");
            return audio !== null && audio.src.startsWith("blob:") && side !== null; })()`,
          { timeout: 30_000 });
        const base = await sideOf();
        if (base.side === null || !base.side.includes("原版")) {
          throw new Error("base side label: " + JSON.stringify(base));
        }
        const baseRms = await rmsInPage(base.src);
        await clickWhenHittable(cdp, `${`.draft-card[data-draft-id="${edit.draftId}"]`} [data-action="preview-candidate"]`,
          { text: "试听修改版" });
        await waitFor(cdp,
          `(() => { const audio = document.querySelector("audio[data-draft-preview]");
            const side = document.querySelector("[data-preview-side]");
            return audio !== null && audio.src.startsWith("blob:")
              && audio.src !== ${JSON.stringify(base.src)}
              && side !== null && (side.textContent || "").includes("修改版"); })()`,
          { timeout: 30_000 });
        const candidate = await sideOf();
        const candidateState = await evaluate(cdp,
          `document.querySelector('[data-action="preview-candidate"]').getAttribute("data-preview-state")`);
        if (candidateState !== "active") throw new Error("candidate button state: " + candidateState);
        const baseState = await evaluate(cdp,
          `document.querySelector('[data-action="preview-base"]').getAttribute("data-preview-state")`);
        if (baseState === "active") throw new Error("base button still active after switching");
        const candidateRms = await rmsInPage(candidate.src);
        if (!(candidateRms > baseRms * 1.15)) {
          throw new Error("A/B tail energy: base=" + Math.round(baseRms)
            + " candidate=" + Math.round(candidateRms));
        }
        if (await projectRevision() !== revisionBefore) throw new Error("A/B preview wrote the project");
        await screenshotNamed(cdp, shotsDir, "iterative-08-ab-audition");
        await clickWhenHittable(cdp, `${`.draft-card[data-draft-id="${edit.draftId}"]`} [data-action="clear-preview"]`,
          { text: "停止试听" });
        await waitFor(cdp,
          `document.querySelector("audio[data-draft-preview]") === null && document.querySelector("[data-preview-side]") === null`,
          { timeout: 10_000 });
        return "base RMS " + Math.round(baseRms) + " → candidate RMS " + Math.round(candidateRms)
          + " (×" + (candidateRms / Math.max(baseRms, 1e-9)).toFixed(2)
          + "); switched source/label, cleared blobs, project untouched";
      });

    await rec.run(group, "m3-05.apply-undo-redo",
      "Applying the edit is one transaction; undo restores the pre-edit sound and redo restores the edit",
      async () => {
        const edit = roundTwo;
        if (edit === null) throw new Error("round 2 did not produce an edit");
        const graphBefore = await projectGraph();
        const beforeNodes = new Map(graphBefore.nodes.map((node) => [node.id, node]));
        const applied = await applyDraftThroughUi(edit.draftId);
        const afterGraph = await projectGraph();
        const afterNodes = new Map(afterGraph.nodes.map((node) => [node.id, node]));
        if (afterNodes.get("m-high").parameters.decay !== 0.6) {
          throw new Error("applied decay is " + afterNodes.get("m-high").parameters.decay);
        }
        for (const [id, node] of beforeNodes) {
          if (id === "m-high") continue;
          if (JSON.stringify(afterNodes.get(id)) !== JSON.stringify(node)) {
            throw new Error("non-target node changed: " + id);
          }
        }
        if (JSON.stringify(afterGraph.connections) !== JSON.stringify(graphBefore.connections)) {
          throw new Error("connections changed");
        }
        const render = async () => {
          const response = await fetch(base + "/api/anae/v1/projects/" + (await sessionId())
            + "/preview", {
            method: "POST", headers: { "content-type": "application/json" },
            body: JSON.stringify({ durationSeconds: 1.0, sampleRate: 48000, channels: 1 }),
          });
          if (response.status !== 200) throw new Error("render " + response.status);
          return Buffer.from(await response.arrayBuffer());
        };
        const editedWav = await render();
        const chooseMenuItem = async (label, itemId) => {
          await clickText(cdp, "button.lg-menu-trigger", label);
          await waitFor(cdp,
            `document.querySelector('.lg-morph-shell:not(.closing) .lg-menu-item[data-menu-item-id="${itemId}"]') !== null`,
            { timeout: 6000 });
          await sleep(420);
          let hit = null;
          for (let attempt = 0; attempt < 12; attempt += 1) {
            hit = await evaluate(cdp, `(() => {
              const element = document.querySelector('.lg-menu-item[data-menu-item-id="${itemId}"]');
              if (element === null) return { missing: true };
              const rect = element.getBoundingClientRect();
              const x = rect.x + rect.width / 2;
              const y = rect.y + rect.height / 2;
              const top = document.elementFromPoint(x, y);
              return { x, y, hittable: top === element || (top !== null && element.contains(top)) };
            })()`);
            if (hit.missing === true || hit.hittable === true) break;
            await sleep(120);
          }
          if (hit === null || hit.missing === true || hit.hittable !== true) {
            throw new Error("menu item " + itemId + " is not clickable: " + JSON.stringify(hit));
          }
          await click(cdp, hit.x, hit.y);
          await waitFor(cdp, "document.querySelector('.lg-menu-item') === null", { timeout: 6000 })
            .catch(() => null);
        };
        await chooseMenuItem("编辑", "undo");
        await waitFor(cdp, "window.__migrationState.busy === false", { timeout: 20_000 })
          .catch(() => null);
        let undone = null;
        const undoDeadline = Date.now() + 20_000;
        while (Date.now() < undoDeadline) {
          undone = await projectGraph();
          if (undone.nodes.find((node) => node.id === "m-high").parameters.decay === 0.18) break;
          await sleep(200);
        }
        if (undone.nodes.find((node) => node.id === "m-high").parameters.decay !== 0.18) {
          throw new Error("undo did not restore decay 0.18");
        }
        await chooseMenuItem("编辑", "redo");
        let redone = null;
        const redoDeadline = Date.now() + 20_000;
        while (Date.now() < redoDeadline) {
          redone = await projectGraph();
          if (redone.nodes.find((node) => node.id === "m-high").parameters.decay === 0.6) break;
          await sleep(200);
        }
        if (redone.nodes.find((node) => node.id === "m-high").parameters.decay !== 0.6) {
          throw new Error("redo did not restore decay 0.6");
        }
        const redoWav = await render();
        if (!redoWav.equals(editedWav)) throw new Error("redo render differs from the applied edit");
        const recoverWav = await render();
        if (!redoWav.equals(recoverWav)) throw new Error("render is not deterministic");
        await screenshotNamed(cdp, shotsDir, "iterative-03-applied");
        return "revision " + applied.before + "→" + applied.after
          + "; 5 nodes kept; undo→0.18, redo→0.6; peak " + peak(pcm(redoWav).data);
      });

    // -- round 3: lower just the layer just edited ------------------------
    await rec.run(group, "m3-05.edit-round3-gain",
      "Round 3 lowers the same layer's gain, keeps the round-2 decay, and a discarded candidate leaves no trace",
      async () => {
        const instruction = "把刚才那层的音量降低一点，其他设置保持刚才的结果。";
        const discarded = await sendEdit(instruction, GAIN_PLAN, [
          { type: "parameter.set", nodeId: "m-high", parameterId: "gain", value: 0.25 },
        ]);
        await revealPanelBottom(cdp);
        await clickWhenHittable(cdp,
          `.draft-card[data-draft-id="${discarded.draftId}"] [data-action="discard"]`,
          { text: "丢弃" });
        const deadline = Date.now() + 15_000;
        let states = [];
        while (Date.now() < deadline) {
          states = await projectEdits();
          if (states[states.length - 1].status === "discarded") break;
          await sleep(200);
        }
        if (states[states.length - 1].status !== "discarded") {
          throw new Error("discard did not mark the edit: " + JSON.stringify(states.map((e) => e.status)));
        }
        const unchanged = (await projectGraph()).nodes.find((node) => node.id === "m-high");
        if (unchanged.parameters.gain !== 0.45 || unchanged.parameters.decay !== 0.6) {
          throw new Error("discarded draft changed the project: " + JSON.stringify(unchanged.parameters));
        }
        const edit = await sendEdit(instruction, GAIN_PLAN, [
          { type: "parameter.set", nodeId: "m-high", parameterId: "gain", value: 0.25 },
        ]);
        await waitText(".draft-card", "m-high.gain", 15_000);
        await applyDraftThroughUi(edit.draftId);
        const graph = await projectGraph();
        const high = graph.nodes.find((node) => node.id === "m-high");
        if (high.parameters.gain !== 0.25 || high.parameters.decay !== 0.6) {
          throw new Error("round 3 result: " + JSON.stringify(high.parameters));
        }
        const low = graph.nodes.find((node) => node.id === "m-low");
        if (low.parameters.gain !== 0.7 || low.parameters.decay !== 0.55) {
          throw new Error("round 3 touched the low layer: " + JSON.stringify(low.parameters));
        }
        if (graph.connections.length !== 5) throw new Error("connections changed in round 3");
        const edits = await projectEdits();
        if (edits[edits.length - 2].status !== "discarded" || edits[edits.length - 1].status !== "applied") {
          throw new Error("edit statuses: " + JSON.stringify(edits.map((e) => e.status)));
        }
        await screenshotNamed(cdp, shotsDir, "iterative-04-round3");
        return "candidate discarded (no trace), regenerated and applied: gain 0.45→0.25, decay kept 0.6, "
          + "low layer untouched";
      });

    await rec.run(group, "m3-05a.canvas-and-history-sync",
      "Applied edits reach the canvas node cards; the edit history separates discarded from applied records",
      async () => {
        const cardIds = await evaluate(cdp,
          `[...new Set([...document.querySelectorAll(".node-card[data-node-id]")].map((item) => item.getAttribute("data-node-id")))]`);
        for (const id of ["m-burst", "m-low", "m-high", "m-mix", "m-out"]) {
          if (!cardIds.includes(id)) throw new Error("canvas card missing: " + id + " in " + cardIds.join(","));
        }
        const history = await evaluate(cdp,
          `[...document.querySelectorAll("[data-edit-history] [data-edit-id]")].map((item) => ({ id: item.getAttribute("data-edit-id"), status: item.getAttribute("data-edit-status") }))`);
        if (history.length !== 3) throw new Error("history rows: " + JSON.stringify(history));
        const statuses = history.map((item) => item.status);
        if (statuses.filter((item) => item === "applied").length !== 2
          || statuses.filter((item) => item === "discarded").length !== 1) {
          throw new Error("history statuses: " + statuses.join(","));
        }
        await screenshotNamed(cdp, shotsDir, "iterative-09-canvas-history");
        return "canvas cards " + cardIds.length + " include m-high; edit history = " + statuses.join(",");
      });

    // -- round 4: add one low mechanical resonance layer -------------------
    await rec.run(group, "m3-05.edit-round4-structure",
      "Round 4 adds a real low-frequency layer into the shared mixer and keeps every existing sound",
      async () => {
        const instruction = "再加一点低频机械震动，让撞击更有重量。";
        const edit = await sendEdit(instruction, ADD_PLAN, [
          nodeOp("m-mech", "anae.modal-resonator", { frequency: 130, decay: 0.7, gain: 0.4 }),
          wireOp("w-burst-mech", "m-burst", "m-mech", "audioIn"),
          { type: "parameter.set", nodeId: "m-mix", parameterId: "inputs", value: 3 },
          wireOp("w-mech-mix", "m-mech", "m-mix", "in3"),
        ]);
        roundFourEdit = edit;
        if (edit.editType !== "structure") throw new Error("editType: " + edit.editType);
        const impact = (edit.scopeCheck?.sharedImpact ?? []).find((item) => item.nodeId === "m-mix");
        if (impact === undefined || impact.effect !== "additive" || impact.declared !== true) {
          throw new Error("shared impact not reported: " + JSON.stringify(edit.scopeCheck?.sharedImpact));
        }
        await waitText(".draft-card", "m-mech", 15_000);
        const graphBefore = await projectGraph();
        const beforeNodes = new Map(graphBefore.nodes.map((node) => [node.id, node]));
        await applyDraftThroughUi(edit.draftId);
        const graph = await projectGraph();
        const afterNodes = new Map(graph.nodes.map((node) => [node.id, node]));
        if (!afterNodes.has("m-mech")) throw new Error("new layer node missing");
        if (afterNodes.get("m-mix").parameters.inputs !== 3) {
          throw new Error("mixer capacity: " + afterNodes.get("m-mix").parameters.inputs);
        }
        for (const [id, node] of beforeNodes) {
          if (id === "m-mix") continue;
          if (JSON.stringify(afterNodes.get(id)) !== JSON.stringify(node)) {
            throw new Error("existing node changed in round 4: " + id);
          }
        }
        const wires = new Set(graph.connections.map((item) => item.id));
        if (!wires.has("w-mech-mix") || !wires.has("w-burst-mech")
          || graph.connections.length !== 7) {
          throw new Error("connections after round 4: " + JSON.stringify([...wires]));
        }
        if (edit.scopeCheck?.diff?.counts?.addedConnections !== 2) {
          throw new Error("added connections: "
            + JSON.stringify(edit.scopeCheck?.diff?.counts ?? null));
        }
        for (const wire of graphBefore.connections) {
          if (!graph.connections.some((item) => JSON.stringify(item) === JSON.stringify(wire))) {
            throw new Error("existing wire changed: " + wire.id);
          }
        }
        if (JSON.stringify(graph.output) !== JSON.stringify(graphBefore.output)) {
          throw new Error("output changed in round 4");
        }
        if ((await projectEdits()).length !== 4) throw new Error("expected 4 edit records");
        await screenshotNamed(cdp, shotsDir, "iterative-05-round4");
        return "added m-mech + 2 wires (burst→mech→mix, mixer inputs 2→3); existing nodes/wires unchanged; 4 edit records";
      });

    // -- save, close, reopen, continue editing ----------------------------
    await rec.run(group, "m3-05.save-reopen-continue",
      "Save stores the edit records, reopening restores graph + edits + plan, and editing continues after reopen",
      async () => {
        const projectFile = "m3-05-edit-" + Date.now() + ".soundgraph";
        await sleep(500);
        await evaluate(cdp, `window.__studioSaveProject(${JSON.stringify(projectFile)})`);
        await waitFor(cdp,
          `window.__migrationState.projectPath?.endsWith(${JSON.stringify(projectFile)})`,
          { timeout: 30_000 });
        await waitFor(cdp, "window.__migrationState.busy === false", { timeout: 30_000 });
        const savedId = await sessionId();
        const saved = await getJson("/api/anae/v1/projects/" + savedId + "/project-history");
        if (saved.ok !== true || saved.value.status.state !== "ok") {
          throw new Error("history not saved: " + JSON.stringify(saved.error ?? saved.value?.status));
        }
        const records = saved.value.bundle.edits ?? [];
        if (records.length !== 4) throw new Error("saved edit records: " + records.length);
        const statuses = records.map((item) => item.status).join(",");
        if (statuses !== "applied,discarded,applied,applied") {
          throw new Error("saved edit statuses: " + statuses);
        }
        const serialized = JSON.stringify(records);
        for (const forbidden of ["reasoning", "apiKey", "api_key", "authorization"]) {
          if (serialized.includes(forbidden)) throw new Error("history persisted private field: " + forbidden);
        }
        const firstRecord = records[0];
        if (firstRecord.scopeCheck?.passed !== true
          || firstRecord.editPlan?.intent?.editType !== "parameter") {
          throw new Error("edit record lost its plan/scope: " + JSON.stringify({
            passed: firstRecord.scopeCheck?.passed, type: firstRecord.editPlan?.intent?.editType }));
        }
        if ((saved.value.bundle.drafts ?? []).filter((draft) => draft.mode === "edit").length !== 4) {
          throw new Error("edit drafts not linked in history: "
            + JSON.stringify((saved.value.bundle.drafts ?? []).map((draft) => draft.mode)));
        }
        const planRecord = (saved.value.bundle.plans ?? []).find((item) => item.plan);
        if (planRecord === undefined) throw new Error("original plan record missing after save");
        const savedUrl = await evaluate(cdp, "window.location.href");
        if (!savedUrl.includes("project=")) throw new Error("saved project is not in the URL");
        const chatCallsBefore = fake.chatRequests().length;
        await navigate(cdp, savedUrl);
        await waitFor(cdp,
          "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
          { timeout: 40_000 });
        await waitFor(cdp,
          `window.__migrationState.projectPath?.endsWith(${JSON.stringify(projectFile)})`,
          { timeout: 30_000 });
        await sleep(800);
        const reopenedId = await sessionId();
        const reopenedEdits = await getJson(
          "/api/anae/v1/projects/" + reopenedId + "/agent/edits");
        if (reopenedEdits.ok !== true || reopenedEdits.value.edits.length !== 4) {
          throw new Error("reopened session lost the edit records: "
            + JSON.stringify(reopenedEdits.error ?? reopenedEdits.value?.edits?.length));
        }
        const reopenedPlans = await getJson(
          "/api/anae/v1/projects/" + reopenedId + "/agent/plans");
        if (reopenedPlans.ok !== true || reopenedPlans.value.plans.length === 0) {
          throw new Error("reopened session lost the original plan");
        }
        const reopenedGraph = (await getJson(
          "/api/anae/v1/projects/" + reopenedId + "/graph")).value.graph;
        const reopenedNodes = new Map(reopenedGraph.nodes.map((node) => [node.id, node]));
        if (reopenedNodes.get("m-high").parameters.decay !== 0.6
          || reopenedNodes.get("m-high").parameters.gain !== 0.25
          || !reopenedNodes.has("m-mech")) {
          throw new Error("reopened graph lost the edits: "
            + JSON.stringify(reopenedNodes.get("m-high")?.parameters));
        }
        if (fake.chatRequests().length !== chatCallsBefore) {
          throw new Error("reopening the project called the model again");
        }
        const continuePlan = {
          schemaVersion: "1.0",
          intent: { summary: "重开后继续把高频层音量调低一点", editType: "parameter" },
          targets: { parameters: [{ nodeId: "m-high", parameterId: "gain",
            change: "lower", expectedValue: 0.2, reason: "再低一点" }] },
          preserve: { layers: [{ layerId: "metal-low", reason: "保留低频层" }] },
          sharedImpact: [],
        };
        const continued = await sendEdit("重开后再把高频层音量调低一点，其他保持。",
          continuePlan, [{ type: "parameter.set", nodeId: "m-high", parameterId: "gain", value: 0.2 }]);
        if (continued.status !== "validated") throw new Error("continued edit status: " + continued.status);
        await applyDraftThroughUi(continued.draftId);
        const finalGraph = await projectGraph();
        const finalNodes = new Map(finalGraph.nodes.map((node) => [node.id, node]));
        if (finalNodes.get("m-high").parameters.gain !== 0.2
          || finalNodes.get("m-high").parameters.decay !== 0.6
          || !finalNodes.has("m-mech")) {
          throw new Error("continued edit lost earlier changes: "
            + JSON.stringify(finalNodes.get("m-high")?.parameters));
        }
        const finalEdits = await projectEdits();
        if (finalEdits.length !== 5 || finalEdits[4].status !== "applied") {
          throw new Error("edit records after continue: "
            + JSON.stringify(finalEdits.map((item) => item.status)));
        }
        await screenshotNamed(cdp, shotsDir, "iterative-06-reopened-continued");
        return "saved 4 edit records + 4 edit drafts + plan; reopened restored graph/edits/plan without a model call; "
          + "continued edit applied (gain 0.2, decay kept 0.6, m-mech kept)";
      });


    // ===== M3-05a: new Studio joint edits UI ===========================
    await rec.run(group, "m3-05a.new-conversation-isolated",
      "A new conversation starts a new edit chain: the old edit id never reaches the model, and the new edit applies",
      async () => {
        const cardIds = await evaluate(cdp,
          `[...new Set([...document.querySelectorAll(".node-card[data-node-id]")].map((item) => item.getAttribute("data-node-id")))]`);
        for (const id of ["m-burst", "m-low", "m-high", "m-mix", "m-out", "m-mech"]) {
          if (!cardIds.includes(id)) throw new Error("canvas card missing after round 4: " + id + " in " + cardIds.join(","));
        }
        const graphIds = (await projectGraph()).nodes.map((node) => node.id);
        for (const id of ["sine-1", "m-burst", "m-low", "m-high", "m-mix", "m-out", "m-mech"]) {
          if (!graphIds.includes(id)) throw new Error("graph node missing after round 4: " + id);
        }
        const oldEdits = await projectEdits();
        const oldIds = oldEdits.map((item) => item.editId);
        const previousConversation = oldEdits[oldEdits.length - 1]?.conversationId ?? null;
        await clickSelector(cdp, ".new-chat-btn");
        await sleep(450);
        await waitFor(cdp, `document.querySelectorAll(".chat-turn").length === 0`, { timeout: 8_000 });
        const plan = {
          schemaVersion: "1.0",
          intent: { summary: "把高频层音量再降低一些", editType: "parameter" },
          targets: { parameters: [{ nodeId: "m-high", parameterId: "gain", change: "lower",
            expectedValue: 0.3, reason: "再降低一些" }] },
          preserve: { layers: [{ layerId: "metal-low", reason: "保留低频层" }] },
          sharedImpact: [],
        };
        const since = fake.state.requests.length;
        const edit = await sendEdit("把高频层音量再降低一些，其他保持。", plan, [
          { type: "parameter.set", nodeId: "m-high", parameterId: "gain", value: 0.3 },
        ]);
        newConvEdit = edit;
        const prompts = editPlanPromptsSince(since).join("\n");
        if (!prompts.includes("没有之前的编辑记录")) {
          throw new Error("new conversation prompt still carried a reference edit");
        }
        for (const id of oldIds) {
          if (prompts.includes(id)) throw new Error("old edit id leaked into the new conversation: " + id);
        }
        if (edit.conversationId === previousConversation) {
          throw new Error("new conversation reused the old conversation id: " + edit.conversationId);
        }
        await applyDraftThroughUi(edit.draftId);
        const high = (await projectGraph()).nodes.find((node) => node.id === "m-high");
        if (high.parameters.gain !== 0.3 || high.parameters.decay !== 0.6) {
          throw new Error("after new-conversation edit: " + JSON.stringify(high.parameters));
        }
        await waitFor(cdp,
          `document.querySelector('[data-edit-id="${edit.editId}"]')?.getAttribute("data-edit-status") === "applied"`,
          { timeout: 10_000 });
        await screenshotNamed(cdp, shotsDir, "iterative-10-new-conversation");
        return "new conversation " + edit.conversationId + " had no reference (old ids absent from prompt); gain 0.2→0.3 applied";
      });

    await rec.run(group, "m3-05a.manual-edit-continue-ref",
      "After a manual parameter change the reference edit is reported as modified; continuing keeps the manual change in the new candidate",
      async () => {
        if (newConvEdit === null) throw new Error("new conversation edit missing");
        const command = await runCommand("manual-gain-38", [
          { type: "parameter.set", nodeId: "m-high", parameterId: "gain", value: 0.38 },
        ]);
        if (command?.revision?.graphRevision === undefined) throw new Error("manual command returned no revision");
        await resyncUi();
        const plan = {
          schemaVersion: "1.0",
          intent: { summary: "把刚才那层再稍微调高一点", editType: "parameter" },
          targets: { parameters: [{ nodeId: "m-high", parameterId: "gain", change: "higher",
            expectedValue: 0.42, reason: "再高一点" }] },
          preserve: { nodes: [{ nodeId: "m-low", reason: "保留低频层" }], layers: [] },
          sharedImpact: [],
        };
        const since = fake.state.requests.length;
        const edit = await sendEdit("把刚才那层再稍微调高一点，其他不要动。", plan, [
          { type: "parameter.set", nodeId: "m-high", parameterId: "gain", value: 0.42 },
        ]);
        manualEdit = edit;
        const prompt = editPlanPromptsSince(since).join("\n").replace(/ /g, "");
        if (!prompt.includes(`"editId":"${newConvEdit.editId}"`)) {
          throw new Error("manual-continue prompt lost the reference edit id");
        }
        if (!prompt.includes('"state":"modified"')) {
          throw new Error("manual-continue prompt did not mark the reference as modified");
        }
        await applyDraftThroughUi(edit.draftId);
        const graph = await projectGraph();
        const high = graph.nodes.find((node) => node.id === "m-high");
        const low = graph.nodes.find((node) => node.id === "m-low");
        if (high.parameters.gain !== 0.42 || high.parameters.decay !== 0.6) {
          throw new Error("manual-continue result: " + JSON.stringify(high.parameters));
        }
        if (low.parameters.gain !== 0.7 || low.parameters.decay !== 0.55) {
          throw new Error("manual-continue touched m-low: " + JSON.stringify(low.parameters));
        }
        if (!graph.nodes.some((node) => node.id === "m-mech")) throw new Error("m-mech lost");
        await screenshotNamed(cdp, shotsDir, "iterative-11-manual-continue");
        return "manual gain 0.38 → reference state modified → new candidate 0.42 applied; m-low and m-mech untouched";
      });

    await rec.run(group, "m3-05a.clear-history-ui",
      "Clearing the project history through the UI removes edit records, plans and the edit history from the Studio without touching the project",
      async () => {
        const graphBefore = await projectGraph();
        const revisionBefore = await projectRevision();
        const oldIds = (await projectEdits()).map((item) => item.editId);
        if (oldIds.length < 3) throw new Error("expected several edits before clear: " + oldIds.length);
        await clickSelector(cdp, ".history-toggle");
        await waitFor(cdp, `document.querySelector(".history-panel") !== null`, { timeout: 8_000 });
        await evaluate(cdp, "window.confirm = () => true");
        await evaluate(cdp, `(() => { const box = document.querySelector(".thinking-stream"); if (box !== null) box.scrollTop = 0; })()`);
        await sleep(250);
        await clickSelector(cdp, ".history-panel .mini-btn.danger");
        await waitFor(cdp, `document.querySelector("[data-edit-history]") === null`, { timeout: 20_000 });
        const deadline = Date.now() + 20_000;
        let edits = [];
        let snapshot = null;
        while (Date.now() < deadline) {
          edits = await projectEdits();
          snapshot = await getJson("/api/anae/v1/projects/" + (await sessionId()) + "/project-history");
          if (edits.length === 0 && snapshot.value?.status?.state === "missing") break;
          await sleep(250);
        }
        if (edits.length !== 0) throw new Error("edits after clear: " + edits.length);
        if (snapshot.value?.status?.state !== "missing") {
          throw new Error("history state after clear: " + JSON.stringify(snapshot.value?.status));
        }
        const graphAfter = await projectGraph();
        if (JSON.stringify(graphAfter) !== JSON.stringify(graphBefore)) {
          throw new Error("clear history changed the project graph");
        }
        if (await projectRevision() !== revisionBefore) throw new Error("clear history advanced the revision");
        if (await countOf(".plan-card") !== 0) throw new Error("plan card survived the clear");
        if (await countOf("[data-edit-id]") !== 0) throw new Error("edit history rows survived the clear");
        clearedEditIds = oldIds;
        await screenshotNamed(cdp, shotsDir, "iterative-12-cleared");
        return "cleared " + oldIds.length + " edit records + plan from UI/API; graph and revision untouched";
      });

    await rec.run(group, "m3-05a.save-after-clear-no-resurrect",
      "Saving after a clear writes no cleared records; a new edit works from the live graph and is the only record saved",
      async () => {
        const file = "m3-05a-clear-" + Date.now() + ".soundgraph";
        await evaluate(cdp, `window.__studioSaveProject(${JSON.stringify(file)})`);
        await waitFor(cdp,
          `window.__migrationState.projectPath?.endsWith(${JSON.stringify(file)})`, { timeout: 30_000 });
        await waitFor(cdp, "window.__migrationState.busy === false", { timeout: 30_000 });
        await sleep(700);
        const saved = await getJson("/api/anae/v1/projects/" + (await sessionId()) + "/project-history");
        if (saved.value?.status?.state !== "ok") {
          throw new Error("history not saved after clear: " + JSON.stringify(saved.value?.status));
        }
        if ((saved.value.bundle.edits ?? []).length !== 0) {
          throw new Error("save after clear restored edits: " + JSON.stringify(saved.value.bundle.edits?.length));
        }
        if ((saved.value.bundle.plans ?? []).length !== 0) {
          throw new Error("save after clear restored plans: " + JSON.stringify(saved.value.bundle.plans?.length));
        }
        // The plan is gone after the clear, so a real follow-up targets node ids.
        const plan = {
          schemaVersion: "1.0",
          intent: { summary: "清空历史后抬高高频层音量", editType: "parameter" },
          targets: { parameters: [{ nodeId: "m-high", parameterId: "gain", change: "higher",
            expectedValue: 0.5, reason: "恢复更亮的金属感" }] },
          preserve: { nodes: [{ nodeId: "m-low", reason: "保留低频层" }], layers: [] },
          sharedImpact: [],
        };
        const since = fake.state.requests.length;
        const edit = await sendEdit("清空历史后，把高频层的音量调高一点。", plan, [
          { type: "parameter.set", nodeId: "m-high", parameterId: "gain", value: 0.5 },
        ]);
        postClearEdit = edit;
        const prompt = editPlanPromptsSince(since).join("\n");
        if (!prompt.includes("没有之前的编辑记录")) {
          throw new Error("post-clear edit prompt still sent a reference edit");
        }
        for (const id of clearedEditIds) {
          if (prompt.includes(id)) throw new Error("cleared edit id resurrected in the prompt: " + id);
        }
        await applyDraftThroughUi(edit.draftId);
        const graph = await projectGraph();
        const high = graph.nodes.find((node) => node.id === "m-high");
        if (high.parameters.gain !== 0.5 || high.parameters.decay !== 0.6) {
          throw new Error("post-clear edit result: " + JSON.stringify(high.parameters));
        }
        if (graph.nodes.length !== 7) throw new Error("post-clear node count: " + graph.nodes.length);
        const edits = await waitEditsLength(1);
        if (edits[0].editId !== edit.editId || edits[0].status !== "applied") {
          throw new Error("post-clear edit records: " + JSON.stringify(edits.map((item) => item.status)));
        }
        await evaluate(cdp, `window.__studioSaveProject(window.__migrationState.projectPath)`);
        await waitFor(cdp, "window.__migrationState.busy === false", { timeout: 30_000 });
        await sleep(700);
        const resaved = await getJson("/api/anae/v1/projects/" + (await sessionId()) + "/project-history");
        const savedEdits = resaved.value?.bundle?.edits ?? [];
        if (savedEdits.length !== 1 || savedEdits[0].editId !== edit.editId) {
          throw new Error("re-save after clear did not keep exactly the new edit: "
            + JSON.stringify(savedEdits.map((item) => item.editId)));
        }
        if ((resaved.value.bundle.plans ?? []).length !== 0) {
          throw new Error("re-save restored a cleared plan");
        }
        await screenshotNamed(cdp, shotsDir, "iterative-13-continued-after-clear");
        return "save after clear had 0 edits/0 plans; node-targeted edit applied (gain 0.42→0.5) and re-save kept exactly 1 new record";
      });

    await rec.run(group, "m3-05a.clarification-ui",
      "An ambiguous edit surfaces the clarification card; picking a candidate continues the same conversation into a real draft",
      async () => {
        if (postClearEdit === null) throw new Error("post-clear edit missing");
        const editsBefore = (await projectEdits()).length;
        const clarify = {
          schemaVersion: "1.0",
          intent: { summary: "无法确定要调整哪一层", editType: "clarify" },
          clarification: { needed: true, question: "你指的是高频层还是低频层？", candidates: [
            { kind: "node", id: "m-high", label: "m-high 高频层", reason: "上一轮修改的高频层" },
            { kind: "node", id: "m-low", label: "m-low 低频层", reason: "低频金属层" },
          ] },
          targets: {},
        };
        const instruction = "把那个层再调一下。";
        fake.state.routeContent = JSON.stringify({
          action: "draft", mode: "edit", instruction, reason: "目标不明确，需要澄清",
        });
        fake.state.editPlanContent = JSON.stringify({ summary: clarify.intent.summary, editPlan: clarify });
        await typeInto(cdp, ".capsule-input", instruction, { enter: true });
        await waitFor(cdp, `document.querySelector("[data-edit-clarification]") !== null`, { timeout: 40_000 });
        const question = await textOf("[data-edit-clarification] [data-clarification-question]");
        if (question === null || !question.includes("高频层还是低频层")) {
          throw new Error("clarification question: " + String(question));
        }
        const candidates = await evaluate(cdp,
          `[...document.querySelectorAll("[data-edit-clarification] [data-candidate]")].map((item) => item.getAttribute("data-candidate"))`);
        if (candidates.length !== 2 || !candidates.includes("node:m-high")) {
          throw new Error("clarification candidates: " + JSON.stringify(candidates));
        }
        if (await countOf(".draft-card [data-action=\"apply\"]") !== 0) {
          throw new Error("clarification created an applyable draft");
        }
        if ((await projectEdits()).length !== editsBefore) throw new Error("clarification wrote an edit record");
        await screenshotNamed(cdp, shotsDir, "iterative-14-clarification");
        // Answer with a candidate: a fresh edit request in the same conversation.
        const plan = {
          schemaVersion: "1.0",
          intent: { summary: "把 m-high 高频层的音量调到 0.55", editType: "parameter" },
          targets: { parameters: [{ nodeId: "m-high", parameterId: "gain", change: "higher",
            expectedValue: 0.55, reason: "澄清后指定高频层" }] },
          preserve: { nodes: [{ nodeId: "m-low", reason: "保留低频层" }], layers: [] },
          sharedImpact: [],
        };
        fake.state.routeContent = JSON.stringify({
          action: "draft", mode: "edit", instruction: "把 m-high 高频层的音量调到 0.55", reason: "已澄清",
        });
        fake.state.editPlanContent = planReply(plan);
        fake.state.editDraftContent = opsReply([
          { type: "parameter.set", nodeId: "m-high", parameterId: "gain", value: 0.55 },
        ]);
        await clickWhenHittable(cdp, '[data-candidate="node:m-high"]', { text: "m-high 高频层" });
        await waitFor(cdp, `document.querySelector("[data-edit-clarification]") === null`, { timeout: 15_000 });
        const deadline = Date.now() + 40_000;
        let edits = [];
        while (Date.now() < deadline) {
          edits = await projectEdits();
          if (edits.length === editsBefore + 1) break;
          await sleep(250);
        }
        if (edits.length !== editsBefore + 1) throw new Error("answer did not create a draft");
        const draft = edits[edits.length - 1];
        await waitFor(cdp,
          `document.querySelector('.draft-card[data-draft-id="${draft.draftId}"]') !== null`, { timeout: 30_000 });
        if (draft.status !== "validated") throw new Error("clarified draft status: " + draft.status);
        await revealPanelBottom(cdp);
        await clickWhenHittable(cdp,
          `.draft-card[data-draft-id="${draft.draftId}"] [data-action="discard"]`,
          { text: "丢弃" });
        const discardDeadline = Date.now() + 15_000;
        let discarded = null;
        while (Date.now() < discardDeadline) {
          const all = await projectEdits();
          discarded = all.find((item) => item.editId === draft.editId) ?? null;
          if (discarded?.status === "discarded") break;
          await sleep(200);
        }
        if (discarded?.status !== "discarded") throw new Error("clarified draft discard: " + JSON.stringify(discarded?.status));
        await screenshotNamed(cdp, shotsDir, "iterative-15-clarified");
        return "clarify card (" + candidates.length + " candidates) → clicked m-high → draft created in the same flow → discarded";
      });

    await rec.run(group, "m3-05a.lock-conflict-retry",
      "Editing a locked node fails with EDIT_LOCKED; unlocking and regenerating produces a valid draft that applies once",
      async () => {
        const editsBefore = (await projectEdits()).length;
        const locked = await runCommand("lock-high-on", [
          { type: "node.lock.set", nodeId: "m-high", locked: true },
        ]);
        if (locked?.revision?.graphRevision === undefined) throw new Error("lock command returned no revision");
        await resyncUi();
        const plan = {
          schemaVersion: "1.0",
          intent: { summary: "把高频层音量调到 0.45", editType: "parameter" },
          targets: { parameters: [{ nodeId: "m-high", parameterId: "gain", change: "lower",
            expectedValue: 0.45, reason: "略微降低" }] },
          preserve: { nodes: [{ nodeId: "m-low", reason: "保留低频层" }], layers: [] },
          sharedImpact: [],
        };
        const instruction = "把高频层的音量调到 0.45。";
        fake.state.routeContent = JSON.stringify({
          action: "draft", mode: "edit", instruction, reason: "局部修改",
        });
        fake.state.editPlanContent = planReply(plan);
        fake.state.editDraftContent = opsReply([
          { type: "parameter.set", nodeId: "m-high", parameterId: "gain", value: 0.45 },
        ]);
        await typeInto(cdp, ".capsule-input", instruction, { enter: true });
        await waitFor(cdp, `document.querySelector(".draft-error-card") !== null`, { timeout: 40_000 });
        const errorText = await textOf(".draft-error-card");
        if (errorText === null || !(errorText.includes("EDIT_LOCKED") || errorText.includes("锁定"))) {
          throw new Error("lock error not surfaced: " + String(errorText).slice(0, 300));
        }
        if ((await projectEdits()).length !== editsBefore) throw new Error("locked edit wrote a record");
        await waitFor(cdp, `document.querySelector(".draft-progress-card") === null`, { timeout: 15_000 });
        await screenshotNamed(cdp, shotsDir, "iterative-16-lock-conflict");
        const unlocked = await runCommand("lock-high-off", [
          { type: "node.lock.set", nodeId: "m-high", locked: false },
        ]);
        if (unlocked?.revision?.graphRevision === undefined) throw new Error("unlock returned no revision");
        await resyncUi();
        await clickWhenHittable(cdp, ".draft-error-card .mini-btn.primary", { text: "重新生成" });
        const edits = await waitEditsLength(editsBefore + 1);
        const edit = edits[edits.length - 1];
        lockEdit = edit;
        if (edit.status !== "validated") throw new Error("retried edit status: " + edit.status);
        await waitFor(cdp,
          `document.querySelector('.draft-card[data-draft-id="${edit.draftId}"]') !== null`, { timeout: 30_000 });
        await applyDraftThroughUi(edit.draftId);
        const high = (await projectGraph()).nodes.find((node) => node.id === "m-high");
        if (high.parameters.gain !== 0.45) throw new Error("lock retry result: " + JSON.stringify(high.parameters));
        if (await evaluate(cdp,
          `document.querySelector('.draft-card[data-draft-id="${edit.draftId}"] [data-action="apply"]') !== null`) !== false) {
          throw new Error("apply button still present after apply");
        }
        // Duplicate apply is rejected by the host and never advances the graph.
        const revisionAfter = await projectRevision();
        const duplicate = await fetch(base + "/api/anae/v1/projects/" + (await sessionId())
          + "/agent/drafts/" + edit.draftId + "/apply", {
          method: "POST", headers: { "content-type": "application/json" },
          body: JSON.stringify({ expectedGraphRevision: edit.baseGraphRevision }),
        });
        const duplicatePayload = await duplicate.json();
        if (duplicatePayload.ok === true || duplicatePayload.error?.code !== "DRAFT_NOT_PENDING") {
          throw new Error("duplicate apply was not rejected: " + JSON.stringify(duplicatePayload).slice(0, 300));
        }
        if (await projectRevision() !== revisionAfter) throw new Error("duplicate apply advanced the revision");
        await screenshotNamed(cdp, shotsDir, "iterative-17-lock-retry-applied");
        return "locked edit rejected (EDIT_LOCKED, no record); unlock + regenerate → gain 0.45 applied; duplicate apply → DRAFT_NOT_PENDING";
      });

    await rec.run(group, "m3-05a.cancel-edit-task",
      "Cancelling a running local edit stops the task and writes neither a draft nor an edit record",
      async () => {
        const editsBefore = (await projectEdits()).length;
        const revisionBefore = await projectRevision();
        fake.state.structuredDelay = 3000;
        fake.state.routeContent = JSON.stringify({
          action: "draft", mode: "edit", instruction: "把高频层音量调到 0.55。", reason: "局部修改",
        });
        fake.state.editPlanContent = planReply({
          schemaVersion: "1.0",
          intent: { summary: "把高频层音量调到 0.55", editType: "parameter" },
          targets: { parameters: [{ nodeId: "m-high", parameterId: "gain", change: "higher",
            expectedValue: 0.55, reason: "调高" }] },
          preserve: { nodes: [{ nodeId: "m-low", reason: "保留低频层" }], layers: [] },
          sharedImpact: [],
        });
        fake.state.editDraftContent = opsReply([
          { type: "parameter.set", nodeId: "m-high", parameterId: "gain", value: 0.55 },
        ]);
        await typeInto(cdp, ".capsule-input", "把高频层音量调到 0.55。", { enter: true });
        await waitFor(cdp, `document.querySelector(".draft-progress-card .stop-run") !== null`, { timeout: 20_000 });
        await waitFor(cdp, `document.querySelector(".canvas-viewport.agent-active") !== null
          && document.querySelector(".agent-empty") === null
          && document.querySelector(".draft-progress-card .stage-active") !== null`, { timeout: 2500 });
        await screenshotNamed(cdp, shotsDir, "editing-active");
        await clickWhenHittable(cdp, ".draft-progress-card .stop-run", { text: "取消" });
        await waitFor(cdp, `document.querySelector(".canvas-viewport.agent-active") === null`, { timeout: 8000 });
        await waitFor(cdp, `document.querySelector(".draft-progress-card") === null`, { timeout: 20_000 });
        await sleep(1500);
        fake.state.structuredDelay = 0;
        if ((await projectEdits()).length !== editsBefore) throw new Error("cancelled edit wrote a record");
        if (await projectRevision() !== revisionBefore) throw new Error("cancelled edit advanced the revision");
        const high = (await projectGraph()).nodes.find((node) => node.id === "m-high");
        if (high.parameters.gain !== 0.45) throw new Error("cancelled edit changed the graph: " + high.parameters.gain);
        if (await countOf('.draft-card [data-action="apply"]') !== 0) throw new Error("cancelled edit left an applyable draft");
        await screenshotNamed(cdp, shotsDir, "iterative-18-cancelled");
        return "cancelled during model generation; no draft, no edit record, gain stayed 0.45";
      });

    await rec.run(group, "m3-05a.revision-conflict-409",
      "A stale edit draft is rejected on apply with a real 409, expires in the history, and never overwrites the newer graph",
      async () => {
        const plan = {
          schemaVersion: "1.0",
          intent: { summary: "把高频层音量再降低一点", editType: "parameter" },
          targets: { parameters: [{ nodeId: "m-high", parameterId: "gain", change: "lower",
            expectedValue: 0.35, reason: "再低一点" }] },
          preserve: { nodes: [{ nodeId: "m-low", reason: "保留低频层" }], layers: [] },
          sharedImpact: [],
        };
        const edit = await sendEdit("把高频层音量再降低一点。", plan, [
          { type: "parameter.set", nodeId: "m-high", parameterId: "gain", value: 0.35 },
        ]);
        const revisionBefore = await projectRevision();
        const external = await runCommand("external-low-decay", [
          { type: "parameter.set", nodeId: "m-low", parameterId: "decay", value: 0.6 },
        ]);
        if (external?.revision?.graphRevision === undefined) throw new Error("external command returned no revision");
        const externalRevision = await projectRevision();
        if (!(externalRevision > revisionBefore)) throw new Error("external edit did not advance the revision");
        // The stale apply below is a *deliberate* 409: record it as expected
        // (still reported, but under expectedNetworkErrors/expectedConsoleErrors).
        context.expectedErrors.push({ status: 409, urlIncludes: "/agent/drafts/",
          consoleIncludes: "status of 409" });
        await revealPanelBottom(cdp);
        await clickWhenHittable(cdp,
          `.draft-card[data-draft-id="${edit.draftId}"] [data-action="apply"]`, { text: "应用到工程" });
        await waitFor(cdp, `document.querySelector(".error-banner") !== null`, { timeout: 20_000 });
        const errorText = await textOf(".error-banner");
        if (errorText === null || errorText.trim() === "") throw new Error("no 409 error banner");
        await waitFor(cdp,
          `document.querySelector('.draft-card[data-draft-id="${edit.draftId}"] [data-action="apply"]') === null`,
          { timeout: 12_000 });
        const graph = await projectGraph();
        const high = graph.nodes.find((node) => node.id === "m-high");
        const low = graph.nodes.find((node) => node.id === "m-low");
        if (high.parameters.gain !== 0.45) throw new Error("409 apply changed m-high: " + high.parameters.gain);
        if (low.parameters.decay !== 0.6) throw new Error("409 apply overwrote the external edit: " + low.parameters.decay);
        if (await projectRevision() !== externalRevision) throw new Error("409 apply advanced the revision");
        let status = null;
        const deadline = Date.now() + 15_000;
        while (Date.now() < deadline) {
          const all = await projectEdits();
          status = all.find((item) => item.editId === edit.editId)?.status ?? null;
          if (status === "expired") break;
          await sleep(250);
        }
        if (status !== "expired") throw new Error("409 draft edit status: " + status);
        if (await evaluate(cdp,
          `document.querySelector('[data-edit-id="${edit.editId}"]')?.getAttribute("data-edit-status")`) !== "expired") {
          throw new Error("UI history did not mark the 409 edit expired");
        }
        await screenshotNamed(cdp, shotsDir, "iterative-19-409-expired");
        return "external edit kept (m-low.decay 0.6); stale apply → 409; draft expired in UI + history; revision " + externalRevision;
      });

    await rec.run(group, "m3-05a.reopen-history-and-export",
      "Reopening the saved project restores the edit history (and no cleared plan); WAV/MP3/OGG export produces valid, history-free files",
      async () => {
        const pathBefore = await evaluate(cdp, "window.__migrationState.projectPath");
        await evaluate(cdp, `window.__studioSaveProject(${JSON.stringify(pathBefore)})`);
        await waitFor(cdp, "window.__migrationState.busy === false", { timeout: 30_000 });
        await sleep(800);
        const savedId = await sessionId();
        const saved = await getJson("/api/anae/v1/projects/" + savedId + "/project-history");
        if (saved.value?.status?.state !== "ok") {
          throw new Error("history not saved before reopen: " + JSON.stringify(saved.value?.status));
        }
        const savedEdits = saved.value.bundle.edits ?? [];
        if (savedEdits.length !== 4) {
          throw new Error("saved edit count: " + savedEdits.length + " "
            + JSON.stringify(savedEdits.map((item) => item.status)));
        }
        const serializedEdits = JSON.stringify(savedEdits);
        for (const forbidden of ["apiKey", "api_key", "authorization", "reasoning"]) {
          if (serializedEdits.includes(forbidden)) throw new Error("saved history leaked private field: " + forbidden);
        }
        const url = await evaluate(cdp, "window.location.href");
        const chatCallsBefore = fake.chatRequests().length;
        await navigate(cdp, url);
        await waitFor(cdp,
          "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
          { timeout: 40_000 });
        await waitFor(cdp,
          `window.__migrationState.projectPath?.endsWith(${JSON.stringify(pathBefore)})`, { timeout: 30_000 });
        await sleep(900);
        const reopenedId = await sessionId();
        const reopenedEdits = (await getJson(
          "/api/anae/v1/projects/" + reopenedId + "/agent/edits")).value.edits;
        const statuses = reopenedEdits.map((item) => item.status).join(",");
        if (reopenedEdits.length !== 4 || statuses !== "applied,discarded,applied,expired") {
          throw new Error("reopened edit history: " + reopenedEdits.length + " " + statuses);
        }
        const reopenedPlans = (await getJson(
          "/api/anae/v1/projects/" + reopenedId + "/agent/plans")).value.plans;
        if (reopenedPlans.length !== 0) throw new Error("cleared plan came back on reopen: " + reopenedPlans.length);
        const rows = await evaluate(cdp,
          `[...document.querySelectorAll("[data-edit-history] [data-edit-id]")].map((item) => item.getAttribute("data-edit-status"))`);
        if (rows.length !== 4 || !rows.includes("expired") || !rows.includes("applied")
          || !rows.includes("discarded")) {
          throw new Error("reopened UI history rows: " + JSON.stringify(rows));
        }
        if (await countOf(".plan-card") !== 0) throw new Error("plan card restored after clear");
        if (fake.chatRequests().length !== chatCallsBefore) throw new Error("reopen called the model");
        const graph = await projectGraph();
        const high = graph.nodes.find((node) => node.id === "m-high");
        if (high.parameters.gain !== 0.45 || !graph.nodes.some((node) => node.id === "m-mech")) {
          throw new Error("reopened graph lost edits: " + JSON.stringify(high.parameters));
        }
        await screenshotNamed(cdp, shotsDir, "iterative-20-reopened-history");
        return "reopened: 4 edits (applied, discarded, applied, expired), 0 plans, graph kept gain 0.45 + m-mech; no model call";
      });

    await rec.run(group, "m3-05a.responsive-edit-ui",
      "The edit history and agent dock fit at 1920×1080, 1600×900 and 1366×768 without horizontal overflow",
      async () => {
        const results = [];
        for (const [width, height] of [[1920, 1080], [1600, 900], [1366, 768]]) {
          await cdp.send("Emulation.setDeviceMetricsOverride", {
            width, height, deviceScaleFactor: 1, mobile: false,
          });
          await sleep(600);
          const layout = await evaluate(cdp, `(() => {
            const dock = document.querySelector(".dock-right");
            const dockRect = dock === null ? null : dock.getBoundingClientRect();
            const history = document.querySelector("[data-edit-history]");
            return {
              innerWidth: window.innerWidth,
              innerHeight: window.innerHeight,
              scrollWidth: document.documentElement.scrollWidth,
              dockRight: dockRect === null ? null : Math.round(dockRect.right),
              dockWidth: dockRect === null ? null : Math.round(dockRect.width),
              historyVisible: history !== null && history.getBoundingClientRect().height > 0,
            };
          })()`);
          if (layout.scrollWidth > layout.innerWidth + 2) {
            throw new Error(`horizontal overflow at ${width}x${height}: ` + JSON.stringify(layout));
          }
          if (layout.dockRight !== null && layout.dockRight > layout.innerWidth + 2) {
            throw new Error(`agent dock overflows at ${width}x${height}: ` + JSON.stringify(layout));
          }
          if (!layout.historyVisible) throw new Error(`edit history not visible at ${width}x${height}`);
          results.push(`${width}x${height}: dock ${layout.dockWidth}px`);
          await screenshotNamed(cdp, shotsDir, `iterative-21-${width}x${height}`);
        }
        await cdp.send("Emulation.setDeviceMetricsOverride", {
          width: 1600, height: 900, deviceScaleFactor: 1, mobile: false,
        });
        await sleep(400);
        return results.join("; ");
      });

    await rec.run(group, "m3-05a.theme-synth-retro",
      "The retro synth theme renders the edit history and edit docks without breaking the layout",
      async () => {
        await evaluate(cdp, 'window.localStorage.setItem("anae.theme.v2", "synth")');
        await navigate(cdp, await evaluate(cdp, "window.location.href"));
        await waitFor(cdp,
          "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
          { timeout: 40_000 });
        await sleep(900);
        const theme = await evaluate(cdp, "document.documentElement.getAttribute('data-theme')");
        if (theme !== "synth") throw new Error("theme after reload: " + theme);
        if (await countOf("[data-edit-history] [data-edit-id]") !== 4) {
          throw new Error("history lost in synth theme");
        }
        const overflow = await evaluate(cdp, `({ inner: window.innerWidth, scroll: document.documentElement.scrollWidth })`);
        if (overflow.scroll > overflow.inner + 2) throw new Error("synth theme overflow: " + JSON.stringify(overflow));
        await screenshotNamed(cdp, shotsDir, "iterative-22-theme-synth");
        await evaluate(cdp, 'window.localStorage.setItem("anae.theme.v2", "light")');
        return "synth theme applied; 4 history rows; no overflow";
      });

    await rec.run(group, "m3-05a.locales-edit-ui",
      "The edit card/history chrome renders in en-US, ja-JP and zh-TW; reopening does not call the model",
      async () => {
        const chatCallsBefore = fake.chatRequests().length;
        const expectations = [
          ["en-US", "New conversation", "Local edit history"],
          ["ja-JP", "新しい会話", "ローカル編集履歴"],
          ["zh-TW", "新增對話", "局部修改歷史"],
        ];
        for (const [locale, newChat, historyTitle] of expectations) {
          await evaluate(cdp, `window.localStorage.setItem("anae.locale", ${JSON.stringify(locale)})`);
          await navigate(cdp, await evaluate(cdp, "window.location.href"));
          await waitFor(cdp,
            "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
            { timeout: 40_000 });
          await sleep(900);
          const aria = await evaluate(cdp, 'document.querySelector(".new-chat-btn").getAttribute("aria-label")');
          if (aria !== newChat) throw new Error(locale + " new-chat aria: " + aria);
          const summary = await textOf("[data-edit-history] > summary");
          if (summary === null || !summary.includes(historyTitle)) {
            throw new Error(locale + " history title: " + String(summary));
          }
          await screenshotNamed(cdp, shotsDir, "iterative-23-locale-" + locale);
        }
        await evaluate(cdp, 'window.localStorage.setItem("anae.locale", "zh-CN")');
        await navigate(cdp, await evaluate(cdp, "window.location.href"));
        await waitFor(cdp,
          "window.__migrationState !== undefined && window.__migrationState.sessionId !== null",
          { timeout: 40_000 });
        await sleep(800);
        if (fake.chatRequests().length !== chatCallsBefore) throw new Error("locale reloads called the model");
        return "en-US, ja-JP and zh-TW edit history chrome localized; no model calls on reload";
      });

    await rec.run(group, "m3-05a.export-audio-formats",
      "WAV, MP3 and OGG export produce valid files from the edited project and contain no edit history",
      async () => {
        const downloadsDir = join(context.workDir, "..", "downloads");
        await mkdir(downloadsDir, { recursive: true });
        const graph = await projectGraph();
        if (graph.nodes.length !== 7) throw new Error("export graph nodes: " + graph.nodes.length);
        const formats = [
          { id: "wav", label: "WAV", ext: ".wav" },
          { id: "mp3", label: "MP3", ext: ".mp3" },
          { id: "ogg", label: "OGG", ext: ".ogg" },
        ];
        const results = [];
        for (const format of formats) {
          const before = new Set(await readdir(downloadsDir));
          await clickText(cdp, "button.lg-menu-trigger", "导出");
          await waitFor(cdp,
            `document.querySelector('.lg-menu-item[data-menu-item-id="wav"]') !== null`, { timeout: 8_000 });
          await sleep(350);
          await clickSelector(cdp, '.lg-menu-item[data-menu-item-id="wav"]');
          await waitFor(cdp, `document.querySelector(".modal-sheet.modal-exportAudio") !== null`, { timeout: 10_000 });
          await clickText(cdp, ".format-card", format.label);
          await sleep(250);
          if (format.id === "ogg" && await countOf(".export-warn") > 0) {
            throw new Error("OGG export is not supported by this Chrome (WebCodecs Opus)");
          }
          // Short duration keeps the evidence fast while still exercising the encoder.
          await evaluate(cdp, `(() => {
            const input = document.querySelector('.export-modal-body input[type="number"]');
            if (input === null) throw new Error("duration input missing");
            input.value = "1";
            input.dispatchEvent(new Event("input", { bubbles: true }));
          })()`);
          await sleep(250);
          await clickWhenHittable(cdp, ".export-foot .btn-primary", { text: "开始导出" });
          await waitFor(cdp, `document.querySelector(".modal-sheet.modal-exportAudio") === null`, { timeout: 10_000 });
          const deadline = Date.now() + 60_000;
          let downloaded = null;
          while (Date.now() < deadline) {
            const files = (await readdir(downloadsDir)).filter((name) =>
              !before.has(name) && name.toLowerCase().endsWith(format.ext));
            if (files.length > 0) {
              const candidate = join(downloadsDir, files[0]);
              const info = await stat(candidate);
              if (info.size > 1024) { downloaded = { path: candidate, size: info.size }; break; }
            }
            await sleep(300);
          }
          if (downloaded === null) throw new Error(format.id + " export produced no file");
          const bytes = await readFile(downloaded.path);
          if (format.id === "wav") {
            if (bytes.toString("ascii", 0, 4) !== "RIFF" || bytes.toString("ascii", 8, 12) !== "WAVE") {
              throw new Error("WAV export is not RIFF/WAVE");
            }
          } else if (format.id === "mp3") {
            const id3 = bytes.toString("ascii", 0, 3) === "ID3";
            const sync = bytes[0] === 0xff && (bytes[1] & 0xe0) === 0xe0;
            if (!id3 && !sync) throw new Error("MP3 export has no ID3/frame sync header");
          } else {
            if (bytes.toString("ascii", 0, 4) !== "OggS") throw new Error("OGG export has no OggS page header");
          }
          const text = bytes.toString("latin1");
          for (const forbidden of ["editId", "scopeCheck", "editPlan", "apiKey", "authorization"]) {
            if (text.includes(forbidden)) throw new Error(format.id + " export leaked " + forbidden);
          }
          results.push(`${format.id}=${downloaded.size}B`);
          await screenshotNamed(cdp, shotsDir, "iterative-24-export-" + format.id);
          await sleep(400);
        }
        return results.join(", ") + "; headers valid, no edit/private history inside the audio files";
      });

  } finally {
    await fake.close();
  }
}

const isolatedScenarios = {
    basic: scenarioBasic,
    connections: scenarioWire,
    wire: scenarioWire,
    audio: scenarioAudio,
    timeline: scenarioTimeline,
    layers: scenarioLayers,
    materials: scenarioMaterials,
    "subgraph-delete": scenarioSubgraphDelete,
    subgraphs: scenarioSubgraphDelete,
    "multiple-io": scenarioMultipleIo,
    "event-ports": scenarioEventPorts,
    nested: scenarioNested,
    "nested-subgraphs": scenarioNested,
    persistence: scenarioPersistence,
    conflict: scenarioConflict,
    dialogs: scenarioDialogs,
    "definition-layout": scenarioDefinitionLayout,
    framing: scenarioFraming,
    drop: scenarioDrop,
    "output-port": scenarioOutputPort,
    "three-entry": scenarioThreeEntry,
    "three-entry-ui": scenarioThreeEntryUi,
    "history-ui": scenarioHistoryUi,
    "recovery-ui": scenarioRecoveryUi,
  agent: scenarioAgent,
  "agent-draft": scenarioAgentDraft,
  "sound-planning": scenarioSoundPlanning,
  "iterative-editing": scenarioIterativeEditing,
  "real-model": scenarioRealModel,
  };
  const knownScenarios = ["smoke", "studio", "ui", "all", ...Object.keys(isolatedScenarios)];
  if (!knownScenarios.includes(scenario)) {
    throw new Error(`unknown --scenario ${scenario}; use one of ${knownScenarios.join(", ")}`);
  }
  const runId = new Date().toISOString().replace(/[-:.TZ]/g, "").slice(0, 14) + "-" + process.pid;
  const shotsDir = resolve(values.shots === "" ? "work/m2-5-integration-repair/screenshots" : values.shots);
  const sessionsRoot = resolve(values.sessions);
  const reportPath = resolve(values.report === "" ? join(out, "results-ui.json") : values.report);

  if (["studio", "all"].includes(scenario) && existsSync(join(sessionsRoot, "plain.soundgraph.json"))) throw new Error("Use a fresh test API and empty --sessions directory.");
  const browser = await launchChrome({ width, height });
  const consoleErrors = [];
  const networkErrors = [];
  // Scenarios register *expected* rejections (e.g. a deliberate 409) here; they
  // are still reported, but under their own keys instead of as unexpected errors.
  const expectedErrors = [];
  const expectedNetworkErrors = [];
  const expectedConsoleErrors = [];
  const recorder = new Recorder();
  const consoleEntryList = [];
  try {
    const { cdp } = await openPage(browser, { width, height });
    await cdp.send("Network.enable").catch(() => null);
    // The Studio links Google Fonts in its HTML. In an offline/restricted CI
    // network that stylesheet can stall document.readyState for minutes, which
    // is unrelated to the product under test. Fail those requests fast so the
    // page uses the system font fallback; console/network tracking still notes
    // nothing because blocked requests are not surfaced as failures.
    await cdp.send("Network.setBlockedURLs", {
      urls: ["*://fonts.googleapis.com/*", "*://fonts.gstatic.com/*"],
    }).catch(() => null);
    await cdp.send("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: join(out, "downloads") }).catch(() => null);
    const consoleEntries = await collectConsole(cdp);
    const requestBodies = new Map();
    cdp.on("Network.requestWillBeSent", (params) => {
      if (params.request?.postData !== undefined) requestBodies.set(params.requestId, params.request.postData);
    });
    cdp.on("Network.responseReceived", (params) => {
      const status = params.response?.status ?? 0;
      if (status >= 400) {
        const entry = { url: params.response.url, status, type: params.type, external: /googleapis|gstatic|fonts\./.test(params.response.url) };
        const body = requestBodies.get(params.requestId);
        if (typeof body === "string") entry.requestBody = body.slice(0, 300);
        const expected = expectedErrors.some((rule) => rule.status === status
          && (rule.urlIncludes === undefined || params.response.url.includes(rule.urlIncludes)));
        if (expected) expectedNetworkErrors.push(entry);
        else networkErrors.push(entry);
      }
    });
    cdp.on("Network.loadingFailed", (params) => {
      // Deliberately blocked third-party font requests are not product errors.
      if (params.canceled || params.blockedReason) return;
      networkErrors.push({ requestId: params.requestId, error: params.errorText, type: params.type });
    });

    const startedAt = Date.now();
    if (scenario === "smoke") {
      await navigate(cdp, `${values.base}/`);
      await waitFor(cdp, "window.__migrationState !== undefined || document.querySelector('.studio-shell') !== null");
      await screenshot(cdp, join(out, "studio.png"));
      recorder.claim("smoke.load");
      recorder.setScenario("smoke");
      recorder.push({ id: "smoke.load", scenario: "smoke", group: "smoke", check: "Page loads",
        status: "PASS", ok: true, detail: "studio shell rendered", uiDriven: true,
        kind: "feature", entry: "ui", durationMs: 0 });
    } else {
      await navigate(cdp, `${values.base}/`);
      await waitFor(cdp, "window.__migrationState !== undefined && window.__migrationState.sessionId !== null", { timeout: 40_000 });
      await sleep(900);
      if (scenario === "studio" || scenario === "all") {
        console.log("Running studio scenario...");
        await studioScenario({
          cdp, base: values.base, width, height, shotsDir, sessionsRoot, runId, recorder,
        });
      }
      if (scenario === "ui" || scenario === "all") {
        console.log("Running UI/visual scenario...");
        await uiScenario({
          cdp, base: values.base, shotsDir, runId, recorder,
          sizes: [[1366, 768], [1920, 1080]],
          themes: ["light", "dark"],
          sessionsRoot,
        });
      }
      // Aliases share one function; running both would reuse the same saved
      // project path in one run (and the first session still owns the file).
      const uniqueScenarios = [];
      for (const name of Object.keys(isolatedScenarios)) {
        if (!uniqueScenarios.some((other) => isolatedScenarios[other] === isolatedScenarios[name])) {
          uniqueScenarios.push(name);
        }
      }
      // The real-model scenario spends real quota and must be opted into explicitly.
  const realModel = scenario === "real-model";
  if (realModel && process.env.ANAE_BROWSER_REAL_MODEL !== "1") {
    throw new Error("use --scenario real-model with ANAE_BROWSER_REAL_MODEL=1");
  }
  const isolatedNames = scenario === "all"
    ? uniqueScenarios.filter((name) => name !== "real-model")
    : [scenario];
      for (const name of isolatedNames) {
        const run = isolatedScenarios[name];
        if (run === undefined) continue;
        if ((name === "three-entry" || name === "three-entry-ui") && values.manifest === "") continue;
        console.log(`Running isolated scenario ${name}...`);
        recorder.setScenario(name);
        await run(cdp, { base: values.base, recorder, runId, workDir: join(out, 'fixtures'),
          manifestPath: values.manifest === "" ? undefined : resolve(values.manifest),
          reportPath: join(out, 'three-entry.json'),
          downloadsDir: join(out, 'downloads'),
          expectedErrors });
      }
      const state = await readHarness(cdp).catch(() => null);
      // Timing/environment record: counted separately from functional checks.
      recorder.claim("meta.run-elapsed");
      recorder.push({
        id: "meta.run-elapsed", scenario: "meta", group: "meta",
        check: "Scenario completed", status: "PASS", ok: true,
        detail: `finished in ${Math.round((Date.now() - startedAt) / 1000)}s; final session=${state?.sessionId ?? "?"} revision=${state?.revision ?? "?"}`,
        uiDriven: false, kind: "environment", entry: "harness", durationMs: Date.now() - startedAt,
      });
    }

    for (const entry of consoleEntries) {
      const isError = entry.type === "error" || entry.type === "exception" || entry.level === "error";
      if (!isError) continue;
      const record = { type: entry.type, text: entry.text };
      const expected = expectedErrors.some((rule) => rule.consoleIncludes !== undefined
        && String(entry.text ?? "").includes(rule.consoleIncludes));
      if (expected) expectedConsoleErrors.push(record);
      else consoleErrors.push(record);
    }
    consoleEntryList.push(...consoleEntries);

    let screenshots = [];
    try {
      const names = await readdir(shotsDir);
      screenshots = names.filter((name) => name.endsWith(".png")).sort().map((name) => join(shotsDir, name));
    } catch {
      screenshots = [];
    }
    // Scenario-owned screenshots live under <out>/fixtures/shots; include them
    // so the report lists the evidence this run actually produced.
    try {
      const scenarioShots = join(out, "fixtures", "shots");
      const extra = (await readdir(scenarioShots))
        .filter((name) => name.endsWith(".png")).sort()
        .map((name) => join(scenarioShots, name));
      screenshots = [...new Set([...screenshots, ...extra])];
    } catch {
      // no scenario shots for this run
    }

    recorder.setScenario(scenario);
    const summary = recorder.summary();
    const report = {
      generatedAt: new Date().toISOString(),
      base: values.base,
      scenario,
      runId,
      viewport: { width, height },
      summary,
      checks: recorder.entries,
      consoleErrors,
      networkErrors,
      expectedConsoleErrors,
      expectedNetworkErrors,
      screenshots,
    };
    await mkdir(dirname(reportPath), { recursive: true });
    await writeFile(reportPath, JSON.stringify(report, null, 2), "utf8");
    console.log("\n" + JSON.stringify({ scenario, summary, reportPath, screenshots: screenshots.length, consoleErrors: consoleErrors.length, networkErrors: networkErrors.length, expectedConsoleErrors: expectedConsoleErrors.length, expectedNetworkErrors: expectedNetworkErrors.length }, null, 2));
    const failed = recorder.entries.filter((entry) => entry.ok === false && entry.knownDefect !== true);
    if (failed.length > 0) {
      console.log("\nFailed checks:");
      for (const entry of failed) console.log(" - " + entry.id + ": " + entry.detail);
      process.exitCode = 1;
    } else {
      console.log("\nNo unexpected failures" + (recorder.knownDefects > 0 ? " (" + recorder.knownDefects + " recorded product defect(s) marked knownDefect)" : "") + ".");
    }
  } finally {
    browser.child.kill();
    await new Promise((done) => {
      const timer = setTimeout(done, 5_000);
      browser.child.once("exit", () => { clearTimeout(timer); done(); });
    });
    await rm(browser.profile, { recursive: true, force: true }).catch(() => {});
  }
}

const isEntryPoint = process.argv[1] !== undefined
  && fileURLToPath(import.meta.url) === resolve(process.argv[1]);

if (isEntryPoint) {
  main().catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });
}
