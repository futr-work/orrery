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
const artifactDir = process.env.ORRERY_E2E_ARTIFACT_DIR || fs.mkdtempSync(path.join(os.tmpdir(), "orrery-growth-e2e-"));
fs.mkdirSync(artifactDir, { recursive: true });
const playwright = await import(pathToFileURL(playwrightModule).href);
const { chromium } = playwright.default || playwright;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const targetUrl = "https://quoteotter.example/read/home-insurance-quotes/";
const gscBaseline = `Top pages,Clicks,Impressions,CTR,Position\n${targetUrl},18,260,0.069231,9.8\n`;
const phBaseline = `URL,Sessions,Conversions\n${targetUrl},75,3\n`;
const gscFollowup = `Top pages,Clicks,Impressions,CTR,Position\n${targetUrl},30,300,0.100000,7.1\n`;
const phFollowup = `URL,Sessions,Conversions\n${targetUrl},90,5\n`;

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

async function screenshot(page, name) {
  const file = path.join(artifactDir, `${String(Date.now()).slice(-8)}-${name}.png`);
  await page.screenshot({ path: file, fullPage: true });
  return file;
}

async function assertNoHorizontalOverflow(page, label) {
  const overflow = await page.evaluate(() => Math.max(
    document.documentElement.scrollWidth - document.documentElement.clientWidth,
    document.body ? document.body.scrollWidth - document.body.clientWidth : 0,
  ));
  assert.ok(overflow <= 2, `${label} has ${overflow}px horizontal overflow`);
}

async function expectVisible(locator, name) {
  await locator.waitFor({ state: "visible", timeout: 10_000 }).catch(async (error) => {
    const text = await locator.page().locator("body").innerText({ timeout: 1000 }).catch(() => "<body unavailable>");
    throw new Error(`${name} was not visible. Body excerpt:\n${text.slice(0, 1500)}\n${error.message}`);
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

async function selectField(page, id, value, name = id) {
  const field = await expectVisible(byId(page, id), name);
  await field.selectOption(value);
}

async function setRadio(page, name, value) {
  const radio = page.locator(`input[name="${name}"][value="${value}"]`);
  await radio.check();
}

async function clickId(page, id, name = id) {
  const button = await expectVisible(byId(page, id), name);
  await button.click();
}

async function clickText(page, text, name = text) {
  const button = page.getByRole("button", { name: text });
  await expectVisible(button, name);
  await button.click();
}

async function openGrowthWorkspace(page) {
  const nav = byId(page, "nav-improve");
  if (await nav.count()) {
    await expectVisible(nav, "Improve pages navigation");
    await nav.click();
  } else {
    await clickText(page, /Improve pages/i, "Improve pages navigation");
  }
  await expectVisible(page.getByRole("heading", { name: /Improve pages|Growth loop/i }), "Improve pages heading");
  const pid = await bootstrapProjectId();
  const select = byId(page, "growth-project-select");
  if (await select.count()) {
    await waitFor(async () => await select.locator(`option[value="${pid}"]`).count(), { timeout: 10_000, label: "fixture project option" });
    await select.selectOption(pid);
  }
}

async function ensureImportsVisible(page) {
  const details = page.locator('#growth-import-details');
  if (await details.count() && !(await details.evaluate((node) => node.open))) await details.locator('summary').click();
}

async function importMetricsViaUi(page, { sourceKind, start, end, csv, requestId, goal = "lead_submit", segment = "organic_search" }) {
  await ensureImportsVisible(page);
  await setRadio(page, "growth-import-kind", sourceKind);
  await fillField(page, "growth-start-date", start, "growth start date");
  await fillField(page, "growth-end-date", end, "growth end date");
  await fillField(page, "growth-source-domain", "quoteotter.example", "growth source domain");
  await fillField(page, "growth-csv", csv, "growth CSV textarea");
  if (sourceKind === "posthog") {
    await fillField(page, "growth-conversion-goal", goal, "growth conversion goal");
    await fillField(page, "growth-traffic-segment", segment, "growth traffic segment");
  }
  await clickId(page, "growth-import-button", "Import metrics");
  await expectVisible(page.locator("#growth-opportunity-list").filter({ hasText: /quoteotter\.example|Home Insurance|captured|performance/i }).first(), `${sourceKind} import result`);
}

async function prepareApprovePublishAndEvaluate(page, afterDraftCreated = async () => {}) {
  const opportunity = page.locator("#growth-opportunity-list button").filter({ hasText: /home-insurance-quotes|Home Insurance/i }).first();
  await expectVisible(opportunity, "growth opportunity for captured guide");
  await opportunity.click();
  await clickId(page, "growth-draft-button", "Prepare draft");
  await expectVisible(page.locator("#growth-revised-text").first(), "growth draft editor");
  await afterDraftCreated();
  const editor = page.locator("#growth-revised-text").first();
  const draftText = await editor.inputValue();
  assert.match(draftText, /human review|Evidence notes|captured|Frozen baseline/i, "draft is evidence scoped and human reviewed");
  await editor.fill(`${draftText}\n\nHuman edit: keep this as reviewed test copy.`);
  await clickId(page, "growth-approve", "Approve draft");
  await expectVisible(page.locator("#growth-status, #growth-cycle-panel").filter({ hasText: /approved/i }).first(), "approved status");

  const publication = page.locator("#growth-publication-form");
  if (await publication.count()) await publication.evaluate((node) => { if (node.closest("details")) node.closest("details").open = true; });
  await fillField(page, "growth-publication-url", targetUrl, "publication URL");
  await fillField(page, "growth-published-date", "2026-09-21", "publication date");
  await page.locator("#growth-publication-form button[type='submit']").click();
  await expectVisible(page.locator("#growth-status, #growth-cycle-panel").filter({ hasText: /publication|published|journal/i }).first(), "publication status");

  await importMetricsViaUi(page, { sourceKind: "gsc", start: "2026-09-22", end: "2026-10-05", csv: gscFollowup, requestId: "ui-gsc-follow" });
  await importMetricsViaUi(page, { sourceKind: "posthog", start: "2026-09-22", end: "2026-10-05", csv: phFollowup, requestId: "ui-ph-follow" });
  const evaluateDetails = page.locator("#growth-cycle-panel details").filter({ hasText: /Evaluate observed changes/i }).first();
  await evaluateDetails.waitFor({ state: "attached", timeout: 10_000 });
  const evaluateSummary = evaluateDetails.locator("summary");
  if (await evaluateSummary.count()) await evaluateSummary.click();
  await evaluateDetails.evaluate((node) => { node.open = true; });
  const evaluateForm = page.locator("#growth-evaluate-form");
  await evaluateForm.waitFor({ state: "attached", timeout: 10_000 });
  await expectVisible(evaluateForm, "growth evaluation form");
  await page.locator("#growth-evaluate-gsc option:not([value=''])").last().evaluate((option) => option.selected = true);
  await page.locator("#growth-evaluate-posthog option:not([value=''])").last().evaluate((option) => option.selected = true);
  await page.locator("#growth-evaluate-gsc").dispatchEvent("change");
  await page.locator("#growth-evaluate-posthog").dispatchEvent("change");
  await expectVisible(page.locator("#growth-evaluate-form button[type='submit']"), "Evaluate observed changes button");
  await Promise.all([
    page.waitForResponse((response) => response.url().includes("/growth/cycles/") && response.url().endsWith("/evaluate") && response.request().method() === "POST"),
    page.locator("#growth-evaluate-form button[type='submit']").click(),
  ]);
  await expectVisible(page.locator("#growth-status, #growth-cycle-panel").filter({ hasText: /Observed-change|observed|delta|not causal|not_claimed/i }).first(), "observed evaluation");
}


async function readCurrentCycleId(page) {
  const href = await page.locator("#growth-cycle-panel a[href*='/growth/cycles/'][href*='format=json']").first().getAttribute("href");
  assert.ok(href, "UI renders growth JSON export link");
  const match = href.match(/\/growth\/cycles\/([^/]+)\/export/);
  assert.ok(match, `could not parse cycle id from ${href}`);
  return decodeURIComponent(match[1]);
}


const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "orrery-growth-data-"));
const port = await freePort();
const baseUrl = `http://127.0.0.1:${port}`;
const server = spawn("python3", ["tests/growth_fixture_server.py", "--port", String(port), "--data-dir", dataDir], {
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
function externalModelOrPublishRequests() { return requests.filter((request) => /api\.openai\.com|responses\.openai\.com|integrate\.api\.nvidia\.com|api\.nvidia\.com|wordpress|webflow/i.test(request.url)); }
async function bootstrapProjectId() {
  if (projectId) return projectId;
  const response = await page.request.get(`${baseUrl}/api/bootstrap`);
  assert.equal(response.ok(), true, await response.text());
  const bootstrap = await response.json();
  const project = bootstrap.projects.find((item) => item.domain === "quoteotter.example");
  assert.ok(project, "growth fixture project exists");
  projectId = project.id;
  return projectId;
}

test("user imports metrics, prepares a draft, approves, publishes, evaluates, and exports via Improve pages UI", async () => {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await bootstrapProjectId();
  await openGrowthWorkspace(page);
  const beforeExternal = externalModelOrPublishRequests().length;
  await importMetricsViaUi(page, { sourceKind: "gsc", start: "2026-09-01", end: "2026-09-14", csv: gscBaseline, requestId: "ui-gsc-base" });
  await importMetricsViaUi(page, { sourceKind: "posthog", start: "2026-09-01", end: "2026-09-14", csv: phBaseline, requestId: "ui-ph-base" });
  // Freeze an older zero-cycle overview until a newer draft is visible. This
  // reproduces the real refresh/mutation race rather than depending on timing.
  const growthUrl = `${baseUrl}/api/projects/${projectId}/growth`;
  let releaseOldRead;
  let oldReadCaptured;
  const held = new Promise(resolve => { releaseOldRead = resolve; });
  const captured = new Promise(resolve => { oldReadCaptured = resolve; });
  const delayOldRead = async route => {
    const response = await route.fetch();
    const body = await response.json();
    assert.equal(body.cycles.length, 0, "captured overview precedes draft creation");
    oldReadCaptured();
    await held;
    await route.fulfill({response});
  };
  await page.route(growthUrl, delayOldRead, {times:1});
  await page.locator('#growth-refresh').click();
  await captured;
  try {
    await prepareApprovePublishAndEvaluate(page, async () => {
      const draft = await page.locator('#growth-revised-text').inputValue();
      const response = page.waitForResponse(r => r.url() === growthUrl && r.request().method() === 'GET');
      releaseOldRead();
      await (await response).finished();
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      assert.equal(await page.locator('#growth-revised-text').inputValue(), draft, 'late metrics overview must preserve the newly created draft');
    });
  } finally {
    releaseOldRead();
    await page.unroute(growthUrl, delayOldRead);
  }
  cycleId = await readCurrentCycleId(page);

  const exportedResponse = await page.request.get(`${baseUrl}/api/projects/${projectId}/growth/cycles/${cycleId}/export?format=json`);
  assert.equal(exportedResponse.ok(), true, await exportedResponse.text());
  const exported = await exportedResponse.json();
  assert.equal(exported.id || exported.cycle?.id, cycleId);
  assert.match(JSON.stringify(exported).toLowerCase(), /user-reported publication|not_claimed|observed/);
  assert.doesNotMatch(JSON.stringify(exported), /api_key|secret|sk-/i);
  assert.equal(externalModelOrPublishRequests().length, beforeExternal, "UI growth flow does not call external model or publishing APIs");
});

test("user reopens the saved growth cycle after reload without model or publish calls", async () => {
  assert.ok(cycleId, "previous test created a cycle");
  const before = externalModelOrPublishRequests().length;
  await page.reload({ waitUntil: "domcontentloaded" });
  await openGrowthWorkspace(page);
  const cycleButton = page.locator("#growth-cycle-list button").first();
  await expectVisible(cycleButton, "saved growth cycle row");
  await cycleButton.click();
  await expectVisible(page.locator("#growth-cycle-panel").filter({ hasText: /observed|approved|publication|delta|not causal/i }).first(), "saved cycle summary");
  assert.equal(externalModelOrPublishRequests().length, before, "read-only reopen does not call model or publish APIs");
});

test("invalid import and held draft states stay visible in the Improve pages UI", async () => {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await bootstrapProjectId();
  await openGrowthWorkspace(page);
  await ensureImportsVisible(page);
  await setRadio(page, "growth-import-kind", "gsc");
  await fillField(page, "growth-start-date", "2026-09-01", "growth start date");
  await fillField(page, "growth-end-date", "2026-09-14", "growth end date");
  await fillField(page, "growth-csv", `Top pages,Clicks,Impressions,CTR,Position\n${targetUrl},ten,100,10%,8\n`, "growth CSV textarea");
  await clickId(page, "growth-import-button", "Import metrics");
  await expectVisible(page.locator("#growth-error, #growth-import-status").filter({ hasText: /metrics|csv|error|invalid/i }).first(), "inline import error");

  const nvidiaMode = byId(page, "growth-mode-nvidia");
  if (await nvidiaMode.count()) {
    const disabled = await nvidiaMode.isDisabled();
    assert.equal(disabled, true, "NVIDIA draft mode is disabled without a configured key");
  }
});

test("Improve pages layout has no horizontal overflow on desktop and mobile", async () => {
  assert.equal((await page.locator('body').innerText()).includes('[object Object]'), false, 'Metrics and evidence must render as readable values');

  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await openGrowthWorkspace(page);
  await assertNoHorizontalOverflow(page, "desktop Improve pages");
  await page.setViewportSize({ width: 390, height: 844 });
  await assertNoHorizontalOverflow(page, "mobile Improve pages");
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
  console.error(`\n${passed}/${tests.length} growth UI E2E tests passed`);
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
console.log(`\n${passed}/${tests.length} growth UI E2E tests passed`);
console.log(`Artifacts: ${artifactDir}`);
