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
const artifactDir = process.env.ORRERY_E2E_ARTIFACT_DIR || fs.mkdtempSync(path.join(os.tmpdir(), "orrery-knowledge-e2e-"));
fs.mkdirSync(artifactDir, { recursive: true });
const playwright = await import(pathToFileURL(playwrightModule).href);
const { chromium } = playwright.default || playwright;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const productUrl = "https://quoteotter.example/home-insurance-quotes/";
const gscBaseline = `Top pages,Clicks,Impressions,CTR,Position\n${productUrl},18,260,0.069231,9.8\n`;
const phBaseline = `URL,Sessions,Conversions\n${productUrl},75,3\n`;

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

async function waitFor(predicate, { timeout = 30_000, interval = 200, label = "condition" } = {}) {
  const started = Date.now();
  let lastError;
  while (Date.now() - started < timeout) {
    try {
      const result = await predicate();
      if (result) return result;
    } catch (error) {
      lastError = error;
    }
    await sleep(interval);
  }
  throw new Error(`Timed out waiting for ${label}${lastError ? `: ${lastError.message}` : ""}`);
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

async function expectVisible(locator, name) {
  await locator.waitFor({ state: "visible", timeout: 10_000 }).catch(async (error) => {
    const text = await locator.page().locator("body").innerText({ timeout: 1000 }).catch(() => "<body unavailable>");
    throw new Error(`${name} was not visible. Body excerpt:\n${text.slice(0, 1600)}\n${error.message}`);
  });
  return locator;
}

function byId(page, id) {
  return page.locator(`#${id}`);
}

async function fillField(page, id, value, name = id) {
  const field = await expectVisible(byId(page, id), name);
  const tagName = await field.evaluate((node) => node.tagName.toLowerCase());
  if (tagName === "select") await field.selectOption(value);
  else await field.fill(value);
}

async function setRadio(page, name, value) {
  await page.locator(`input[name="${name}"][value="${value}"]`).check();
}

async function clickId(page, id, name = id) {
  const button = await expectVisible(byId(page, id), name);
  await button.click();
}

async function assertNoHorizontalOverflow(page, label) {
  const overflow = await page.evaluate(() => Math.max(
    document.documentElement.scrollWidth - document.documentElement.clientWidth,
    document.body ? document.body.scrollWidth - document.body.clientWidth : 0,
  ));
  assert.ok(overflow <= 2, `${label} has ${overflow}px horizontal overflow`);
}

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "orrery-knowledge-data-"));
const port = await freePort();
const baseUrl = `http://127.0.0.1:${port}`;
const server = spawn("python3", ["-c", "from tests.test_knowledge_api import run_fixture_server; import sys; run_fixture_server(sys.argv[1], sys.argv[2])", String(port), dataDir], {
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
let projectId = "";
let cycleId = "";
const requests = [];
const consoleErrors = [];
const pageErrors = [];
const responseFailures = [];
const tests = [];
function test(name, fn) { tests.push({ name, fn }); }
function externalModelOrPublishRequests() {
  return requests.filter((request) => /api\.openai\.com|responses\.openai\.com|integrate\.api\.nvidia\.com|api\.nvidia\.com|wordpress|webflow/i.test(request.url));
}

async function quoteProjectId() {
  if (projectId) return projectId;
  const response = await page.request.get(`${baseUrl}/api/bootstrap`);
  assert.equal(response.ok(), true, await response.text());
  const bootstrap = await response.json();
  const project = bootstrap.projects.find((item) => item.domain === "quoteotter.example");
  assert.ok(project, "fixture exposes a QuoteOtter brand");
  projectId = project.id;
  return projectId;
}

async function openAnswersForQuoteOtter() {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#nav-answers").click();
  await page.waitForSelector("#view-answers:not([hidden])");
  const pid = await quoteProjectId();
  await page.locator("#project-select").selectOption(pid);
  await page.waitForFunction(() => document.querySelector("#selected-brand-label")?.textContent?.includes("QuoteOtter"));
}

async function openGrowthForQuoteOtter() {
  await page.locator("#nav-improve").click();
  await page.waitForSelector("#view-improve:not([hidden])");
  const select = byId(page, "growth-project-select");
  if (await select.count()) {
    await select.selectOption(await quoteProjectId());
  }
}

async function ensureImportsVisible() {
  const details = page.locator("#growth-import-details");
  if (await details.count() && !(await details.evaluate((node) => node.open))) await details.locator("summary").click();
}

async function importMetricsViaUi({ sourceKind, csv, requestId }) {
  await ensureImportsVisible();
  await setRadio(page, "growth-import-kind", sourceKind);
  await fillField(page, "growth-start-date", "2026-09-01", "growth start date");
  await fillField(page, "growth-end-date", "2026-09-14", "growth end date");
  await fillField(page, "growth-source-domain", "quoteotter.example", "growth source domain");
  await fillField(page, "growth-csv", csv, "growth CSV textarea");
  if (sourceKind === "posthog") {
    await fillField(page, "growth-conversion-goal", "lead_submit", "growth conversion goal");
    await fillField(page, "growth-traffic-segment", "organic_search", "growth traffic segment");
  }
  const before = requests.length;
  await clickId(page, "growth-import-button", "Import metrics");
  await waitFor(async () => requests.length > before && requests.some((request) => request.postData.includes(requestId) || request.url.includes("/growth/import")), { label: `${sourceKind} import request` });
  await expectVisible(page.locator("#growth-opportunity-list").filter({ hasText: /home-insurance|QuoteOtter|captured|recommendation/i }).first(), `${sourceKind} import result`);
}

async function readCycleIdFromExportLink() {
  const href = await page.locator("#growth-cycle-panel a[href*='/growth/cycles/'][href*='format=json']").first().getAttribute("href");
  assert.ok(href, "growth cycle panel renders JSON export link");
  const match = href.match(/\/growth\/cycles\/([^/]+)\/export/);
  assert.ok(match, `could not parse cycle id from ${href}`);
  return decodeURIComponent(match[1]);
}

test("knowledge API exposes the reviewed Backlinko pack", async () => {
  const response = await page.request.get(`${baseUrl}/api/knowledge`);
  assert.equal(response.ok(), true, await response.text());
  const payload = await response.json();
  assert.equal(payload.status, "active");
  assert.equal(payload.reviewed_sources, 21);
  assert.ok(Array.isArray(payload.principles) && payload.principles.length === 21, "knowledge includes 21 reviewed principles");
  assert.match(payload.principles[0].source_url, /^https:\/\/backlinko\.com\//);
});

test("selecting a brand shows saved-scan recommendations with why and source rationale", async () => {
  await openAnswersForQuoteOtter();
  await page.waitForFunction(() => /Reviewed guidance|On-Page SEO|Technical SEO|Source/i.test(document.querySelector("#recommendations-panel")?.textContent || ""));
  const body = await page.locator("body").textContent();
  assert.match(body, /QuoteOtter/);
  assert.match(body, /Why|reason|source|evidence/i);
  assert.match(body, /Reviewed guidance|On-Page SEO|Technical SEO|Answer Engine Optimization/i);
  assert.match(body, /raw HTML|crawlable|answer passage|comparison/i);
  assert.doesNotMatch(body, /\[[^\]]+\]/, "recommendations do not show bracket placeholders");
});

test("preparing a draft shows editorial guidance and unknown revision delta", async () => {
  await openGrowthForQuoteOtter();
  await importMetricsViaUi({ sourceKind: "gsc", csv: gscBaseline, requestId: "ui-knowledge-gsc" });
  await importMetricsViaUi({ sourceKind: "posthog", csv: phBaseline, requestId: "ui-knowledge-ph" });
  const opportunity = page.locator("#growth-opportunity-list button").filter({ hasText: /home-insurance|QuoteOtter/i }).first();
  await expectVisible(opportunity, "Backlinko-informed growth opportunity");
  await opportunity.click();
  await expectVisible(byId(page, "growth-selected-why"), "selected opportunity rationale");
  assert.match(await byId(page, "growth-selected-why").textContent(), /Backlinko|source|crawlable|evidence|comparison/i);
  await clickId(page, "growth-draft-button", "Prepare draft");
  await expectVisible(page.locator("#growth-revised-text").first(), "growth draft editor");
  const panel = await page.locator("#growth-cycle-panel").textContent();
  assert.match(panel, /Editorial guidance|Backlinko|Reviewed source|TECH-|AEO-|CONTENT-/i);
  assert.match(panel, /Revision delta|unknown|not reviewed|not compared/i);
  assert.match(await page.locator("#growth-revised-text").inputValue(), /Evidence notes|Backlinko|human review|source/i);
  cycleId = await readCycleIdFromExportLink();
});

test("editing, review, export, and reload preserve source references", async () => {
  assert.ok(cycleId, "previous test prepared a cycle");
  const editor = page.locator("#growth-revised-text").first();
  const before = await editor.inputValue();
  await editor.fill(`${before}\n\nHuman edit: keep licensing verification visible in the lead.`);
  await clickId(page, "growth-approve", "Approve draft");
  await expectVisible(page.locator("#growth-cycle-panel").filter({ hasText: /approved|changed|licensing|revision delta/i }).first(), "approved changed revision");
  const exportedResponse = await page.request.get(`${baseUrl}/api/projects/${projectId}/growth/cycles/${cycleId}/export?format=json`);
  assert.equal(exportedResponse.ok(), true, await exportedResponse.text());
  const exported = await exportedResponse.json();
  assert.match(JSON.stringify(exported), /backlinko\.com|editorial_guidance|source_references/i);
  assert.doesNotMatch(JSON.stringify(exported), /api_key|secret|sk-/i);

  await page.reload({ waitUntil: "domcontentloaded" });
  await openGrowthForQuoteOtter();
  await page.locator("#growth-cycle-list button").first().click();
  await expectVisible(page.locator("#growth-cycle-panel").filter({ hasText: /Backlinko|source|approved|changed/i }).first(), "reloaded source-linked cycle");
});

test("knowledge flow is usable on mobile and produces no implicit external calls", async () => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openAnswersForQuoteOtter();
  await expectVisible(page.locator("#recommendations-panel").filter({ hasText: /QuoteOtter|Backlinko|Source/i }).first(), "mobile recommendations panel");
  await assertNoHorizontalOverflow(page, "mobile knowledge recommendations");
  assert.equal(externalModelOrPublishRequests().length, 0, "offline knowledge flow never calls paid model or publishing APIs");
});

let passed = 0;
const failures = [];
try {
  await waitFor(async () => {
    const response = await fetch(`${baseUrl}/api/bootstrap`);
    return response.ok;
  }, { timeout: 20_000, interval: 200, label: `fixture readiness; stderr=${stderr().slice(-1000)}` });
  if (serverExit) throw new Error(`server exited early: ${JSON.stringify(serverExit)} stderr=${stderr()}`);
  browser = await launchBrowser();
  context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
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
  console.error(`\n${passed}/${tests.length} knowledge UI E2E tests passed`);
  console.error(`Artifacts: ${artifactDir}`);
  console.error(`Server stdout:\n${stdout().slice(-4000)}`);
  console.error(`Server stderr:\n${stderr().slice(-4000)}`);
  for (const failure of failures) console.error(`Failure screenshot: ${failure.screenshot}`);
  process.exit(1);
}

assert.deepEqual(pageErrors, [], "page errors stay empty");
assert.deepEqual(responseFailures, [], "unexpected 5xx responses stay empty");
const materialConsoleErrors = consoleErrors.filter((line) => !/^Failed to load resource:/i.test(line));
assert.deepEqual(materialConsoleErrors, [], "console errors stay empty except browser resource messages");
console.log(`\n${passed}/${tests.length} knowledge UI E2E tests passed`);
console.log(`Artifacts: ${artifactDir}`);
