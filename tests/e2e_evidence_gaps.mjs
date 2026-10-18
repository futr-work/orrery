#!/usr/bin/env node
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import net from "node:net";
import { fileURLToPath, pathToFileURL } from "node:url";

// A private seeded server and fresh Chromium context exercise the real UI and API.
// No logged-in browser, external fetch, model provider, or production data is used.
const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const playwrightPath = process.env.PLAYWRIGHT_MODULE_PATH || "/Users/admin/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.js";
const playwright = await import(pathToFileURL(playwrightPath).href);
const { chromium } = playwright.default || playwright;
const artifactDir = process.env.ORRERY_E2E_ARTIFACT_DIR || fs.mkdtempSync(path.join(os.tmpdir(), "orrery-evidence-gaps-e2e-"));
fs.mkdirSync(artifactDir, { recursive: true });
const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "orrery-evidence-gaps-data-"));
const targetUrl = "https://quoteotter.example/read/home-insurance-quotes/";
const criterion = "Verify licensed carrier coverage before requesting a home insurance quote";
const sharedQuote = "Carrier comparison methodology lists the coverage limits and exclusions used in this review.";
const unsafeQuote = '<img src=x onerror="window.__evidenceXss = true"> Sponsored claims require verification.';
const sourceDate = "2026-10-18T09:15:00-07:00";
const results = [];
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

async function freePort() {
  return new Promise((resolve, reject) => {
    const listener = net.createServer();
    listener.once("error", reject);
    listener.listen(0, "127.0.0.1", () => {
      const { port } = listener.address();
      listener.close(() => resolve(port));
    });
  });
}

function collect(stream) {
  let tail = "";
  stream.setEncoding("utf8");
  stream.on("data", chunk => { tail = (tail + chunk).slice(-60_000); });
  return () => tail;
}

async function waitFor(predicate, label, timeout = 15_000) {
  let lastError;
  const until = Date.now() + timeout;
  while (Date.now() < until) {
    try { const result = await predicate(); if (result) return result; }
    catch (error) { lastError = error; }
    await sleep(80);
  }
  throw new Error(`Timed out: ${label}${lastError ? `: ${lastError.message}` : ""}`);
}

async function launchBrowser() {
  try { return await chromium.launch({ headless: true }); }
  catch (error) {
    const executablePath = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
    if (!fs.existsSync(executablePath)) throw error;
    return chromium.launch({ headless: true, executablePath });
  }
}

const port = await freePort();
const baseUrl = `http://127.0.0.1:${port}`;
const server = spawn("python3", ["tests/worker_fixture_server.py", "--port", String(port), "--data-dir", dataDir], {
  cwd: repoRoot,
  env: { ...process.env, OPENAI_API_KEY: "", NVIDIA_API_KEY: "", ORRERY_TEST_MODE: "1" },
  stdio: ["ignore", "pipe", "pipe"],
});
const stdout = collect(server.stdout);
const stderr = collect(server.stderr);
let browser;
let page;
const errors = { console: [], page: [], server: [] };

try {
  await waitFor(async () => {
    if (server.exitCode !== null) throw new Error(`Fixture exited ${server.exitCode}: ${stderr()}`);
    return (await fetch(`${baseUrl}/api/bootstrap`)).ok;
  }, "isolated fixture readiness", 20_000);
  browser = await launchBrowser();
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  page = await context.newPage();
  page.on("console", message => { if (message.type() === "error") errors.console.push(message.text()); });
  page.on("pageerror", error => errors.page.push(error.stack || error.message));
  page.on("response", response => { if (response.status() >= 500) errors.server.push(`${response.status()} ${response.url()}`); });
  const id = name => page.locator(`#${name}`);
  const row = gapId => page.locator(`[data-evidence-gap="${gapId}"]`);
  const savedGapUrl = projectId => `${baseUrl}/api/projects/${projectId}/workers/evidence-gaps`;
  async function getJson(url) {
    const response = await page.request.get(url);
    assert.ok(response.ok(), `GET ${url}: ${response.status()} ${await response.text()}`);
    return response.json();
  }
  async function actWithPost(action, suffix) {
    const [response] = await Promise.all([
      page.waitForResponse(response => response.request().method() === "POST" && response.url().endsWith(suffix)),
      action(),
    ]);
    assert.ok(response.ok(), `POST ${suffix}: ${response.status()} ${await response.text()}`);
    return response.json();
  }
  async function field(name, value) {
    await id(name).waitFor({ state: "visible" });
    if (await id(name).evaluate(node => node.tagName === "SELECT")) await id(name).selectOption(value);
    else await id(name).fill(value);
  }
  async function fillGap(values = {}) {
    for (const [name, value] of Object.entries({
      "evidence-target-url": targetUrl,
      "evidence-buyer-intent": "Compare home insurance coverage before requesting a quote",
      "evidence-criterion": criterion,
      "evidence-claim": "QuoteOtter compares licensed carrier quote coverage",
      "evidence-qualification": "A dated methodology or verified carrier comparison is still required",
      "evidence-type": "comparison",
      ...values,
    })) await field(name, value);
  }
  async function addSource(values) {
    const before = await page.locator("[data-evidence-source]").count();
    await id("evidence-add-source").click();
    await waitFor(async () => await page.locator("[data-evidence-source]").count() === before + 1, "new source card");
    const source = page.locator("[data-evidence-source]").nth(before);
    for (const [key, value] of Object.entries(values)) {
      const control = source.locator(`[data-source-field="${key}"]`);
      if (!await control.isVisible()) await source.locator("details summary").click();
      if (await control.evaluate(node => node.tagName === "SELECT")) await control.selectOption(value);
      else await control.fill(value);
    }
  }
  async function noOverflow(label) {
    const sizes = await page.evaluate(() => ({
      viewport: document.documentElement.clientWidth,
      document: document.documentElement.scrollWidth,
      body: document.body.scrollWidth,
    }));
    assert.ok(Math.max(sizes.document, sizes.body) - sizes.viewport <= 2, `${label}: horizontal overflow ${JSON.stringify(sizes)}`);
  }
  async function selectBrand(projectId) {
    if (await id("growth-project-select").inputValue() !== projectId) {
      await Promise.all([
        page.waitForResponse(response => response.request().method() === "GET" && response.url() === savedGapUrl(projectId)),
        id("growth-project-select").selectOption(projectId),
      ]);
    }
    await waitFor(async () => await id("growth-project-select").inputValue() === projectId, "brand selection");
    await waitFor(async () => !/Loading Improve pages/.test(await id("growth-status").textContent()), "brand data renders");
    await id("evidence-gap-panel").waitFor({ state: "visible" });
  }
  async function refresh() {
    const projectId = await id("growth-project-select").inputValue();
    await Promise.all([
      page.waitForResponse(response => response.request().method() === "GET" && response.url() === savedGapUrl(projectId)),
      id("growth-refresh").click(),
    ]);
    await waitFor(async () => !/Loading Improve pages/.test(await id("growth-status").textContent()), "refreshed data renders");
  }
  async function prepareBrief(gapId) {
    const reply = await actWithPost(() => page.locator(`[data-brief-gap="${gapId}"]`).click(), `/evidence-gaps/${gapId}/brief`);
    const brief = reply.brief || reply;
    await id("worker-brief-panel").waitFor({ state: "visible" });
    await waitFor(async () => await id("worker-brief-select").inputValue() === brief.id, "evidence brief selected after the worker refresh");
    await waitFor(async () => await page.locator(`[data-brief-gap="${gapId}"]`).isEnabled(), "evidence brief action finishes");
    return reply;
  }

  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await id("nav-improve").click();
  const bootstrap = await getJson(`${baseUrl}/api/bootstrap`);
  const project = bootstrap.projects.find(item => item.domain === "quoteotter.example");
  const otherProject = bootstrap.projects.find(item => item.id !== project?.id);
  assert.ok(project && otherProject, "fixture contains distinct brands");
  await selectBrand(project.id);
  await id("evidence-add-criterion").click();
  await fillGap();
  assert.equal(await page.locator("[data-evidence-source]").count(), 0, "new criterion can start without sources");
  await actWithPost(() => id("evidence-save").click(), "/workers/evidence-gaps");
  const initial = await getJson(savedGapUrl(project.id));
  assert.equal(initial.gaps.length, 1);
  const gap = initial.gaps[0];
  assert.equal(gap.criterion, criterion);
  assert.deepEqual(gap.sources, []);
  await row(gap.id).waitFor({ state: "visible" });
  assert.match(await row(gap.id).innerText(), /missing|no evidence|no sources|0 declared sources/i, "missing evidence is visible");
  assert.match(await row(gap.id).innerText(), /publisher|independent/i, "publisher-fit evidence is visible");
  results.push("A zero-source buyer criterion saves and exposes missing evidence and publisher fit");

  await prepareBrief(gap.id);
  const briefId = await id("worker-brief-select").inputValue();
  assert.ok(briefId, "brief is selected in the existing worker panel");
  const briefUrl = `${baseUrl}/api/projects/${project.id}/workers/briefs/${briefId}`;
  const firstBrief = await getJson(briefUrl);
  assert.ok(firstBrief.evidence_request, "worker brief freezes its evidence request");
  assert.ok(firstBrief.measurement?.cycle_id, "worker brief links a measurement cycle");
  assert.match(JSON.stringify(firstBrief.evidence_request), new RegExp(gap.id));
  assert.match(JSON.stringify(firstBrief.evidence_request), /Verify licensed carrier coverage/);
  const frozenRequest = structuredClone(firstBrief.evidence_request);
  await prepareBrief(gap.id);
  assert.equal(await id("worker-brief-select").inputValue(), briefId, "repeated action for the same version reuses the brief");
  const workers = await getJson(`${baseUrl}/api/projects/${project.id}/workers`);
  assert.equal(workers.briefs.filter(item => item.id === briefId).length, 1);
  assert.equal(workers.briefs.length, 1, "repeated evidence brief action cannot add duplicate briefs");
  results.push("Evidence brief freezes the request, links measurement, and reuses same-version preparation");

  await page.locator(`[data-edit-gap="${gap.id}"]`).click();
  await field("evidence-claim", "Unsaved carrier-comparison draft survives refresh");
  await refresh();
  assert.equal(await id("evidence-claim").inputValue(), "Unsaved carrier-comparison draft survives refresh");
  await selectBrand(otherProject.id);
  await waitFor(async () => await row(gap.id).count() === 0, "other brand hides the first brand's gap");
  assert.equal((await getJson(savedGapUrl(otherProject.id))).gaps.length, 0);
  assert.equal(await id("worker-brief-select").inputValue().catch(() => ""), "", "other brand has no selected evidence brief");
  await id("evidence-add-criterion").click();
  await field("evidence-criterion", "Other brand isolated draft");
  await selectBrand(project.id);
  await id("evidence-gap-form").waitFor({ state: "visible" });
  assert.equal(await id("evidence-claim").inputValue(), "Unsaved carrier-comparison draft survives refresh");
  assert.equal(await id("evidence-criterion").inputValue(), criterion);
  await selectBrand(otherProject.id);
  assert.equal(await id("evidence-criterion").inputValue(), "Other brand isolated draft");
  await selectBrand(project.id);
  results.push("Unrelated refresh preserves unsaved edits; brand switches isolate and recover each draft");

  await addSource({ source_url: "https://review-one.example/carriers", supporting_quote: sharedQuote, relationship: "unknown", stance: "support", date: sourceDate });
  await addSource({ source_url: "https://sponsor.example/carriers", supporting_quote: unsafeQuote, relationship: "sponsored", stance: "support" });
  await actWithPost(() => id("evidence-save").click(), "/workers/evidence-gaps");
  const declaredOnly = (await getJson(savedGapUrl(project.id))).gaps[0];
  assert.equal(declaredOnly.metrics.independent_editorial_groups, 0, "unknown and sponsored evidence never becomes independent editorial evidence");
  assert.match(await row(gap.id).innerText(), /0 declared independent editorial groups/i);
  await page.locator(`[data-edit-gap="${gap.id}"]`).click();
  await field("evidence-qualification", "Independent methodology and a full source timestamp are still required");
  await actWithPost(() => id("evidence-save").click(), "/workers/evidence-gaps");
  const unrelatedEdit = (await getJson(savedGapUrl(project.id))).gaps[0];
  assert.equal(unrelatedEdit.sources[0].date, sourceDate, "changing only criterion qualification preserves the complete source ISO datetime and offset");
  await page.locator(`[data-edit-gap="${gap.id}"]`).click();
  await addSource({ source_url: "https://review-two.example/carriers", supporting_quote: sharedQuote, relationship: "independent_editorial", stance: "support" });
  await actWithPost(() => id("evidence-save").click(), "/workers/evidence-gaps");
  const updated = (await getJson(savedGapUrl(project.id))).gaps[0];
  assert.ok(updated.version > gap.version, "saving changed sources creates a new version");
  assert.equal(updated.sources.length, 3);
  assert.equal(updated.sources[0].relationship, "unknown");
  assert.equal(updated.sources[0].date, sourceDate, "source datetime retains its complete timezone across another source edit");
  assert.equal(updated.sources[1].relationship, "sponsored");
  assert.equal(updated.sources[2].relationship, "independent_editorial");
  assert.equal(updated.sources[1].supporting_quote, unsafeQuote);
  assert.equal(updated.metrics.source_count, 3);
  assert.equal(updated.metrics.distinct_declared_groups, 2, "identical quotes across domains count as a single declared group");
  assert.equal(updated.metrics.independent_editorial_groups, 1, "only the explicitly independent editorial source contributes an independent group");
  assert.ok(updated.metrics.groups.some(group => group.source_indexes.includes(0) && group.source_indexes.includes(2)), "syndicated quote sources retain one group");
  const oldBrief = await getJson(briefUrl);
  assert.equal(oldBrief.applicability.status, "stale", "edited gap invalidates its previous worker brief");
  assert.deepEqual(oldBrief.evidence_request, frozenRequest, "old brief retains the frozen original request");
  assert.equal(oldBrief.measurement.cycle_id, firstBrief.measurement.cycle_id, "old measurement linkage remains in history");
  results.push("Source edits create a new version while the stale brief preserves its evidence request and measurement history");

  await page.reload({ waitUntil: "domcontentloaded" });
  await id("nav-improve").click();
  await selectBrand(project.id);
  await row(gap.id).waitFor({ state: "visible" });
  assert.equal((await getJson(savedGapUrl(project.id))).gaps[0].version, updated.version, "saved version survives page reload");
  await page.locator(`[data-edit-gap="${gap.id}"]`).click();
  assert.equal(await page.locator('[data-source-field="supporting_quote"]').nth(1).inputValue(), unsafeQuote);
  assert.equal(await page.locator("#evidence-gap-panel img").count(), 0, "quote text never becomes image markup");
  assert.equal(await page.evaluate(() => window.__evidenceXss), undefined, "quote markup cannot execute");
  await id("evidence-cancel").click();
  await prepareBrief(gap.id);
  const nextBriefId = await id("worker-brief-select").inputValue();
  assert.notEqual(nextBriefId, briefId, "new gap version receives a new brief");
  const nextBrief = await getJson(`${baseUrl}/api/projects/${project.id}/workers/briefs/${nextBriefId}`);
  assert.notEqual(nextBrief.measurement.cycle_id, firstBrief.measurement.cycle_id);
  assert.match(JSON.stringify(nextBrief.evidence_request), /Sponsored claims require verification/);
  await id("worker-evidence-request").locator("details summary").click();
  assert.ok((await id("worker-evidence-request").innerText()).includes(unsafeQuote), "frozen source quote renders as exact text");
  assert.equal(await page.locator("#worker-evidence-request img").count(), 0);
  assert.equal(await page.evaluate(() => window.__evidenceXss), undefined);
  await prepareBrief(gap.id);
  assert.equal(await id("worker-brief-select").inputValue(), nextBriefId);
  const briefHistory = await getJson(`${baseUrl}/api/projects/${project.id}/workers`);
  assert.equal(briefHistory.briefs.length, 2, "versioned preparation preserves exactly the old and new briefs");
  await id("worker-brief-select").selectOption(briefId);
  assert.match(await id("worker-brief-panel").innerText(), /stale|changed/i, "old brief shows its invalidation reason");
  await id("worker-brief-select").selectOption(nextBriefId);
  results.push("Reload retains sources, quotes stay inert text, and a new version prepares a distinct brief with preserved history");

  const refreshPosts = [];
  const recordPost = request => { if (request.method() === "POST") refreshPosts.push(request.url()); };
  page.on("request", recordPost);
  await refresh();
  page.off("request", recordPost);
  assert.deepEqual(refreshPosts, [], "refresh cannot save drafts or generate briefs");
  for (const width of [1280, 390, 320]) {
    await page.setViewportSize({ width, height: width === 1280 ? 900 : 844 });
    await noOverflow(`${width}px evidence list and worker panel`);
    if (width < 680) {
      const button = await row(gap.id).locator(`[data-brief-gap="${gap.id}"]`).boundingBox();
      assert.ok(button && button.width > 0 && button.x >= 0 && button.x + button.width <= width, `${width}px evidence brief action fits without horizontal scrolling: ${JSON.stringify(button)}`);
    }
    await page.evaluate(() => window.scrollTo({ top: 0, left: 0, behavior: "instant" }));
    await page.screenshot({ path: path.join(artifactDir, `evidence-first-viewport-${width}.png`), fullPage: false });
    await id("evidence-gap-panel").evaluate(node => node.scrollIntoView({ behavior: "instant", block: "start" }));
    await id("evidence-gap-list").evaluate(node => { node.scrollLeft = 0; });
    await page.screenshot({ path: path.join(artifactDir, `evidence-panel-${width}.png`), fullPage: false });
    if (width < 680) {
      await row(gap.id).screenshot({ path: path.join(artifactDir, `evidence-row-${width}.png`) });
      await row(gap.id).locator(`[data-brief-gap="${gap.id}"]`).evaluate(node => node.scrollIntoView({ behavior: "instant", block: "center" }));
      await page.screenshot({ path: path.join(artifactDir, `evidence-action-${width}.png`), fullPage: false });
    }
    await page.locator(`[data-edit-gap="${gap.id}"]`).click();
    await noOverflow(`${width}px evidence source editor`);
    await id("evidence-cancel").click();
  }
  results.push("Read-only refresh and desktop, 390px, and 320px list/editor layouts work without overflow");
  assert.deepEqual(errors, { console: [], page: [], server: [] }, "browser console, page, and unexpected server errors stay empty");
  fs.writeFileSync(path.join(artifactDir, "evidence-gaps-results.json"), JSON.stringify({ status: "pass", checks: results, errors, gap: updated, brief_ids: [briefId, nextBriefId] }, null, 2));
  console.log(`PASS ${results.length} evidence-gap browser scenarios`);
  for (const result of results) console.log(`  ${result}`);
  console.log(`Artifacts: ${artifactDir}`);
} catch (error) {
  if (page) {
    await page.screenshot({ path: path.join(artifactDir, "evidence-failure.png"), fullPage: true }).catch(() => {});
    fs.writeFileSync(path.join(artifactDir, "evidence-failure.html"), await page.content().catch(() => ""));
  }
  fs.writeFileSync(path.join(artifactDir, "evidence-gaps-results.json"), JSON.stringify({ status: "fail", checks: results, errors, error: error.stack || error.message, server_stdout: stdout(), server_stderr: stderr() }, null, 2));
  throw error;
} finally {
  if (browser) await browser.close().catch(() => {});
  if (server.exitCode === null && server.signalCode === null) {
    server.kill("SIGTERM");
    await Promise.race([new Promise(resolve => server.once("exit", resolve)), sleep(2000)]);
    if (server.exitCode === null && server.signalCode === null) server.kill("SIGKILL");
  }
  fs.rmSync(dataDir, { recursive: true, force: true });
}
