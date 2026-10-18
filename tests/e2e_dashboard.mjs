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
const artifactDir = process.env.ORRERY_E2E_ARTIFACT_DIR || fs.mkdtempSync(path.join(os.tmpdir(), "orrery-e2e-artifacts-"));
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
  const detail = lastError ? ` Last error: ${lastError.message}` : "";
  throw new Error(`Timed out waiting for ${label}.${detail}`);
}

async function waitForServer(baseUrl, serverLog) {
  return waitFor(async () => {
    const response = await fetch(`${baseUrl}/api/bootstrap`);
    return response.ok;
  }, { timeout: 20_000, interval: 200, label: `server readiness; stderr=${serverLog().slice(-1200)}` });
}

function isTerminal(status) {
  return ["completed", "partial", "cancelled", "budget_exceeded", "failed"].includes(status);
}

async function getJson(url) {
  const response = await fetch(url);
  const text = await response.text();
  assert.equal(response.ok, true, `${response.status} ${response.statusText}: ${text.slice(0, 500)}`);
  return text ? JSON.parse(text) : null;
}

async function getText(url) {
  const response = await fetch(url);
  const text = await response.text();
  assert.equal(response.ok, true, `${response.status} ${response.statusText}: ${text.slice(0, 500)}`);
  return text;
}

async function waitForScan(baseUrl, id) {
  return waitFor(async () => {
    const scan = await getJson(`${baseUrl}/api/site-scans/${encodeURIComponent(id)}`);
    return isTerminal(scan.status) ? scan : false;
  }, { timeout: 70_000, interval: 1000, label: `site scan ${id} to finish` });
}

async function waitForMission(baseUrl, id) {
  return waitFor(async () => {
    const mission = await getJson(`${baseUrl}/api/missions/${encodeURIComponent(id)}`);
    return isTerminal(mission.status) ? mission : false;
  }, { timeout: 60_000, interval: 900, label: `mission ${id} to finish` });
}


async function browserGetText(page, url) {
  const result = await page.evaluate(async (target) => {
    const response = await fetch(target);
    const text = await response.text();
    return { ok: response.ok, status: response.status, statusText: response.statusText, text };
  }, url);
  assert.equal(result.ok, true, `${result.status} ${result.statusText}: ${result.text.slice(0, 500)}`);
  return result.text;
}

async function browserGetJson(page, url) {
  const text = await browserGetText(page, url);
  return text ? JSON.parse(text) : null;
}

async function screenshot(page, name) {
  const file = path.join(artifactDir, `${String(Date.now()).slice(-8)}-${name}.png`);
  await page.screenshot({ path: file, fullPage: true });
  return file;
}

async function textContent(locator) {
  return (await locator.textContent()) || "";
}

async function assertNoHorizontalOverflow(page, label) {
  const overflow = await page.evaluate(() => Math.max(
    document.documentElement.scrollWidth - document.documentElement.clientWidth,
    document.body ? document.body.scrollWidth - document.body.clientWidth : 0,
  ));
  assert.ok(overflow <= 2, `${label} has ${overflow}px horizontal overflow`);
}

function requestBodyJson(request) {
  try {
    const post = request.postData();
    return post ? JSON.parse(post) : null;
  } catch {
    return null;
  }
}

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "orrery-e2e-data-"));
const port = await freePort();
const baseUrl = `http://127.0.0.1:${port}`;
const server = spawn("python3", ["orrery.py", "--port", String(port), "--data-dir", dataDir], {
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
const allowedClientFailures = [];
const state = { scanId: null, missionId: null, projectId: null };

async function setupBrowser(viewport = { width: 1440, height: 960 }) {
  try {
    browser = await chromium.launch({ headless: true });
  } catch (error) {
    const chromePath = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
    if (!fs.existsSync(chromePath)) throw error;
    browser = await chromium.launch({ headless: true, executablePath: chromePath });
  }
  context = await browser.newContext({ viewport });
  await context.tracing.start({ screenshots: true, snapshots: true });
  page = await context.newPage();
  page.on("console", (message) => {
    if (message.type() === "error") consoleErrors.push(message.text());
  });
  page.on("pageerror", (error) => pageErrors.push(error.stack || error.message));
  page.on("request", (request) => {
    requests.push({ method: request.method(), url: request.url(), postData: request.postData() || "" });
  });
  page.on("response", (response) => {
    if (response.status() >= 500) responseFailures.push(`${response.status()} ${response.url()}`);
    if (response.status() >= 400 && response.status() < 500) {
      const request = response.request();
      const permitted = (response.status() === 404 && response.url().endsWith("/favicon.ico"))
        || (response.status() === 400 && request.method() === "POST" && response.url().endsWith("/api/site-scans"));
      if (permitted) allowedClientFailures.push(`${response.status()} ${request.method()} ${response.url()}`);
      else responseFailures.push(`${response.status()} ${request.method()} ${response.url()}`);
    }
  });
}

async function assertNoUnexpectedBrowserErrors() {
  assert.deepEqual(pageErrors, [], "page errors should stay empty");
  const materialConsoleErrors = consoleErrors.filter((line) => !/^Failed to load resource:/i.test(line));
  assert.deepEqual(materialConsoleErrors, [], "console errors should stay empty except browser resource messages for asserted negative paths");
  assert.deepEqual(responseFailures, [], "unexpected 4xx/5xx responses should stay empty");
  assert.ok(allowedClientFailures.some((line) => line.includes("POST") && line.includes("/api/site-scans")), "intentional private scan rejection was observed");
  assert.equal(requests.some((request) => /api\.openai\.com|responses\.openai\.com/i.test(request.url)), false, "E2E must not call paid model APIs");
  assert.equal(requests.some((request) => request.postData.includes("sk-")), false, "requests must not contain API-key shaped secrets");
  assert.equal(requests.some((request) => request.url.endsWith("/api/config") && request.method === "POST"), false, "key dialog cancel must not post config");
}

test("website scan runs through the real API, stores exports, and renders source proof", async () => {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await screenshot(page, "initial-website");
  await assertNoHorizontalOverflow(page, "desktop initial view");

  await page.locator("#scan-url").fill("https://quoteotter.com/");
  await page.locator(".scan-limit-details summary").click();
  await page.locator("#scan-max-pages").fill("2");
  await page.locator("#scan-max-requests").fill("8");
  await page.locator("#scan-max-seconds").fill("30");

  const responsePromise = page.waitForResponse((response) => response.url().endsWith("/api/site-scans") && response.request().method() === "POST");
  await page.locator("#scan-button").click();
  const createResponse = await responsePromise;
  assert.equal(createResponse.ok(), true, await createResponse.text());
  const created = await createResponse.json();
  state.scanId = created.id;
  assert.ok(state.scanId, "scan creation returns an id");

  const scan = await waitForScan(baseUrl, state.scanId);
  assert.ok(["completed", "partial"].includes(scan.status), `scan finished as ${scan.status}: ${scan.error || ""}`);
  assert.equal(scan.collection_mode, "public-html");
  assert.ok(Array.isArray(scan.pages) && scan.pages.length >= 1, "public scan records at least one page");
  assert.ok(scan.pages.length <= 2, `scan saved ${scan.pages.length} pages, exceeding the visible cap`);
  assert.equal(typeof scan.progress?.requests, "number", "scan progress exposes numeric request count");
  assert.ok(scan.progress.requests <= 8, `scan used ${scan.progress.requests} requests, exceeding the visible cap`);
  assert.equal(typeof scan.progress?.pages_scanned, "number", "scan progress exposes numeric scanned-page count");
  assert.ok(scan.progress.pages_scanned <= 2, `scan checked ${scan.progress.pages_scanned} pages, exceeding the visible cap`);

  await page.waitForFunction(() => /Completed|Partial|Finished|Failed/i.test(document.querySelector("#scan-status-pill")?.textContent || ""), null, { timeout: 8_000 });
  await page.waitForFunction(() => !document.querySelector("#scan-result")?.classList.contains("empty"));
  const resultText = await textContent(page.locator("#scan-result"));
  assert.match(resultText, /quoteotter\.com/i);
  assert.match(resultText, /Scan-based fixes/i);
  assert.match(resultText, /Untested buyer visibility tests/i);
  assert.match(resultText, /Technical evidence and scan coverage/i);
  assert.doesNotMatch(resultText, /(^|\s)(null|undefined)(\s|$)/i, "rendered scan report should not leak literal null/undefined text");

  const proofDetails = page.locator("#scan-result details.finding-proof");
  if ((scan.findings || []).some((finding) => finding.severity !== "info")) {
    assert.ok(await proofDetails.count() >= 1, "rendered findings expose proof details");
    assert.equal(await proofDetails.first().getAttribute("open"), null, "proof details start closed");
    await page.locator("#scan-result > details").filter({ hasText: "Technical evidence and scan coverage" }).locator(":scope > summary").click();
    await page.locator("#scan-result summary").filter({ hasText: /^Raw recorded findings$/ }).click();
    await proofDetails.first().locator("summary").click();
    const proofText = await textContent(proofDetails.first());
    assert.match(proofText, /Field\/source proof/i);
    assert.match(proofText, /How to verify/i);
    assert.match(proofText, /Measured impact/i);
  } else if ((scan.recommendations?.actions || []).length) {
    const recommendedTitle = scan.recommendations.actions[0].title;
    assert.ok(resultText.includes(recommendedTitle), "scan recommendations remain visible even without non-info raw findings");
  } else {
    assert.match(resultText, /No content improvements (?:detected|are available)/i, "a scan without raw findings or recommended changes reports its scope plainly");
  }

  const jsonExportHref = await page.locator('#scan-result a[href*="/api/site-scans/"][href*="format=json"]').first().getAttribute("href");
  const markdownExportHref = await page.locator('#scan-result a[href*="/api/site-scans/"][href*="format=markdown"]').first().getAttribute("href");
  assert.ok(jsonExportHref, "scan JSON export link is rendered");
  assert.ok(markdownExportHref, "scan Markdown export link is rendered");
  const exportedScan = await browserGetJson(page, new URL(jsonExportHref, baseUrl).href);
  assert.equal(exportedScan.id, state.scanId);
  const exportedMarkdown = await browserGetText(page, new URL(markdownExportHref, baseUrl).href);
  assert.match(exportedMarkdown, /quoteotter\.com|Website scan/i);
  await screenshot(page, "scan-result-proof-open");
});

test("scan question handoff prepares AI research without posting a mission or bypassing the missing-key guard", async () => {
  const missionPostsBefore = requests.filter((request) => request.method === "POST" && request.url.endsWith("/api/missions")).length;
  await page.locator("#scan-result > details").filter({ hasText: "Untested buyer visibility tests" }).locator(":scope > summary").click();
  const useQuestion = page.locator("#scan-result button", { hasText: "Use this question" }).first();
  assert.ok(await useQuestion.count(), "scan result provides a question handoff button");
  await useQuestion.click();
  await page.waitForSelector("#view-answers:not([hidden])");
  assert.ok((await page.locator("#mission-intent").inputValue()).trim().length > 10, "handoff fills the buyer question");
  assert.equal(requests.filter((request) => request.method === "POST" && request.url.endsWith("/api/missions")).length, missionPostsBefore, "handoff must not create a mission");
  assert.equal(await page.locator('#mission-form input[name="mode"][value="sandbox"]').isChecked(), false, "handoff must not silently choose Demo");
  assert.equal(await page.locator('#mission-form input[name="mode"][value="live"]').isChecked(), false, "handoff must not choose unavailable live mode without a key");
  assert.equal(await page.locator("#launch-button").isDisabled(), true, "launch remains disabled until an explicit mode is selected");
  const missionError = await textContent(page.locator("#mission-error"));
  assert.match(missionError, /Connect OpenAI|explicitly choose Demo|Live research/i);
});

test("explicit demo research can complete, inspect evidence, run Forge, save a decision, reopen a report, and export", async () => {
  const suffix = `${Date.now()}-${Math.round(Math.random() * 1_000_000)}`;
  let brand = `E2E Atlas ${suffix}`;
  let domain = `e2e-atlas-${suffix}.example`;

  await page.locator("#brand-setup summary").click();
  await page.locator("#project-brand").fill(brand);
  await page.locator("#project-domain").fill(domain);
  await page.locator("#project-scenario").selectOption("software");
  const projectResponsePromise = page.waitForResponse((response) => response.url().includes("/api/projects") && response.request().method() === "POST");
  await page.locator("#save-brand").click();
  const projectResponse = await projectResponsePromise;
  assert.equal(projectResponse.ok(), true, await projectResponse.text());
  const project = await projectResponse.json();
  state.projectId = project.id;
  assert.equal(project.brand, brand);

  await page.locator("#brand-setup summary").click();
  await page.locator("#project-brand").fill(brand.toLowerCase());
  await page.locator("#project-domain").fill(`https://www.${domain}/`);
  await page.locator("#project-scenario").selectOption("software");
  const projectPostsBeforeDuplicate = requests.filter((request) => request.method === "POST" && request.url.includes("/api/projects")).length;
  await page.locator("#save-brand").click();
  await page.waitForFunction((id) => document.querySelector("#project-select")?.value === id, state.projectId);
  assert.equal(
    requests.filter((request) => request.method === "POST" && request.url.includes("/api/projects")).length,
    projectPostsBeforeDuplicate,
    "case-insensitive duplicate brand and normalized host should select the existing project without a create POST",
  );

  brand = `${brand} Edited`;
  domain = `edited-${domain}`;
  await page.locator("#edit-brand").click();
  await page.locator("#project-brand").fill(brand);
  await page.locator("#project-domain").fill(domain);
  await page.locator("#project-scenario").selectOption("product");
  const editResponsePromise = page.waitForResponse((response) => response.url().includes(`/api/projects/${encodeURIComponent(state.projectId)}`) && response.request().method() === "POST");
  await page.locator("#save-brand").click();
  const editResponse = await editResponsePromise;
  assert.equal(editResponse.ok(), true, await editResponse.text());
  const editedProject = await editResponse.json();
  assert.equal(editedProject.id, state.projectId, "brand edit keeps the same project id");
  assert.equal(editedProject.brand, brand);
  assert.equal(editedProject.domain, domain);
  assert.equal(editedProject.scenario, "product");
  await page.waitForFunction((expected) => document.querySelector("#selected-brand-label")?.textContent?.includes(expected), brand);

  await page.locator("#mission-intent").fill(`What software helps small teams compare vendor visibility for ${brand}?`);
  await page.locator('#mission-form input[name="mode"][value="sandbox"]').check();
  assert.equal(await page.locator("#launch-button").isDisabled(), false, "explicit Demo enables launch for a saved project");
  const missionResponsePromise = page.waitForResponse((response) => response.url().endsWith("/api/missions") && response.request().method() === "POST");
  await page.locator("#launch-button").click();
  const missionResponse = await missionResponsePromise;
  assert.equal(missionResponse.ok(), true, await missionResponse.text());
  const missionStart = await missionResponse.json();
  state.missionId = missionStart.id;
  const requestBody = requestBodyJson(missionResponse.request());
  assert.equal(requestBody.mode, "sandbox");
  assert.equal(requestBody.project_id, state.projectId);

  const mission = await waitForMission(baseUrl, state.missionId);
  assert.equal(mission.status, "completed", `sandbox mission should complete: ${mission.stop_reason || ""}`);
  assert.equal(mission.mode, "sandbox");
  assert.ok((mission.answers || []).length >= 1, "mission stores answers");
  assert.ok((mission.sources || []).length >= 1, "mission stores sources");
  assert.ok((mission.findings || []).length >= 1, "mission stores findings");
  await page.waitForSelector("#result-summary:not([hidden])");
  await page.waitForFunction((id) => document.querySelector("#mission-title")?.textContent?.includes(id.slice(0, 8)) || document.querySelector("#result-summary")?.textContent?.length > 20, state.missionId);
  await page.waitForFunction(() => document.querySelector("#evidence-details")?.hidden === false);
  assert.equal(await page.locator("#evidence-details").getAttribute("open"), null, "evidence details start closed after a completed mission");
  await page.locator("#result-summary button", { hasText: "Read the sources" }).click();
  await page.waitForFunction(() => document.querySelector("#evidence-details")?.open === true);
  await page.waitForFunction(() => document.querySelector(".post-result-details")?.open === true);
  assert.match(await textContent(page.locator("#inspection-panel")), /Source inspection/i);

  await page.locator("#source-list .record-button").first().click();
  assert.match(await textContent(page.locator("#inspection-panel")), /Source inspection/i);

  await page.locator("#finding-list .finding-card").first().click();
  assert.match(await textContent(page.locator("#inspection-panel")), /Finding inspection/i);
  await page.locator("#forge-candidate").fill(`${brand} publishes a concise comparison page that explains vendor visibility checks, evidence limits, and how small teams can audit AI answer citations.`);
  const forgeResponsePromise = page.waitForResponse((response) => response.url().includes(`/api/missions/${encodeURIComponent(state.missionId)}/forge`) && response.request().method() === "POST");
  await page.locator("#forge-form button").click();
  const forgeResponse = await forgeResponsePromise;
  assert.equal(forgeResponse.ok(), true, await forgeResponse.text());
  await page.waitForFunction(() => !document.querySelector("#forge-result")?.classList.contains("empty"));
  assert.match(await textContent(page.locator("#forge-result")), /Before your passage|did not improve|improved|reduced/i);

  await page.locator("#decision-status").selectOption("accepted");
  await page.locator("#decision-note").fill(`E2E decision saved for ${brand}`);
  const decisionResponsePromise = page.waitForResponse((response) => response.url().includes(`/api/missions/${encodeURIComponent(state.missionId)}/decision`) && response.request().method() === "POST");
  await page.locator("#decision-form button").click();
  const decisionResponse = await decisionResponsePromise;
  assert.equal(decisionResponse.ok(), true, await decisionResponse.text());
  const decided = await decisionResponse.json();
  assert.equal(decided.decision.status, "accepted");
  assert.equal(decided.decision.note, `E2E decision saved for ${brand}`);

  const markdownHref = await page.locator("#export-markdown").getAttribute("href");
  const jsonHref = await page.locator("#export-json").getAttribute("href");
  assert.ok(markdownHref?.includes(state.missionId), "mission Markdown export link points at active mission");
  assert.ok(jsonHref?.includes(state.missionId), "mission JSON export link points at active mission");
  const exportedMission = await browserGetJson(page, new URL(jsonHref, baseUrl).href);
  assert.equal(exportedMission.id, state.missionId);
  const exportedMissionMarkdown = await browserGetText(page, new URL(markdownHref, baseUrl).href);
  assert.match(exportedMissionMarkdown, /Mode:\s*Sandbox|sandbox/i);

  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForFunction((projectId) => document.querySelector("#project-select")?.value === projectId, state.projectId);
  await page.locator("#nav-answers").click();
  await page.waitForSelector("#view-answers:not([hidden])");
  await page.waitForFunction((expected) => document.querySelector("#selected-brand-label")?.textContent?.includes(expected), brand);

  const missionPostsBeforeReportOpen = requests.filter((request) => request.method === "POST" && request.url.endsWith("/api/missions")).length;
  await page.locator("#nav-reports").click();
  await page.waitForSelector("#view-reports:not([hidden])");
  await page.waitForFunction((projectId) => document.querySelector("#reports-project-select")?.value === projectId, state.projectId);
  await page.waitForFunction((expected) => document.querySelector("#mission-list")?.textContent?.includes(expected), brand);
  await page.locator("#mission-list button").filter({ hasText: brand }).first().click();
  await page.waitForSelector("#view-answers:not([hidden])");
  assert.equal(requests.filter((request) => request.method === "POST" && request.url.endsWith("/api/missions")).length, missionPostsBeforeReportOpen, "opening a saved report uses GET only");
  assert.equal((await page.locator("#decision-note").inputValue()), `E2E decision saved for ${brand}`);
  await screenshot(page, "mission-report-reopened");
});

test("navigation, validation, key dialog cancel, and mobile layout remain safe", async () => {
  await page.setViewportSize({ width: 1024, height: 900 });
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#nav-answers").click();
  await page.waitForSelector("#view-answers:not([hidden])");
  const intermediateLayout = await page.evaluate(() => {
    const heading = document.querySelector("#answers-title")?.getBoundingClientRect();
    const textarea = document.querySelector("#mission-intent")?.getBoundingClientRect();
    const navItems = Array.from(document.querySelectorAll("#workspace-nav button")).map((item) => item.getBoundingClientRect().height);
    return {
      headingWidth: heading ? heading.width : 0,
      textareaTop: textarea ? textarea.top : -1,
      textareaBottom: textarea ? textarea.bottom : Infinity,
      maxNavItemHeight: navItems.length ? Math.max(...navItems) : Infinity,
      viewportHeight: window.innerHeight,
    };
  });
  assert.ok(intermediateLayout.headingWidth >= 200, `AI heading should not collapse to a narrow column at 1024px; got ${intermediateLayout.headingWidth}`);
  assert.ok(intermediateLayout.maxNavItemHeight <= 60, `desktop sidebar nav items should stay compact; got ${intermediateLayout.maxNavItemHeight}`);
  assert.ok(intermediateLayout.textareaTop >= 0 && intermediateLayout.textareaBottom <= intermediateLayout.viewportHeight, "buyer question textarea should be inside the first viewport after AI navigation");
  await assertNoHorizontalOverflow(page, "1024px AI view");

  await page.setViewportSize({ width: 1440, height: 960 });
  await page.locator("#nav-website").focus();
  await page.keyboard.press("Enter");
  assert.equal(await page.locator("#nav-website").getAttribute("aria-current"), "page");
  await page.locator("#nav-answers").focus();
  await page.keyboard.press("Enter");
  assert.equal(await page.locator("#nav-answers").getAttribute("aria-current"), "page");
  assert.equal(await page.locator("#skip-link").getAttribute("href"), "#answers-title");
  await page.locator("#skip-link").focus();
  await page.keyboard.press("Enter");
  await page.waitForFunction(() => document.activeElement?.id === "answers-title" || location.hash === "#answers-title");

  const configPostsBefore = requests.filter((request) => request.method === "POST" && request.url.endsWith("/api/config")).length;
  await page.locator("#configure-openai").click();
  await page.waitForFunction(() => document.querySelector("#openai-dialog")?.open === true);
  await page.locator("#close-dialog").click();
  await page.waitForFunction(() => document.querySelector("#openai-dialog")?.open === false);
  assert.equal(requests.filter((request) => request.method === "POST" && request.url.endsWith("/api/config")).length, configPostsBefore, "closing the key dialog must not submit a key");

  await page.locator("#nav-website").click();
  await page.locator("#scan-url").fill("http://127.0.0.1:1/private");
  const failingScanResponse = page.waitForResponse((response) => response.url().endsWith("/api/site-scans") && response.request().method() === "POST");
  await page.locator("#scan-button").click();
  const badScan = await failingScanResponse;
  assert.ok(badScan.status() >= 400, "private or invalid scan URL is rejected by the real API");
  await page.waitForFunction(() => document.querySelector("#scan-error")?.hidden === false);
  assert.match(await textContent(page.locator("#scan-error")), /url|invalid|website|host|private|loopback|local/i);
  assert.match(await textContent(page.locator("#scan-result")), /Scan-based fixes|Scan a website|quoteotter\.com/i, "inline scan errors should not wipe unrelated results unexpectedly");

  await page.locator("#nav-reports").click();
  await page.waitForSelector("#view-reports:not([hidden])");
  assert.equal(await page.locator("#toast").evaluate((node) => node.classList.contains("visible")), false, "navigating after an invalid scan clears transient toast visibility");
  await page.locator("#nav-website").click();
  await page.waitForSelector("#view-website:not([hidden])");
  assert.equal(await page.locator("#scan-error").evaluate((node) => node.hidden), false, "inline scan error persists when returning to Website");

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.evaluate(() => { const setup = document.querySelector("#brand-setup"); if (setup) setup.open = false; });
  await page.locator("#nav-answers").click();
  await page.waitForSelector("#view-answers:not([hidden])");
  const mobileQuestionBox = await page.locator("#mission-intent").boundingBox();
  assert.ok(mobileQuestionBox, "mobile AI buyer question textarea is rendered");
  assert.ok(mobileQuestionBox.y < 750, `mobile buyer question top should be findable before the fold; got ${mobileQuestionBox.y}`);
  assert.ok(mobileQuestionBox.y + mobileQuestionBox.height <= 844, `mobile buyer question bottom should fit in the first viewport; got ${mobileQuestionBox.y + mobileQuestionBox.height}`);
  await assertNoHorizontalOverflow(page, "mobile AI view");
  await page.locator("#nav-website").click();
  await assertNoHorizontalOverflow(page, "mobile website view");
  await page.locator("#nav-reports").click();
  await assertNoHorizontalOverflow(page, "mobile reports view");
  await screenshot(page, "mobile-reports");
});

test("real request log contains no paid-live mission and all browser errors stay clean", async () => {
  const missionCreates = requests.filter((request) => request.method === "POST" && request.url.endsWith("/api/missions"));
  assert.ok(missionCreates.length >= 1, "the E2E creates at least one sandbox mission through the real API");
  assert.equal(missionCreates.some((request) => {
    try { return JSON.parse(request.postData).mode === "live"; } catch { return false; }
  }), false, "the E2E must never create a live mission");
  assert.equal(requests.some((request) => request.url.includes("/api/site-scans") && request.method === "POST"), true, "the E2E creates a real website scan");
  assert.equal(requests.some((request) => request.url.includes("/api/site-scans/") && request.url.includes("format=json") && request.method === "GET"), true, "the E2E fetches persisted scan export JSON");
  assert.equal(requests.some((request) => request.url.includes("/api/missions/") && request.url.includes("format=json") && request.method === "GET"), true, "the E2E fetches persisted mission export JSON");
  await assertNoUnexpectedBrowserErrors();
});

let passed = 0;
const failures = [];
try {
  await waitForServer(baseUrl, stderr);
  if (serverExit) throw new Error(`server exited early: ${JSON.stringify(serverExit)} stderr=${stderr()}`);
  await setupBrowser();

  for (const { name, fn } of tests) {
    try {
      await fn();
      passed += 1;
      console.log(`PASS ${name}`);
    } catch (error) {
      const failureShot = page ? await screenshot(page, `failure-${name.replace(/[^a-z0-9]+/gi, "-").slice(0, 60)}`).catch(() => "<screenshot failed>") : "<no page>";
      failures.push({ name, error, screenshot: failureShot });
      console.error(`FAIL ${name}`);
      console.error(error.stack || error.message);
      break;
    }
  }
} finally {
  if (context) {
    const tracePath = path.join(artifactDir, "trace.zip");
    await context.tracing.stop({ path: tracePath }).catch(() => {});
  }
  if (browser) await browser.close().catch(() => {});
  if (server && server.exitCode === null && server.signalCode === null) {
    server.kill("SIGTERM");
    await Promise.race([
      new Promise((resolve) => server.once("exit", resolve)),
      sleep(2000),
    ]).catch(() => {});
    if (server.exitCode === null && server.signalCode === null) {
      server.kill("SIGKILL");
      await Promise.race([
        new Promise((resolve) => server.once("exit", resolve)),
        sleep(2000),
      ]).catch(() => {});
    }
  }
  server.stdout?.destroy();
  server.stderr?.destroy();
  fs.rmSync(dataDir, { recursive: true, force: true });
}

if (failures.length) {
  console.error(`\n${passed}/${tests.length} E2E tests passed`);
  console.error(`Artifacts: ${artifactDir}`);
  console.error(`Server stdout:\n${stdout().slice(-4000)}`);
  console.error(`Server stderr:\n${stderr().slice(-4000)}`);
  for (const failure of failures) {
    console.error(`Failure screenshot: ${failure.screenshot}`);
  }
  process.exit(1);
}

console.log(`\n${passed}/${tests.length} E2E tests passed`);
console.log(`Artifacts: ${artifactDir}`);
