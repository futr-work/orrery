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
const artifactDir = process.env.ORRERY_E2E_ARTIFACT_DIR || fs.mkdtempSync(path.join(os.tmpdir(), "orrery-recommendations-e2e-"));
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

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "orrery-recommendations-data-"));
const port = await freePort();
const baseUrl = `http://127.0.0.1:${port}`;
const server = spawn("python3", ["tests/recommendations_fixture_server.py", "--port", String(port), "--data-dir", dataDir], {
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

function countRequests(predicate) {
  return requests.filter(predicate).length;
}

test("recommendations prefill real scan-grounded questions without launching research", async () => {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#nav-answers").click();
  await page.waitForSelector("#view-answers:not([hidden])");
  const quoteProjectId = await page.locator("#project-select option", { hasText: "QuoteOtter" }).first().getAttribute("value");
  assert.ok(quoteProjectId, "fixture exposes a QuoteOtter brand option");
  await page.locator("#project-select").selectOption(quoteProjectId);
  await page.waitForFunction(() => document.querySelector("#selected-brand-label")?.textContent?.includes("QuoteOtter"));

  await page.waitForFunction(() => document.querySelector("#mission-intent")?.value?.trim().length > 20);
  await page.waitForFunction(() => document.body.textContent?.includes("Compare Local Service Quotes by ZIP"));
  const question = await page.locator("#mission-intent").inputValue();
  assert.ok(question.trim().length > 20, "recommendation prefilled a ready-to-run buyer question");
  assert.doesNotMatch(question, /\[[^\]]+\]/, "recommended question must not use bracket placeholders");
  assert.match(question, /compare|quotes|local|roofing/i);
  assert.match(await page.locator("body").textContent(), /reason|source|evidence|QuoteOtter|local service quotes/i);
  const primaryArticle = page.locator("#recommendations-panel article.primary").first();
  const primaryTitle = (await primaryArticle.locator("h3, h4").first().textContent()).trim();
  assert.notEqual(primaryTitle.toLowerCase(), "compare local service quotes by zip", "primary action title must not be a copied H1/blog title");
  const primaryText = await primaryArticle.textContent();
  assert.match(primaryText, /Change/i, "primary recommendation explains the proposed change");
  assert.match(primaryText, /Verify/i, "primary recommendation explains verification");
  assert.match(primaryText, /Evidence page|Evidence/i, "primary recommendation exposes evidence");
  const primaryTarget = page.locator('#recommendations-panel article.primary a[href="https://quoteotter.example/read/local-service-quotes/"]');
  assert.ok(await primaryTarget.count() >= 1, "primary recommendation renders its exact target_url as a link");
  assert.equal(countRequests((request) => request.method === "POST" && request.url.endsWith("/api/missions")), 0, "loading recommendations must not create a mission");
  await screenshot(page, "recommendations-ready");
});

test("selecting recommendations updates the question while preserving later human edits", async () => {
  const initialQuestion = await page.locator("#mission-intent").inputValue();
  const moreQuestions = page.locator("#recommendations-panel details", { hasText: /Untested buyer visibility tests/i }).first();
  await moreQuestions.locator(":scope > summary").click();
  const distinctCard = moreQuestions.locator("article").filter({ hasText: /roofing contractors/i }).first();
  assert.equal(await distinctCard.count(), 1, "fixture exposes a distinct secondary recommended investigation");
  await distinctCard.locator("button", { hasText: /Use this question|Use recommendation|Select/i }).click();
  await waitFor(async () => {
    const next = await page.locator("#mission-intent").inputValue();
    return /roofing contractors/i.test(next || "") && next !== initialQuestion;
  }, { label: "distinct secondary recommendation to prefill" });

  const humanQuestion = "How should homeowners compare roofing estimate timelines before requesting quotes?";
  await page.locator("#mission-intent").fill(humanQuestion);
  await page.locator("#nav-website").click();
  await page.locator("#nav-answers").click();
  assert.equal(await page.locator("#mission-intent").inputValue(), humanQuestion, "navigation and background recommendation state preserve a human edit");
  assert.equal(countRequests((request) => request.method === "POST" && request.url.endsWith("/api/missions")), 0, "selecting recommendations must not create a mission");
});

test("missing key explains disabled Live and Connect OpenAI dialog can be cancelled without config POST", async () => {
  const liveInput = page.locator('#mission-form input[name="mode"][value="live"]');
  assert.equal(await liveInput.isDisabled(), true, "Live research is disabled before a key is configured");
  await page.waitForFunction(() => document.querySelector("#live-setup-help")?.hidden === false);
  const liveHelp = await page.locator("#live-mode-option, #research-mode-help, #start-mode-note, #live-setup-help").evaluateAll((nodes) => nodes.map((node) => node.textContent || "").join(" "));
  assert.match(liveHelp, /OpenAI|connect|key|Live research/i);

  const configPostsBeforeCancel = countRequests((request) => request.method === "POST" && request.url.endsWith("/api/config"));
  await page.locator("#connect-openai-inline").click();
  await page.waitForFunction(() => document.querySelector("#openai-dialog")?.open === true);
  await page.locator("#close-dialog").click();
  await page.waitForFunction(() => document.querySelector("#openai-dialog")?.open === false);
  assert.equal(countRequests((request) => request.method === "POST" && request.url.endsWith("/api/config")), configPostsBeforeCancel, "canceling key setup must not POST config");

  await page.locator("#configure-openai").click();
  await page.locator("#openai-key").fill("test-placeholder");
  const configResponse = page.waitForResponse((response) => response.url().endsWith("/api/config") && response.request().method() === "POST");
  await page.locator('#config-form button[type="submit"]').click();
  const response = await configResponse;
  assert.equal(response.ok(), true, await response.text());
  await page.waitForFunction(() => document.querySelector('#mission-form input[name="mode"][value="live"]')?.disabled === false);
  assert.equal(countRequests((request) => request.method === "POST" && request.url.endsWith("/api/missions")), 0, "configuring a placeholder key must not run a mission");
});


test("brand without saved scan sends users to Website scan without a fictional question", async () => {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#nav-answers").click();
  await page.waitForSelector("#view-answers:not([hidden])");
  const otherProjectId = await page.locator("#project-select option", { hasText: "OtherBrand" }).first().getAttribute("value");
  assert.ok(otherProjectId, "fixture exposes a brand without saved scan evidence");
  await page.locator("#project-select").selectOption(otherProjectId);
  await page.waitForFunction(() => document.querySelector("#selected-brand-label")?.textContent?.includes("OtherBrand"));
  await page.waitForFunction(() => document.querySelector("#recommendations-panel")?.textContent?.includes("No saved website scan"));
  const noScanQuestion = await page.locator("#mission-intent").inputValue();
  assert.doesNotMatch(noScanQuestion, /\[[^\]]+\]/, "scan-needed brand does not receive a bracketed canned question");
  assert.doesNotMatch(noScanQuestion, /OtherBrand.*best|best.*OtherBrand|fictional/i, "scan-needed brand does not receive a fictional generated question");
  const missionPostsBefore = countRequests((request) => request.method === "POST" && request.url.endsWith("/api/missions"));
  await page.locator("#recommendations-panel button", { hasText: /Scan this brand|Scan/i }).click();
  await page.waitForSelector("#view-website:not([hidden])");
  assert.equal(await page.locator("#scan-url").inputValue(), "otherbrand.example");
  assert.equal(countRequests((request) => request.method === "POST" && request.url.endsWith("/api/missions")), missionPostsBefore, "scan-needed fallback must not launch research");
});

test("recommendations remain usable on mobile without overflow", async () => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#nav-answers").click();
  await page.waitForSelector("#view-answers:not([hidden])");
  const quoteProjectId = await page.locator("#project-select option", { hasText: "QuoteOtter" }).first().getAttribute("value");
  await page.locator("#project-select").selectOption(quoteProjectId);
  await page.locator("#recommendations-panel article.primary").waitFor({ state: "visible" });
  assert.match(await page.locator("#recommendations-panel article.primary").textContent(), /Change.*Verify.*Evidence page/s);
  await assertNoHorizontalOverflow(page, "mobile recommendations view");
  const questionBox = await page.locator("#mission-intent").boundingBox();
  assert.ok(questionBox, "mobile question input is rendered");
  assert.ok(questionBox.y < 760, `recommendation cards should not push the question out of reach; top=${questionBox.y}`);
  await screenshot(page, "mobile-recommendations");
});

test("recommendations E2E never calls model or mission APIs implicitly", async () => {
  assert.equal(countRequests((request) => request.method === "POST" && request.url.endsWith("/api/missions")), 0, "recommendation flow never posts a mission");
  assert.equal(requests.some((request) => /api\.openai\.com|responses\.openai\.com/i.test(request.url)), false, "recommendation flow never calls paid model APIs");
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
  console.error(`\n${passed}/${tests.length} recommendation E2E tests passed`);
  console.error(`Artifacts: ${artifactDir}`);
  console.error(`Server stdout:\n${stdout().slice(-4000)}`);
  console.error(`Server stderr:\n${stderr().slice(-4000)}`);
  for (const failure of failures) console.error(`Failure screenshot: ${failure.screenshot}`);
  process.exit(1);
}

console.log(`\n${passed}/${tests.length} recommendation E2E tests passed`);
console.log(`Artifacts: ${artifactDir}`);
