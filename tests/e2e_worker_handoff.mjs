#!/usr/bin/env node
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import net from "node:net";
import { pathToFileURL } from "node:url";

const repoRoot = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const defaultPlaywright = "/Users/admin/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.js";
const playwrightModule = process.env.PLAYWRIGHT_MODULE_PATH || defaultPlaywright;
const artifactDir = process.env.ORRERY_E2E_ARTIFACT_DIR || fs.mkdtempSync(path.join(os.tmpdir(), "orrery-worker-e2e-"));
fs.mkdirSync(artifactDir, { recursive: true });
const playwright = await import(pathToFileURL(playwrightModule).href);
const { chromium } = playwright.default || playwright;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const targetUrl = "https://quoteotter.example/read/home-insurance-quotes/";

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
  stream.on("data", (chunk) => { data += chunk; if (data.length > limit) data = data.slice(data.length - limit); });
  return () => data;
}

async function waitFor(predicate, { timeout = 30_000, interval = 200, label = "condition" } = {}) {
  const started = Date.now();
  let lastError;
  while (Date.now() - started < timeout) {
    try { const result = await predicate(); if (result) return result; }
    catch (error) { lastError = error; }
    await sleep(interval);
  }
  throw new Error(`Timed out waiting for ${label}${lastError ? `: ${lastError.message}` : ""}`);
}

async function launchBrowser() {
  try { return await chromium.launch({ headless: true }); }
  catch (error) {
    const chromePath = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
    if (!fs.existsSync(chromePath)) throw error;
    return chromium.launch({ headless: true, executablePath: chromePath });
  }
}

async function expectVisible(locator, name) {
  await locator.waitFor({ state: "visible", timeout: 10_000 }).catch(async (error) => {
    const text = await locator.page().locator("body").innerText({ timeout: 1000 }).catch(() => "<body unavailable>");
    throw new Error(`${name} was not visible. Body excerpt:\n${text.slice(0, 1500)}\n${error.message}`);
  });
  return locator;
}

async function assertNoHorizontalOverflow(page, label) {
  const overflow = await page.evaluate(() => Math.max(
    document.documentElement.scrollWidth - document.documentElement.clientWidth,
    document.body ? document.body.scrollWidth - document.body.clientWidth : 0,
  ));
  assert.ok(overflow <= 2, `${label} has ${overflow}px horizontal overflow`);
}

function byId(page, id) {
  return page.locator(`#${id}`);
}

async function fill(page, id, value, name = id) {
  const item = await expectVisible(byId(page, id), name);
  await item.fill(value);
}

async function click(page, id, name = id) {
  const item = await expectVisible(byId(page, id), name);
  await item.click();
}

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "orrery-worker-data-"));
const port = await freePort();
const baseUrl = `http://127.0.0.1:${port}`;
const server = spawn("python3", ["tests/worker_fixture_server.py", "--port", String(port), "--data-dir", dataDir], {
  cwd: repoRoot,
  env: { ...process.env, OPENAI_API_KEY: "", NVIDIA_API_KEY: "", ORRERY_TEST_MODE: "1" },
  stdio: ["ignore", "pipe", "pipe"],
});
const stdout = collectStream(server.stdout);
const stderr = collectStream(server.stderr);
let serverExit = null;
server.on("exit", (code, signal) => { serverExit = { code, signal }; });

let browser;
let context;
let page;
const consoleErrors = [];
const pageErrors = [];
const responseFailures = [];

try {
  await waitFor(async () => {
    const response = await fetch(`${baseUrl}/api/bootstrap`);
    return response.ok;
  }, { timeout: 20_000, interval: 200, label: `worker fixture readiness; stderr=${stderr().slice(-1000)}` });
  if (serverExit) throw new Error(`server exited early: ${JSON.stringify(serverExit)} stderr=${stderr()}`);
  browser = await launchBrowser();
  context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  page = await context.newPage();
  page.on("console", (message) => { if (message.type() === "error") consoleErrors.push(message.text()); });
  page.on("pageerror", (error) => pageErrors.push(error.stack || error.message));
  page.on("response", (response) => { if (response.status() >= 500) responseFailures.push(`${response.status()} ${response.url()}`); });

  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await click(page, "nav-improve", "Improve pages navigation");
  await expectVisible(byId(page, "worker-handoff-panel"), "worker handoff panel");
  const bootstrap = await (await page.request.get(`${baseUrl}/api/bootstrap`)).json();
  const project = bootstrap.projects.find((item) => item.domain === "quoteotter.example");
  assert.ok(project, "fixture project exists");
  await byId(page, "growth-project-select").selectOption(project.id);
  await page.locator('details').filter({ has: page.locator('#worker-fact-form') }).locator('summary').click();

  await fill(page, "worker-fact-claim", "QuoteOtter uses licensed carrier quote sources.", "fact claim");
  await fill(page, "worker-fact-source", targetUrl, "fact source");
  await fill(page, "worker-fact-quote", "licensed carrier quote sources", "fact quote");
  await click(page, "worker-save-fact", "Save fact");
  await waitFor(async () => /Brand fact saved/i.test(await byId(page, "growth-status").textContent()), { label: "fact saved status" });

  await fill(page, "worker-target-url", targetUrl, "target URL");
  await fill(page, "worker-buyer-intent", "Compare home insurance quotes apples to apples before requesting a quote", "buyer intent");
  await click(page, "worker-create-brief", "Create worker brief");
  await expectVisible(byId(page, "worker-brief-panel").filter({ hasText: /Component plan|Brief JSON/i }), "brief details");

  const briefId = await byId(page, "worker-brief-select").inputValue();
  const initialBriefResponse = await page.request.get(`${baseUrl}/api/projects/${project.id}/workers/briefs/${briefId}`);
  assert.equal(initialBriefResponse.ok(), true, await initialBriefResponse.text());
  const initialBrief = await initialBriefResponse.json();
  const evidence = initialBrief.evidence[0];
  const draftText = "Direct answer Compare home insurance quotes apples to apples by matching dwelling limits, deductibles and claim service. Comparison table Factor What to compare. Proof block QuoteOtter only uses licensed carrier quotes. Buyer checklist review limits and exclusions. Next step request a quote.";
  await fill(page, "worker-draft-text", JSON.stringify({ text: draftText, evidence_refs: [{ id: evidence.id, supporting_quote: evidence.quote }] }), "worker draft");
  await page.locator("#worker-draft-form button[type='submit']").click();
  await waitFor(async () => /needs rendered proof|source checks/i.test(await byId(page, "growth-status").textContent()), { label: "draft reviewed status" });

  const briefResponse = await page.request.get(`${baseUrl}/api/projects/${project.id}/workers/briefs/${briefId}`);
  assert.equal(briefResponse.ok(), true, await briefResponse.text());
  const brief = await briefResponse.json();
  const briefPath = path.join(artifactDir, "brief.json");
  const capturePath = path.join(artifactDir, "capture.json");
  fs.writeFileSync(briefPath, JSON.stringify(brief, null, 2));
  const captured = spawnSync("node", ["scripts/capture_page.mjs", "--url", `${baseUrl}/worker-preview`, "--brief-file", briefPath, "--output", capturePath, "--allow-local"], { cwd: repoRoot, encoding: "utf8", timeout: 120_000 });
  assert.equal(captured.status, 0, `${captured.stdout}\n${captured.stderr}`);
  await fill(page, "worker-render-json", fs.readFileSync(capturePath, "utf8"), "render packet");
  await page.locator("#worker-render-form button[type='submit']").click();
  await waitFor(async () => /Rendered proof passed/i.test(await byId(page, "growth-status").textContent()), { label: "render proof status" });

  for (const key of ["buyer_task_satisfied", "evidence_matches_claims", "cta_matches_goal"]) {
    await byId(page, `worker-adequacy-${key}`).check();
  }
  await click(page, "worker-approve", "Approve worker brief");
  await waitFor(async () => /approved/i.test(await byId(page, "growth-status").textContent()), { label: "worker approval status" });
  await fill(page, "worker-published-date", "2026-09-21", "published date");
  await page.locator("#worker-publication-form button[type='submit']").click();
  await waitFor(async () => /Publication verified/i.test(await byId(page, "growth-status").textContent()), { label: "publication verified status" });
  await expectVisible(byId(page, "worker-brief-panel").filter({ hasText: /Publication: verified/i }), "verified publication panel");
  await expectVisible(byId(page, "worker-brief-panel").filter({ hasText: /operator-reported release date/i }), "measurement date basis");
  await click(page, "worker-open-measurement", "Review traffic and conversions");
  await waitFor(async () => /Opened the linked measurement cycle/i.test(await byId(page, "growth-status").textContent()), { label: "measurement opened status" });
  await expectVisible(byId(page, "growth-cycle-panel").filter({ hasText: /published/i }), "linked measurement cycle");

  await page.setViewportSize({ width: 390, height: 844 });
  await assertNoHorizontalOverflow(page, "mobile worker handoff");
} finally {
  if (browser) await browser.close().catch(() => {});
  if (server && server.exitCode === null && server.signalCode === null) {
    server.kill("SIGTERM");
    await Promise.race([new Promise((resolve) => server.once("exit", resolve)), sleep(2000)]).catch(() => {});
    if (server.exitCode === null && server.signalCode === null) server.kill("SIGKILL");
  }
  fs.rmSync(dataDir, { recursive: true, force: true });
}

assert.deepEqual(pageErrors, [], "page errors stay empty");
assert.deepEqual(responseFailures, [], "unexpected 5xx responses stay empty");
assert.deepEqual(consoleErrors.filter((line) => !/^Failed to load resource:/i.test(line)), [], "console errors stay empty");
console.log("PASS worker handoff UI creates a sourced brief, imports rendered proof, approves and verifies publication");
console.log(`Artifacts: ${artifactDir}`);
