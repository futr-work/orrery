#!/usr/bin/env node
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import net from "node:net";
import { pathToFileURL } from "node:url";

const repoRoot = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const defaultPlaywright = "/Users/admin/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.js";
const playwrightModule = process.env.PLAYWRIGHT_MODULE_PATH || defaultPlaywright;
const artifactDir = process.env.ORRERY_E2E_ARTIFACT_DIR || fs.mkdtempSync(path.join(os.tmpdir(), "orrery-full-scan-e2e-"));
fs.mkdirSync(artifactDir, { recursive: true });

const playwright = await import(pathToFileURL(playwrightModule).href);
const { chromium } = playwright.default || playwright;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

function collectStream(stream, limit = 120_000) {
  let data = "";
  stream.setEncoding("utf8");
  stream.on("data", (chunk) => {
    data += chunk;
    if (data.length > limit) data = data.slice(data.length - limit);
  });
  return () => data;
}

async function waitFor(predicate, { timeout = 45_000, interval = 300, label = "condition" } = {}) {
  const start = Date.now();
  let lastError;
  while (Date.now() - start < timeout) {
    try {
      const value = await predicate();
      if (value) return value;
    } catch (error) {
      lastError = error;
    }
    await sleep(interval);
  }
  throw new Error(`Timed out waiting for ${label}${lastError ? `: ${lastError.message}` : ""}`);
}

function isTerminal(status) {
  return ["completed", "partial", "failed", "cancelled", "budget_exceeded"].includes(status);
}

async function launchBrowser() {
  try {
    return await chromium.launch({ headless: true });
  } catch (error) {
    const chromePath = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
    if (!fs.existsSync(chromePath)) throw error;
    return chromium.launch({ headless: true, executablePath: chromePath });
  }
}

async function screenshot(page, name) {
  const file = path.join(artifactDir, `${String(Date.now()).slice(-8)}-${name}.png`);
  await page.screenshot({ path: file, fullPage: true });
  return file;
}

async function browserJson(page, pathOrUrl, options = {}) {
  const result = await page.evaluate(async ({ pathOrUrl, options }) => {
    const headers = { Accept: "application/json", ...(options.headers || {}) };
    if (options.body !== undefined) headers["Content-Type"] = "application/json";
    if (options.csrf) {
      const bootstrap = await fetch("/api/bootstrap").then((response) => response.json());
      headers["X-CSRF-Token"] = bootstrap.csrf_token;
    }
    const response = await fetch(pathOrUrl, {
      method: options.method || "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
    const text = await response.text();
    let json = null;
    try { json = text ? JSON.parse(text) : null; } catch {}
    return { ok: response.ok, status: response.status, statusText: response.statusText, text, json };
  }, { pathOrUrl, options });
  assert.equal(result.ok, true, `${result.status} ${result.statusText}: ${result.text.slice(0, 500)}`);
  return result.json;
}

async function waitForScan(page, scanId) {
  return waitFor(async () => {
    const scan = await browserJson(page, `/api/site-scans/${encodeURIComponent(scanId)}`);
    return isTerminal(scan.status) ? scan : false;
  }, { timeout: 90_000, interval: 800, label: `scan ${scanId} to finish` });
}

function assertFullCoverage(scan, minimumPages) {
  assert.equal(scan.crawl_mode, "full", "scan publishes crawl_mode=full");
  assert.equal(scan.coverage?.complete, true, "full generated crawl exhausts the frontier");
  assert.equal(scan.coverage?.remaining, 0, "complete full crawl has no remaining URLs");
  assert.equal(scan.coverage?.discovery_limited, false, "complete full crawl is not discovery-limited");
  assert.ok(Array.isArray(scan.pages), "scan pages are stored");
  assert.ok(scan.pages.length >= minimumPages, `expected at least ${minimumPages} stored pages, got ${scan.pages.length}`);
  assert.equal(scan.coverage.checked, scan.pages.length, "coverage checked count matches stored public pages");
}

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "orrery-full-scan-data-"));
const port = await freePort();
const baseUrl = `http://127.0.0.1:${port}`;
const server = spawn("python3", ["tests/full_scan_fixture_server.py", "--port", String(port), "--data-dir", dataDir], {
  cwd: repoRoot,
  env: { ...process.env, OPENAI_API_KEY: "", ORRERY_TEST_MODE: "1" },
  stdio: ["ignore", "pipe", "pipe"],
});
const stdout = collectStream(server.stdout);
const stderr = collectStream(server.stderr);
let serverExit = null;
server.on("exit", (code, signal) => { serverExit = { code, signal }; });

let browser;
let context;
let page;
const requests = [];
const consoleErrors = [];
const pageErrors = [];
const responseFailures = [];
const tests = [];
function test(name, fn) { tests.push({ name, fn }); }

test("full crawl default is uncapped and stores the generated site", async () => {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator(".scan-limit-details summary").click();
  assert.equal(await page.locator("#scan-max-pages").inputValue(), "", "full crawl default leaves page cap blank");
  await page.locator("#scan-url").fill("https://example.com/read/");
  const createResponse = page.waitForResponse((response) => response.url().endsWith("/api/site-scans") && response.request().method() === "POST");
  await page.locator("#scan-button").click();
  const response = await createResponse;
  assert.equal(response.ok(), true, await response.text());
  const created = await response.json();
  const scan = await waitForScan(page, created.id);

  assert.equal(scan.status, "completed", scan.error || scan.stopping_reason || "scan should complete");
  assert.equal(scan.limits?.max_pages, null, "full default has no page cap");
  assert.equal(scan.limits?.max_requests, 20_000);
  assert.equal(scan.limits?.max_seconds, 3_600);
  assertFullCoverage(scan, 120);

  const exported = await browserJson(page, `/api/site-scans/${encodeURIComponent(scan.id)}/export?format=json`);
  assert.equal(exported.id, scan.id);
  assert.equal(exported.pages.length, scan.pages.length);
  assert.equal(exported.coverage.complete, true);
  await screenshot(page, "full-default-complete");
});

test("explicit 100 page full cap is partial and truthful", async () => {
  const created = await browserJson(page, "/api/site-scans", {
    method: "POST",
    csrf: true,
    body: {
      url: "https://example.com/read/",
      client_request_id: `cap-100-${Date.now()}`,
      crawl_mode: "full",
      max_pages: 100,
      max_requests: 20_000,
      max_seconds: 3_600,
    },
  });
  const scan = await waitForScan(page, created.id);

  assert.equal(scan.status, "partial", "page-capped full crawl should be partial");
  assert.equal(scan.limits?.max_pages, 100);
  assert.equal(scan.pages.length, 100);
  assert.equal(scan.coverage?.complete, false, "capped crawl must not claim complete coverage");
  assert.ok(scan.coverage?.remaining > 0, "capped crawl reports remaining URLs");
  assert.match(scan.stopping_reason || "", /page_limit|limit/i);
});

test("one failed URL does not abort remaining fixture pages", async () => {
  const created = await browserJson(page, "/api/site-scans", {
    method: "POST",
    csrf: true,
    body: {
      url: "https://example.com/read/fail-one/",
      client_request_id: `failed-continue-${Date.now()}`,
      crawl_mode: "full",
      max_pages: 140,
      max_requests: 20_000,
      max_seconds: 3_600,
    },
  });
  const scan = await waitForScan(page, created.id);

  assert.ok(["completed", "partial"].includes(scan.status), `failed URL scan should continue, got ${scan.status}`);
  assert.ok(scan.pages.length > 20, `failed URL scan should continue beyond the failed page, got ${scan.pages.length}`);
  assert.equal(scan.coverage?.complete, false, "failed URL coverage must not claim complete coverage");
  assert.ok(scan.coverage?.failed > 0, "coverage records failed URLs");
  assert.ok((scan.coverage?.failed_urls || []).some((url) => url.includes("fail-one")), "failed URL is inspectable");
});

test("full scan E2E does not call mission or model APIs", async () => {
  assert.equal(requests.some((request) => request.method === "POST" && request.url.endsWith("/api/missions")), false, "full scan E2E must not create missions");
  assert.equal(requests.some((request) => /api\.openai\.com|responses\.openai\.com/i.test(request.url)), false, "full scan E2E must not call paid model APIs");
  assert.deepEqual(pageErrors, [], "page errors stay empty");
  assert.deepEqual(responseFailures, [], "unexpected 5xx responses stay empty");
  const materialConsoleErrors = consoleErrors.filter((line) => !/^Failed to load resource:/i.test(line));
  assert.deepEqual(materialConsoleErrors, [], "console errors stay empty except browser resource messages");
});

let passed = 0;
const failures = [];
try {
  await waitFor(async () => {
    const response = await fetch(`${baseUrl}/api/bootstrap`);
    return response.ok;
  }, { timeout: 20_000, interval: 200, label: `fixture server readiness; stderr=${stderr().slice(-1000)}` });
  if (serverExit) throw new Error(`server exited early: ${JSON.stringify(serverExit)} stderr=${stderr()}`);
  browser = await launchBrowser();
  context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
  await context.tracing.start({ screenshots: true, snapshots: true });
  page = await context.newPage();
  page.on("request", (request) => requests.push({ method: request.method(), url: request.url(), postData: request.postData() || "" }));
  page.on("console", (message) => { if (message.type() === "error") consoleErrors.push(message.text()); });
  page.on("pageerror", (error) => pageErrors.push(error.stack || error.message));
  page.on("response", (response) => { if (response.status() >= 500) responseFailures.push(`${response.status()} ${response.url()}`); });

  for (const { name, fn } of tests) {
    try {
      await fn();
      passed += 1;
      console.log(`PASS ${name}`);
    } catch (error) {
      const shot = page ? await screenshot(page, `failure-${name.replace(/[^a-z0-9]+/gi, "-").slice(0, 60)}`).catch(() => "<screenshot failed>") : "<no page>";
      failures.push({ name, error, screenshot: shot });
      console.error(`FAIL ${name}`);
      console.error(error.stack || error.message);
      break;
    }
  }
} finally {
  if (context) await context.tracing.stop({ path: path.join(artifactDir, "trace.zip") }).catch(() => {});
  if (browser) await browser.close().catch(() => {});
  if (server && server.exitCode === null && server.signalCode === null) {
    server.kill("SIGTERM");
    await Promise.race([new Promise((resolve) => server.once("exit", resolve)), sleep(2000)]).catch(() => {});
    if (server.exitCode === null && server.signalCode === null) {
      server.kill("SIGKILL");
      await Promise.race([new Promise((resolve) => server.once("exit", resolve)), sleep(2000)]).catch(() => {});
    }
  }
  server.stdout?.destroy();
  server.stderr?.destroy();
  fs.rmSync(dataDir, { recursive: true, force: true });
}

if (failures.length) {
  console.error(`\n${passed}/${tests.length} full scan E2E tests passed`);
  console.error(`Artifacts: ${artifactDir}`);
  console.error(`Server stdout:\n${stdout().slice(-4000)}`);
  console.error(`Server stderr:\n${stderr().slice(-4000)}`);
  for (const failure of failures) console.error(`Failure screenshot: ${failure.screenshot}`);
  process.exit(1);
}

console.log(`\n${passed}/${tests.length} full scan E2E tests passed`);
console.log(`Artifacts: ${artifactDir}`);
