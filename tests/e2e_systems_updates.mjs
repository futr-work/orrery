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

  await expectVisible(byId(page, "growth-active-improvement").filter({ hasText: /Next action.*Review draft/s }), "active improvement next action");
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
  const checksPath = path.join(artifactDir, "interaction-checks.json");
  fs.writeFileSync(checksPath, JSON.stringify({ tasks: [{ name: "Estimate helper accepts input", steps: [{ action: "fill", selector: "#estimate-budget", value: "120" }, { action: "click", selector: "#estimate-calc" }], expect: [{ selector: "#estimate-result", text: "Input recorded: 120" }] }] }));
  const captured = spawnSync("node", ["scripts/capture_page.mjs", "--url", `${baseUrl}/worker-preview`, "--brief-file", briefPath, "--output", capturePath, "--allow-local", "--checks-file", checksPath], { cwd: repoRoot, encoding: "utf8", timeout: 120_000 });
  assert.equal(captured.status, 0, `${captured.stdout}\n${captured.stderr}`);
  await fill(page, "worker-render-json", fs.readFileSync(capturePath, "utf8"), "render packet");
  await page.locator("#worker-render-form button[type='submit']").click();
  await waitFor(async () => /Rendered proof passed/i.test(await byId(page, "growth-status").textContent()), { label: "render proof status" });

  assert.equal(await byId(page, "worker-approve").isDisabled(), true, "passing preview cannot auto-attest adequacy");
  for (const key of ["buyer_task_satisfied", "evidence_matches_claims", "cta_matches_goal"]) {
    await byId(page, `worker-adequacy-${key}`).check();
  }
  assert.equal(await byId(page, "worker-approve").isEnabled(), true, "explicit adequacy review enables approval");
  await click(page, "worker-approve", "Approve worker brief");
  await waitFor(async () => /approved/i.test(await byId(page, "growth-status").textContent()), { label: "worker approval status" });
  await fill(page, "worker-live-render-json", fs.readFileSync(capturePath, "utf8"), "preview rejected as live proof");
  await page.locator("#worker-live-render-form button[type='submit']").click();
  await waitFor(async () => /Live proof could not be imported.*exact approved target/i.test(await byId(page, "growth-status").textContent()), { label: "preview URL rejected for live proof" });
  // The fixture injects publication readback; this packet tests import mechanics only.
  // Its target binding is authored fixture data, not a claim of public browser observation.
  const liveFixture = JSON.parse(fs.readFileSync(capturePath, "utf8"));
  liveFixture.url = targetUrl;
  liveFixture.collector = "offline-authored-public-binding-fixture";
  for (const viewport of liveFixture.viewports) viewport.final_url = targetUrl;
  await fill(page, "worker-live-render-json", JSON.stringify(liveFixture), "offline live fixture packet");
  await page.locator("#worker-live-render-form button[type='submit']").click();
  await waitFor(async () => /Live functional proof imported/i.test(await byId(page, "growth-status").textContent()), { label: "separate live import" });
  await fill(page, "worker-published-date", "2026-09-21", "published date");
  await page.locator("#worker-publication-form button[type='submit']").click();
  await waitFor(async () => /Publication verified/i.test(await byId(page, "growth-status").textContent()), { label: "publication verified status" });
  await expectVisible(byId(page, "worker-brief-panel").filter({ hasText: /Publication: verified/i }), "verified publication panel");
  await expectVisible(byId(page, "worker-brief-panel").filter({ hasText: /operator-reported release date/i }), "measurement date basis");
  await click(page, "worker-open-measurement", "Review traffic and conversions");
  await waitFor(async () => /Opened the linked measurement cycle/i.test(await byId(page, "growth-status").textContent()), { label: "measurement opened status" });
  await expectVisible(byId(page, "growth-cycle-panel").filter({ hasText: /published/i }), "linked measurement cycle");
  assert.equal(await byId(page, "growth-revised-text").getAttribute("readonly"), "true", "worker-owned revision is read-only in its linked measurement cycle");
  assert.equal(await byId(page, "growth-approve").isDisabled(), true, "linked worker revision cannot be independently approved");
  await click(page, "growth-open-worker", "Open source worker revision");
  assert.equal(await byId(page, "worker-brief-select").inputValue(), briefId);

  const approved = await (await page.request.get(`${baseUrl}/api/projects/${project.id}/workers/briefs/${briefId}`)).json();
  assert.equal(approved.approval.adequacy_review.buyer_task_satisfied, true);
  const unchanged = JSON.stringify({ text: approved.draft.text, evidence_refs: approved.draft.evidence_refs });
  await fill(page, "worker-draft-text", unchanged, "unchanged draft retry");
  await page.locator("#worker-draft-form button[type='submit']").click();
  await waitFor(async () => await byId(page, "worker-draft-text").inputValue() === approved.draft.text, { label: "unchanged draft retry settles" });
  assert.match(await byId(page, "growth-status").textContent(), /Draft unchanged.*preserved/);
  const replay = await (await page.request.get(`${baseUrl}/api/projects/${project.id}/workers/briefs/${briefId}`)).json();
  assert.equal(replay.draft.version, approved.draft.version);
  assert.deepEqual(replay.approval, approved.approval);
  assert.deepEqual(replay.publication, approved.publication);
  assert.equal(replay.measurement.cycle_id, approved.measurement.cycle_id);
  await fill(page, "worker-draft-text", "Unsaved manual edit", "manual edit");
  await fill(page, "worker-live-render-json", "{broken capture", "live capture retry input");
  await page.locator("#worker-live-render-form button[type='submit']").click();
  await waitFor(async () => /Live proof could not be imported/i.test(await byId(page, "growth-status").textContent()), { label: "malformed live proof recovery" });
  assert.equal(await byId(page, "worker-live-render-json").inputValue(), "{broken capture");
  const growthRoute = `**/api/projects/${project.id}/growth`;
  await page.route(growthRoute, async route => {
    const response = await route.fetch();
    const payload = await response.json();
    for (const item of payload.opportunities || []) if (item.page_url === targetUrl) item.outcome_context = { ...item.outcome_context, latest_evaluation: { recommendation: "Investigate", reason: "Fixture adverse target observation" }, needs_attention: true, reason: "Fixture adverse target observation", next_action: "Review the target observation" };
    await route.fulfill({ response, json: payload });
  });
  const workersRoute = `**/api/projects/${project.id}/workers`;
  await page.route(workersRoute, async route => {
    const response = await route.fetch();
    const payload = await response.json();
    for (const item of payload.briefs || []) if (item.id === briefId) item.measurement = { ...item.measurement, sync_status: "conflict", reason: "Fixture linked revision differs from approved worker draft" };
    await route.fulfill({ response, json: payload });
  });
  await click(page, "growth-refresh");
  await expectVisible(byId(page, "growth-active-improvement").filter({ hasText: /Create a new worker revision.*human review/s }), "measurement conflict next action");
  assert.equal(await byId(page, "worker-reconcile").count(), 0, "conflict cannot be retried as a successful synchronization");
  await page.unroute(workersRoute);
  await page.route(workersRoute, async route => {
    const response = await route.fetch();
    const payload = await response.json();
    for (const item of payload.briefs || []) if (item.id === briefId) item.measurement = { ...item.measurement, sync_status: "pending", reason: "Injected fixture measurement link interruption" };
    await route.fulfill({ response, json: payload });
  });
  await click(page, "growth-refresh");
  await expectVisible(byId(page, "worker-reconcile"), "measurement sync recovery");
  const summary = await byId(page, "growth-active-improvement").innerText();
  assert.match(summary, /Recent outcome: Investigate/);
  assert.match(summary, /Fixture adverse target observation/);
  assert.match(summary, /Owner: Operator.*Evidence age:/s);
  assert.match(summary, new RegExp(approved.measurement.cycle_id));
  await page.unroute(workersRoute);
  await byId(page, "worker-reconcile").focus();
  const [syncResponse] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith(`/briefs/${briefId}/reconcile`) && response.request().method() === "POST"),
    page.keyboard.press("Enter"),
  ]);
  assert.equal(syncResponse.status(), 200, await syncResponse.text());
  const syncPayload = syncResponse.request().postDataJSON();
  assert.equal(syncPayload.expected_hash, approved.draft.hash);
  assert.equal(syncPayload.expected_version, approved.draft.version);
  await waitFor(async () => /Measurement link synchronized/i.test(await byId(page, "growth-status").textContent()), { label: "measurement reconciliation succeeds" });
  assert.equal(await byId(page, "worker-draft-text").inputValue(), "Unsaved manual edit", "measurement retry preserves manual draft edits");
  assert.notEqual(await page.evaluate(() => document.activeElement.tagName), "BODY", "sync retry restores keyboard focus");
  await page.route(workersRoute, async route => {
    const response = await route.fetch();
    const payload = await response.json();
    for (const item of payload.briefs || []) if (item.id === briefId) item.applicability = { ...item.applicability, status: "stale", change_types: ["target_page"], reasons: ["Fixture deployed target changed"], delivery_check_available: true, deployment_review_required: true };
    await route.fulfill({ response, json: payload });
  });
  await click(page, "growth-refresh");
  await expectVisible(byId(page, "worker-deployment-review"), "explicit deployed target review");
  assert.equal(await byId(page, "worker-deployment-review").isChecked(), false);
  assert.equal(await byId(page, "worker-import-live-proof").isDisabled(), true);
  assert.equal(await byId(page, "worker-verify-publication").isDisabled(), true);
  await byId(page, "worker-deployment-review").check();
  assert.equal(await byId(page, "worker-import-live-proof").isEnabled(), true);
  assert.equal(await byId(page, "worker-verify-publication").isEnabled(), true);
  assert.equal(await page.locator("#worker-draft-form button[type='submit']").isDisabled(), true, "delivery exception cannot advance draft work");
  assert.equal(await page.locator("#worker-render-form button[type='submit']").isDisabled(), true);
  assert.equal(await byId(page, "worker-approve").isDisabled(), true);
  const [deliveryResponse] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith(`/briefs/${briefId}/verify-publication`) && response.request().method() === "POST"),
    byId(page, "worker-verify-publication").click(),
  ]);
  assert.equal(deliveryResponse.request().postDataJSON().accept_deployment_change, true);
  assert.equal(deliveryResponse.request().postDataJSON().reviewer, "operator");
  assert.equal(deliveryResponse.status(), 200, await deliveryResponse.text());
  await click(page, "growth-refresh");
  await expectVisible(byId(page, "worker-deployment-review"), "delivery review required again on return");
  assert.equal(await byId(page, "worker-deployment-review").isChecked(), false, "delivery acknowledgement is never auto-restored");
  assert.equal(await byId(page, "worker-verify-publication").isDisabled(), true);
  await page.unroute(workersRoute);
  const staleRoute = workersRoute;
  await page.route(staleRoute, async route => {
    const response = await route.fetch();
    const payload = await response.json();
    for (const item of payload.briefs || []) item.applicability = { status: "stale", reasons: ["Project identity changed"], evidence_age_seconds: 90000 };
    await route.fulfill({ response, json: payload });
  });
  await click(page, "growth-refresh");
  await expectVisible(byId(page, "worker-brief-panel").filter({ hasText: /Project identity changed/ }), "stale source reason");
  assert.equal(await byId(page, "worker-draft-text").inputValue(), "Unsaved manual edit");
  assert.equal(await page.locator("#worker-draft-form button[type='submit']").isDisabled(), true);
  assert.equal(await byId(page, "worker-approve").isDisabled(), true);
  assert.equal(await page.locator("#worker-publication-form button[type='submit']").isDisabled(), true);
  await page.unroute(staleRoute);
  const posts = [];
  const recordPost = request => { if (request.method() === "POST") posts.push(request.url()); };
  page.on("request", recordPost);
  await byId(page, "worker-recapture").focus();
  await page.keyboard.press("Enter");
  await waitFor(async () => await byId(page, "worker-brief-select").inputValue() !== briefId, { label: "recapture creates new brief" });
  const newId = await byId(page, "worker-brief-select").inputValue();
  const recaptured = await (await page.request.get(`${baseUrl}/api/projects/${project.id}/workers/briefs/${newId}`)).json();
  assert.notEqual(recaptured.measurement.cycle_id, approved.measurement.cycle_id, "new brief has its own measurement link");
  assert.match(await byId(page, "growth-active-improvement").innerText(), new RegExp(recaptured.measurement.cycle_id || "none yet"), "summary uses the selected brief measurement link");
  assert.ok(posts.some(url => url.endsWith("/workers/briefs")));
  page.off("request", recordPost);
  await byId(page, "worker-brief-select").selectOption(briefId);
  assert.equal(await byId(page, "worker-draft-text").inputValue(), "Unsaved manual edit", "old brief edit history survives recapture");
  const history = await (await page.request.get(`${baseUrl}/api/projects/${project.id}/workers/briefs/${briefId}`)).json();
  assert.equal(history.draft.version, approved.draft.version);
  assert.equal(history.approval.draft_hash, approved.approval.draft_hash);
  const readOnlyPosts = [];
  const readOnlyListener = request => { if (request.method() === "POST") readOnlyPosts.push(request.url()); };
  page.on("request", readOnlyListener);
  await byId(page, "worker-brief-select").selectOption(newId);
  await click(page, "growth-refresh");
  await page.waitForTimeout(150);
  assert.deepEqual(readOnlyPosts, [], "render/refresh uses read-only requests");
  await page.evaluate(() => renderForge({ status: "completed", mode: "api-controlled", delta: 1, mention_delta: 1, baseline_answer: "Before", intervention_answer: "After" }));
  assert.match(await byId(page, "forge-result").textContent(), /inconclusive/);
  assert.doesNotMatch(await byId(page, "forge-result").textContent(), /increased supported brand evidence/);
  await page.evaluate(() => renderForge({ status: "completed", mode: "api-controlled", result_status: "supported_improvement", baseline_support_status: "unknown", intervention_support_status: "supported", delta: 1, mention_delta: 0 }));
  assert.match(await byId(page, "forge-result").textContent(), /increased supported brand evidence/);
  assert.match(await byId(page, "forge-result").textContent(), /Mention change: 0/);
  assert.deepEqual(readOnlyPosts, [], "rendering Forge outcomes cannot create writes");
  page.off("request", readOnlyListener);
  await page.locator("#toast.visible").waitFor({ state: "hidden", timeout: 6000 });
  await page.screenshot({ path: path.join(artifactDir, "systems-desktop.png"), fullPage: true });
  await byId(page, "growth-active-improvement").screenshot({ path: path.join(artifactDir, "systems-active-desktop.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await assertNoHorizontalOverflow(page, "mobile worker handoff");
  await byId(page, "growth-active-improvement").scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(artifactDir, "systems-mobile.png"), fullPage: false });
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
console.log("PASS systems UI shows next actions, requires human adequacy, blocks stale work, preserves retries/history and stays read-only on refresh");
console.log(`Artifacts: ${artifactDir}`);
