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
const artifactDir = process.env.ORRERY_E2E_ARTIFACT_DIR || fs.mkdtempSync(path.join(os.tmpdir(), "orrery-nvidia-e2e-"));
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

async function waitFor(predicate, { timeout = 30_000, interval = 250, label = "condition" } = {}) {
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

async function assertNoHorizontalOverflow(page, label) {
  const overflow = await page.evaluate(() => Math.max(
    document.documentElement.scrollWidth - document.documentElement.clientWidth,
    document.body ? document.body.scrollWidth - document.body.clientWidth : 0,
  ));
  assert.ok(overflow <= 2, `${label} has ${overflow}px horizontal overflow`);
}

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "orrery-nvidia-data-"));
const port = await freePort();
const baseUrl = `http://127.0.0.1:${port}`;
const server = spawn("python3", ["tests/nvidia_fixture_server.py", "--port", String(port), "--data-dir", dataDir], {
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
const requests = [];
const consoleErrors = [];
const pageErrors = [];
const responseFailures = [];
const tests = [];
function test(name, fn) { tests.push({ name, fn }); }
function countRequests(predicate) { return requests.filter(predicate).length; }

let fixtureProjectId = "";
let createdMissionId = "";

async function fixtureProject() {
  if (fixtureProjectId) return fixtureProjectId;
  const response = await page.request.get(`${baseUrl}/api/bootstrap`);
  assert.equal(response.ok(), true, await response.text());
  const bootstrap = await response.json();
  const project = bootstrap.projects.find((item) => item.domain === "nvidiafixture.example");
  assert.ok(project, "fixture project is available in bootstrap");
  fixtureProjectId = project.id;
  return fixtureProjectId;
}

async function chooseFixtureProject() {
  await page.locator("#nav-answers").click();
  await page.waitForSelector("#view-answers:not([hidden])");
  const projectId = await fixtureProject();
  await page.locator("#project-select").selectOption(projectId);
  await page.waitForFunction((id) => document.querySelector("#project-select")?.value === id, projectId);
  await page.waitForFunction(() => /NvidiaFixture|nvidiafixture\.example/i.test(document.querySelector("#selected-brand-label")?.textContent || ""));
}

async function missionById(missionId) {
  const response = await page.request.get(`${baseUrl}/api/missions/${missionId}`);
  assert.equal(response.ok(), true, await response.text());
  return response.json();
}

async function waitForMissionTerminal(missionId) {
  return waitFor(async () => {
    const mission = await missionById(missionId);
    return ["completed", "partial", "failed", "cancelled", "budget_exceeded"].includes(mission.status) ? mission : false;
  }, { timeout: 30_000, interval: 250, label: "NVIDIA mission terminal state" });
}

test("configures placeholder NVIDIA key without enabling OpenAI", async () => {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await chooseFixtureProject();
  assert.equal(await page.locator('#mission-form input[name="mode"][value="nvidia"]').isDisabled(), true, "NVIDIA mode starts disabled without a key");
  await page.locator("#connect-nvidia-inline").click();
  await page.waitForFunction(() => document.querySelector("#nvidia-dialog")?.open === true);
  await page.locator("#nvidia-key").fill("test-placeholder");
  const configResponse = page.waitForResponse((response) => response.url().endsWith("/api/config") && response.request().method() === "POST");
  await page.locator('#nvidia-config-form button[type="submit"]').click();
  const response = await configResponse;
  assert.equal(response.ok(), true, await response.text());
  await page.waitForFunction(() => document.querySelector('#mission-form input[name="mode"][value="nvidia"]')?.disabled === false);
  assert.equal(requests.some((request) => /api\.openai\.com|responses\.openai\.com/i.test(request.url)), false, "configuring NVIDIA never calls OpenAI");
});

test("runs NVIDIA analysis from saved scan evidence and preserves manual question", async () => {
  const question = "Which fixture providers should buyers compare for pricing proof?";
  await page.locator("#mission-intent").fill(question);
  await page.locator('#mission-form input[name="mode"][value="nvidia"]').check();
  const missionResponse = page.waitForResponse((response) => response.url().endsWith("/api/missions") && response.request().method() === "POST");
  await page.locator("#launch-button").click();
  const created = await missionResponse;
  assert.equal(created.ok(), true, await created.text());
  const createdPayload = await created.json();
  createdMissionId = createdPayload.id;
  assert.ok(createdMissionId, "mission POST returns an id");
  const mission = await waitForMissionTerminal(createdMissionId);
  assert.equal(mission.status, "completed");
  assert.equal(mission.mode, "nvidia");
  assert.equal(mission.answers[0].collection_mode, "captured-source-api");
  assert.equal(mission.answers[0].owned_citation, false);
  assert.ok(mission.findings.some((finding) => finding.status === "supported_observation"), "saved findings are catalog-backed supported observations");
  assert.ok(mission.findings.some((finding) => finding.issue_type === "duplicate_raw_titles"), "duplicate title observation is retained");
  assert.ok(mission.findings.some((finding) => finding.issue_type === "raw_content_delivery"), "raw draft warning is retained");
  assert.ok(mission.quality_report, "quality report is exposed on NVIDIA mission");
  assert.match(JSON.stringify(mission.quality_report).toLowerCase(), /withheld|unsupported|duplicate_catalog_issue|rejected/, "rejected proposals are disclosed");
  assert.ok(mission.sources.some((source) => /:summary$/.test(source.id)), "mission stores scan summary source id");
  assert.ok(mission.sources.some((source) => /:page_guide_one$/.test(source.id)), "mission stores healthy guide source id");
  assert.ok(mission.sources.some((source) => /:page_rawdraft_one$/.test(source.id)), "mission stores sparse raw draft representative source id");
  const missionText = JSON.stringify(mission).toLowerCase();
  assert.doesNotMatch(missionText, /fictional|consumer_visibility_verified/);
  assert.match(missionText, /trusted summary|supported_observation|raw draft/);
  await waitFor(async () => /Trusted summary|Supported observations|captured-source|raw draft/i.test(await page.locator("#result-summary").textContent()), { label: "rendered NVIDIA result" });
  await waitFor(async () => (await page.locator("#result-summary details summary", { hasText: /Withheld proposals/i }).count()) > 0, { label: "withheld proposals disclosure" });
  await waitFor(async () => (await page.locator("#result-summary details summary", { hasText: /Model draft · claims not individually verified/i }).count()) > 0, { label: "model draft disclosure" });
  const resultText = await page.locator("#result-summary").textContent();
  assert.match(resultText, /raw draft|withheld\s+1|captured facts/i, "result discloses raw evidence limits and withheld count");
  await page.locator("button", { hasText: /Inspect proposal evidence|Inspect evidence|Read the sources/ }).click();
  await waitFor(async () => /Source scan_|Source/.test(await page.locator("#inspection-panel").textContent()), { label: "proposal source ids visible" });
  assert.equal(await page.locator("#mission-intent").inputValue(), question, "manual question remains in the launcher");
  await screenshot(page, "nvidia-result");
});

test("reopens saved NVIDIA report and export labels provider without secrets", async () => {
  assert.ok(createdMissionId, "previous journey created a mission");
  await page.locator("#nav-reports").click();
  await page.waitForSelector("#view-reports:not([hidden])");
  await page.locator("#reports-project-select").selectOption(await fixtureProject());
  await waitFor(async () => (await page.locator("#mission-list .mission-item").count()) > 0, { label: "mission list" });
  await page.locator("#mission-list .mission-item", { hasText: /NVIDIA captured-source analysis|Which fixture providers/i }).first().click();
  await waitFor(async () => /NVIDIA captured-source analysis|Trusted summary|supported observation|raw draft/i.test(await page.locator("#result-summary").textContent()), { label: "saved NVIDIA report" });
  const exportResponse = await page.request.get(`${baseUrl}/api/missions/${createdMissionId}/export?format=json`);
  assert.equal(exportResponse.ok(), true, await exportResponse.text());
  const text = await exportResponse.text();
  assert.match(text, /"mode"\s*:\s*"nvidia"/i);
  assert.match(text, /captured-source-api|NVIDIA/i);
  assert.doesNotMatch(text, /test-placeholder|sk-|fictional/i);
});

test("NVIDIA workflow remains usable on mobile and never calls OpenAI", async () => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await chooseFixtureProject();
  await assertNoHorizontalOverflow(page, "mobile NVIDIA view");
  const questionBox = await page.locator("#mission-intent").boundingBox();
  assert.ok(questionBox, "question input is rendered on mobile");
  assert.ok(questionBox.y < 760, `question should be reachable on mobile; top=${questionBox.y}`);
  assert.equal(requests.some((request) => /api\.openai\.com|responses\.openai\.com/i.test(request.url)), false, "NVIDIA E2E never calls OpenAI APIs");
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
  console.error(`\n${passed}/${tests.length} NVIDIA E2E tests passed`);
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
console.log(`\n${passed}/${tests.length} NVIDIA E2E tests passed`);
console.log(`Artifacts: ${artifactDir}`);
