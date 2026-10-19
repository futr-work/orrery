#!/usr/bin/env node
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import net from "node:net";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const artifacts = process.env.ORRERY_E2E_ARTIFACT_DIR || fs.mkdtempSync(path.join(os.tmpdir(), "orrery-native-review-e2e-"));
fs.mkdirSync(artifacts, { recursive: true });
const data = fs.mkdtempSync(path.join(os.tmpdir(), "orrery-native-review-data-"));
const imported = await import(pathToFileURL(process.env.PLAYWRIGHT_MODULE_PATH || "/Users/admin/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.js").href);
const { chromium } = imported.default || imported;
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const checks = [];
const errors = { console: [], page: [], server: [], external: [] };
const requests = [];
const unsafeQuote = '<img src=x onerror="window.__nativeXss=true">';
const nativeKinds = ["navigation_reachability", "precision_substantiation", "repeated_supporting_copy"];

async function waitFor(fn, label, timeout = 20_000) {
  const end = Date.now() + timeout;
  let last;
  while (Date.now() < end) {
    try { const result = await fn(); if (result) return result; } catch (error) { last = error; }
    await sleep(75);
  }
  throw new Error(`Timed out: ${label}${last ? ` (${last.message})` : ""}`);
}

const port = await new Promise((resolve, reject) => {
  const listener = net.createServer();
  listener.once("error", reject);
  listener.listen(0, "127.0.0.1", () => { const value = listener.address().port; listener.close(() => resolve(value)); });
});
const origin = `http://127.0.0.1:${port}`;
const server = spawn("python3", ["tests/native_scan_fixture_server.py", "--port", String(port), "--data-dir", data], {
  cwd: root, stdio: ["ignore", "pipe", "pipe"],
  env: { ...process.env, OPENAI_API_KEY: "", NVIDIA_API_KEY: "", ORRERY_TEST_MODE: "1" },
});
let serverLog = "";
for (const stream of [server.stdout, server.stderr]) {
  stream.setEncoding("utf8"); stream.on("data", chunk => { serverLog = (serverLog + chunk).slice(-60_000); });
}
let browser;
let page;
let report;

try {
  await waitFor(async () => {
    if (server.exitCode !== null) throw new Error(`Fixture exited ${server.exitCode}: ${serverLog}`);
    return (await fetch(origin + "/api/bootstrap")).ok;
  }, "native fixture readiness");
  try { browser = await chromium.launch({ headless: true }); }
  catch (error) {
    const chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
    if (!fs.existsSync(chrome)) throw error;
    browser = await chromium.launch({ headless: true, executablePath: chrome });
  }
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, acceptDownloads: true });
  await context.route("**/*", async route => {
    const url = route.request().url();
    if (url.startsWith(origin + "/")) return route.continue();
    errors.external.push(url);
    return route.abort("blockedbyclient");
  });
  context.on("page", item => {
    item.on("console", message => { if (message.type() === "error") errors.console.push(message.text()); });
    item.on("pageerror", error => errors.page.push(error.stack || error.message));
  });
  context.on("request", request => requests.push({ method: request.method(), url: request.url() }));
  context.on("response", response => { if (response.status() >= 500) errors.server.push(`${response.status()} ${response.url()}`); });
  page = await context.newPage();
  const id = value => page.locator(`#${value}`);
  async function json(url) {
    const response = await context.request.get(origin + url);
    assert.ok(response.ok(), `${url}: ${response.status()} ${await response.text()}`);
    return response.json();
  }
  async function noClipping(target, label) {
    const metrics = await target.evaluate(() => ({ width: document.documentElement.clientWidth, document: document.documentElement.scrollWidth, body: document.body.scrollWidth }));
    assert.ok(Math.max(metrics.document, metrics.body) - metrics.width <= 2, `${label} document overflow: ${JSON.stringify(metrics)}`);
  }
  async function openAllActions() {
    const summary = page.locator("#scan-result details > summary").filter({ hasText: "Additional recommended actions" });
    if (await summary.count() && !await summary.locator("..").evaluate(node => node.open)) await summary.click();
  }
  const before = await json("/__fixture/state");
  const scanUrl = `/api/site-scans/${before.complete_id}`;
  const saved = await json(scanUrl);
  const review = saved.recommendations.deep_review;
  assert.deepEqual(review.findings.map(item => item.kind).sort(), [...nativeKinds].sort(), "fixture produces exactly the three native review types");
  assert.equal(review.summary.finding_count, 3);
  assert.equal(review.coverage.navigation.reachable_pages, 15);
  assert.equal(review.coverage.navigation.unreachable_pages, 2);
  assert.equal(review.summary.repeated_template_families, 1);
  assert.equal(review.summary.precision_claim_pages, 1);
  assert.equal(review.families[0].page_count, 12);
  assert.equal(saved.recommendations.actions.length, 3, "native proposals reach the prioritized recommendation list");

  await page.goto(origin, { waitUntil: "domcontentloaded" });
  await id("nav-reports").click();
  const savedCard = page.locator(`.saved-scan-card:has(button[data-scan-id="${before.complete_id}"])`);
  await savedCard.waitFor({ state: "visible" });
  assert.match(await savedCard.innerText(), /17 pages checked/);
  assert.match(await savedCard.innerText(), /View findings/);
  assert.match(await id("mission-list").innerText(), /No AI answer research saved.*website scan findings and reports are available above/s);
  const directReport = savedCard.getByRole("link", { name: /^Read report for/ });
  assert.equal(await directReport.getAttribute("href"), `${scanUrl}/export?format=html`);
  const directPopup = context.waitForEvent("page");
  await directReport.click();
  report = await directPopup;
  await report.waitForLoadState("domcontentloaded");
  assert.equal(report.url(), origin + scanUrl + "/export?format=html");
  assert.match(await report.locator("body").innerText(), /What Orrery checked/);
  await report.close(); report = undefined;
  checks.push("Saved reports exposes a direct native HTML report and explains empty AI research without requiring a scan click");
  for (const width of [1280, 390, 320]) {
    await page.setViewportSize({ width, height: 900 });
    await noClipping(page, `Saved reports ${width}px`);
    await directReport.scrollIntoViewIfNeeded();
    assert.equal(await directReport.isVisible(), true);
    await page.screenshot({ path: path.join(artifacts, `saved-reports-${width}.png`), fullPage: false });
  }
  await page.setViewportSize({ width: 1280, height: 900 });
  await savedCard.locator("button").click();
  await waitFor(async () => await page.evaluate(() => document.activeElement?.id === "scan-result" && Math.abs(document.querySelector("#scan-result").getBoundingClientRect().top - 20) < 5), "saved findings receive focus and scroll into view");
  assert.equal(await id("view-website").isVisible(), true);
  checks.push("View findings opens the recorded scan and puts keyboard focus and viewport on results, without new work");
  await id("nav-website").click();
  await page.locator(".scan-analysis-depth").waitFor({ state: "visible" });
  await id("load-scan-history").click();
  await page.locator("#scan-history button").filter({ hasText: "https://native-review.example/" }).click();
  await page.locator(".scan-analysis-depth").waitFor({ state: "visible" });
  const navigation = page.locator('[data-analysis-area="navigation"]');
  assert.match(await navigation.innerText(), /15 reachable.*2 disconnected/s);
  assert.match(await navigation.innerText(), /Complete saved link graph/);
  assert.match(await page.locator('[data-analysis-area="metadata"]').innerText(), /17 pages checked/);
  assert.match(await page.locator('[data-analysis-area="content"]').innerText(), /17 pages reviewed/);
  const notRun = await page.locator(".scan-analysis-not-run").innerText();
  for (const subject of ["JavaScript rendering", "Google indexing", "Live answer-engine visibility", "semantic contradiction"]) assert.ok(notRun.includes(subject), `unchecked area disclosed: ${subject}`);
  assert.equal(await page.locator(".scan-analysis-not-run .good, .scan-analysis-not-run .success, .scan-analysis-not-run .status-pass").count(), 0, "untested areas cannot display successful status");
  await openAllActions();
  for (const finding of review.findings) await page.getByRole("heading", { name: finding.title, exact: true }).waitFor({ state: "visible" });
  const precision = page.locator("#scan-result .action-card").filter({ has: page.getByRole("heading", { name: review.findings.find(item => item.kind === "precision_substantiation").title, exact: true }) });
  await precision.locator("summary").filter({ hasText: "More evidence" }).click();
  assert.ok((await precision.innerText()).includes(unsafeQuote), "captured source quote is visible as literal text");
  assert.equal(await precision.locator("img").count(), 0);
  assert.equal(await page.evaluate(() => window.__nativeXss), undefined);
  checks.push("Saved scan shows captured reachability, three native review proposals, and explicitly untested areas");

  const refreshStart = requests.length;
  const [refreshResponse] = await Promise.all([
    page.waitForResponse(response => response.url() === origin + scanUrl && response.request().method() === "GET"),
    id("refresh-scan-analysis").click(),
  ]);
  assert.ok(refreshResponse.ok());
  await waitFor(async () => await id("refresh-scan-analysis").isEnabled(), "saved analysis refresh finishes");
  const refreshed = await refreshResponse.json();
  assert.deepEqual(refreshed.recommendations.analysis_depth, saved.recommendations.analysis_depth);
  assert.deepEqual(refreshed.recommendations.deep_review, review);
  assert.ok(requests.slice(refreshStart).some(item => item.url === origin + scanUrl));
  assert.ok(requests.slice(refreshStart).every(item => item.method === "GET"), "refresh issues GET requests only");
  assert.deepEqual(await json("/__fixture/state"), before, "analysis refresh cannot mutate raw scans or start network capture");
  checks.push("Refresh analysis reuses the saved crawl through GET and preserves its raw record and analysis version");

  const [popup] = await Promise.all([context.waitForEvent("page"), page.getByRole("link", { name: "Readable report", exact: true }).click()]);
  report = popup;
  await report.waitForLoadState("domcontentloaded");
  assert.equal(report.url(), origin + scanUrl + "/export?format=html");
  await report.getByRole("heading", { name: "Prioritized actions", exact: true }).waitFor({ state: "visible" });
  for (const finding of review.findings) await report.getByRole("heading", { name: finding.title, exact: true }).waitFor({ state: "visible" });
  assert.equal(await report.locator("script").count(), 0, "readable report is script-free");
  assert.equal(await report.locator("img").count(), 0, "source quote markup stays escaped in the report");
  assert.ok((await report.locator("body").textContent()).includes(unsafeQuote));
  const htmlResponse = await context.request.get(report.url());
  assert.match(htmlResponse.headers()["content-security-policy"], /default-src 'none'/);
  assert.match(htmlResponse.headers()["content-security-policy"], /form-action 'none'/);
  const html = await htmlResponse.text();
  assert.ok(html.includes("&lt;img"));
  assert.doesNotMatch(html, /<script\b|<img\b/i);
  fs.writeFileSync(path.join(artifacts, "readable-report.html"), html);
  checks.push("Readable report opens Orrery's actual HTML export with prioritized actions, escaped evidence, and restrictive CSP");

  const [jsonDownload] = await Promise.all([page.waitForEvent("download"), page.getByRole("link", { name: "JSON", exact: true }).click()]);
  const jsonPath = path.join(artifacts, "scan-export.json");
  await jsonDownload.saveAs(jsonPath);
  const exported = JSON.parse(fs.readFileSync(jsonPath, "utf8"));
  assert.deepEqual(exported.recommendations.deep_review, review);
  assert.deepEqual(exported.recommendations.analysis_depth, saved.recommendations.analysis_depth);
  const [markdownDownload] = await Promise.all([page.waitForEvent("download"), page.getByRole("link", { name: "Markdown", exact: true }).click()]);
  const markdownPath = path.join(artifacts, "scan-export.md");
  await markdownDownload.saveAs(markdownPath);
  const markdown = fs.readFileSync(markdownPath, "utf8");
  assert.ok(markdown.includes(`Analysis version: ${review.version}`));
  assert.match(markdown, /reachable: 15; disconnected: 2/);
  for (const finding of review.findings) assert.ok(markdown.includes("### " + finding.title));
  assert.ok((await report.locator("body").innerText()).includes(`Analysis version: ${review.version}`));
  checks.push("Real Markdown and JSON downloads preserve the same native analysis version, counts, and proposals");

  for (const width of [1280, 390, 320]) {
    await page.setViewportSize({ width, height: 900 });
    await report.setViewportSize({ width, height: 900 });
    await noClipping(page, `${width}px native analysis UI`);
    await noClipping(report, `${width}px readable report`);
    for (const locator of [page.locator(".scan-analysis-depth"), id("refresh-scan-analysis"), page.getByRole("link", { name: "Readable report", exact: true })]) {
      const box = await locator.boundingBox();
      assert.ok(box && box.x >= 0 && box.x + box.width <= width + 1, `${width}px analysis card or export action fits viewport: ${JSON.stringify(box)}`);
    }
    await id("refresh-scan-analysis").focus();
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: "instant" }));
    await page.screenshot({ path: path.join(artifacts, `native-first-viewport-${width}.png`) });
    await page.locator(".scan-analysis-depth").evaluate(node => node.scrollIntoView({ behavior: "instant", block: "start" }));
    await page.screenshot({ path: path.join(artifacts, `native-analysis-depth-${width}.png`) });
    await page.locator(".scan-analysis-not-run").evaluate(node => node.scrollIntoView({ behavior: "instant", block: "center" }));
    await page.screenshot({ path: path.join(artifacts, `native-untested-areas-${width}.png`) });
    await report.screenshot({ path: path.join(artifacts, `native-readable-report-${width}.png`), fullPage: true });
  }
  checks.push("Native analysis cards and readable reports fit 1280px, 390px, and 320px viewports");

  await page.setViewportSize({ width: 1280, height: 900 });
  await id("scan-url").fill("");
  await id("load-scan-history").click();
  await page.locator("#scan-history button").filter({ hasText: "https://partial.native-review.example/" }).click();
  await waitFor(async () => /Unknown/.test(await navigation.innerText()), "partial scan exposes unknown navigation coverage");
  assert.match(await navigation.innerText(), /unknown reachable.*unknown disconnected/s);
  assert.doesNotMatch(await navigation.innerText(), /Complete saved link graph/);
  assert.match(await id("scan-result").innerText(), /request limit|Request budget|max_requests/i);
  const partial = await json(`/api/site-scans/${before.partial_id}`);
  assert.equal(partial.recommendations.deep_review.coverage.navigation.status, "unknown");
  assert.equal(partial.recommendations.deep_review.findings.some(item => item.kind === "navigation_reachability"), false);
  assert.deepEqual(await json("/__fixture/state"), before, "all review/export interactions preserve raw scan records");
  assert.ok(requests.every(item => item.method === "GET"), "native review never creates a scan or model request");
  assert.deepEqual(errors, { console: [], page: [], server: [], external: [] });
  checks.push("Stopped partial crawl remains unknown and all product review actions stay read-only and offline");
  fs.writeFileSync(path.join(artifacts, "native-review-results.json"), JSON.stringify({ status: "pass", checks, errors, version: review.version, summary: review.summary, requests }, null, 2));
  console.log(`PASS ${checks.length} native scan review browser scenarios`);
  for (const check of checks) console.log("  " + check);
  console.log(`Artifacts: ${artifacts}`);
} catch (error) {
  if (page) await page.screenshot({ path: path.join(artifacts, "native-review-failure.png"), fullPage: true }).catch(() => {});
  fs.writeFileSync(path.join(artifacts, "native-review-results.json"), JSON.stringify({ status: "fail", checks, errors, error: error.stack || error.message, server_log: serverLog }, null, 2));
  throw error;
} finally {
  if (browser) await browser.close().catch(() => {});
  if (server.exitCode === null && server.signalCode === null) {
    server.kill("SIGTERM");
    await Promise.race([new Promise(resolve => server.once("exit", resolve)), sleep(2000)]);
    if (server.exitCode === null && server.signalCode === null) server.kill("SIGKILL");
  }
  fs.rmSync(data, { recursive: true, force: true });
}
