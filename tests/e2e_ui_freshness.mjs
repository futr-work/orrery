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
const artifactDir = process.env.ORRERY_E2E_ARTIFACT_DIR || fs.mkdtempSync(path.join(os.tmpdir(), "orrery-ui-freshness-e2e-"));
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
    } catch (error) { lastError = error; }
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

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "orrery-ui-freshness-data-"));
const port = await freePort();
const baseUrl = `http://127.0.0.1:${port}`;
const server = spawn("python3", ["tests/ui_freshness_fixture_server.py", "--port", String(port), "--data-dir", dataDir], {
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
function missionPosts() { return requests.filter((request) => request.method === "POST" && request.url.endsWith("/api/missions")); }

async function fixtureProjectId() {
  const response = await page.request.get(`${baseUrl}/api/bootstrap`);
  assert.equal(response.ok(), true, await response.text());
  const bootstrap = await response.json();
  const project = bootstrap.projects.find((item) => item.domain === "freshness.example");
  assert.ok(project, "freshness fixture project exists");
  return project.id;
}

async function selectAnswersProject() {
  await page.locator("#nav-answers").click();
  await page.waitForSelector("#view-answers:not([hidden])");
  await page.locator("#project-select").selectOption(await fixtureProjectId());
}

test("version mismatch shows reload notice without overwriting draft or posting a mission", async () => {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  assert.equal(await page.locator('meta[name="orrery-ui-version"]').getAttribute("content"), "fixture-ui-v1");
  await selectAnswersProject();
  await page.locator("#mission-intent").fill("My hand-written buyer question must survive a dashboard refresh.");
  await page.request.post(`${baseUrl}/__fixture/version`, { data: { version: "fixture-ui-v2" } });
  await page.locator("#nav-answers").click();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await page.waitForSelector("#dashboard-update-notice:not([hidden])");

  assert.equal(await page.locator("#mission-intent").inputValue(), "My hand-written buyer question must survive a dashboard refresh.");
  assert.equal(await page.locator("#reload-dashboard").isVisible(), true, "reload button is visible");
  assert.equal(missionPosts().length, 0, "version warning does not run a mission");
});

test("reload button restores draft project mode budgets and view on the new build", async () => {
  await page.locator('#mission-form input[name="mode"][value="sandbox"]').check();
  await page.locator('#mission-form .advanced-details > summary').click();
  await page.locator("#max-calls").fill("3");
  await page.locator("#max-seconds").fill("25");
  await page.locator("#reload-dashboard").click();
  await page.waitForLoadState("domcontentloaded");
  await page.waitForSelector("#view-answers:not([hidden])");

  assert.equal(await page.locator('meta[name="orrery-ui-version"]').getAttribute("content"), "fixture-ui-v2");
  assert.equal(await page.locator("#project-select").inputValue(), await fixtureProjectId());
  assert.equal(await page.locator("#mission-intent").inputValue(), "My hand-written buyer question must survive a dashboard refresh.");
  assert.equal(await page.locator('#mission-form input[name="mode"][value="sandbox"]').isChecked(), true);
  assert.equal(await page.locator("#max-calls").inputValue(), "3");
  assert.equal(await page.locator("#max-seconds").inputValue(), "25");
  assert.equal(missionPosts().length, 0, "reload restore does not run a mission");
});

test("stale CSRF on mission POST refreshes bootstrap and retries once without duplicate missions", async () => {
  requests.length = 0;
  await page.request.post(`${baseUrl}/__fixture/rotate-csrf`, { data: {} });
  const projectId = await fixtureProjectId();
  await page.locator("#project-select").selectOption(projectId);
  await page.locator("#mission-intent").fill("Submit once after the server rotates CSRF.");
  await page.locator('#mission-form input[name="mode"][value="sandbox"]').check();
  await page.locator("#launch-button").click();

  await waitFor(async () => {
    const response = await page.request.get(`${baseUrl}/api/projects/${projectId}/missions`);
    const missions = await response.json();
    return missions.length === 1 ? missions : false;
  }, { label: "single accepted mission" });
  const posts = missionPosts();
  assert.equal(posts.length, 2, "browser made one stale POST and one retry");
  const bodies = posts.map((request) => JSON.parse(request.postData || "{}"));
  assert.equal(bodies[0].client_request_id, bodies[1].client_request_id, "retry preserves client_request_id");
  const missions = await (await page.request.get(`${baseUrl}/api/projects/${projectId}/missions`)).json();
  assert.equal(missions.length, 1, "only one logical mission was created");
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
  console.error(`\n${passed}/${tests.length} UI freshness E2E tests passed`);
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
console.log(`\n${passed}/${tests.length} UI freshness E2E tests passed`);
console.log(`Artifacts: ${artifactDir}`);
