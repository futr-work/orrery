import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import net from 'node:net';
import { spawn } from 'node:child_process';
import { pathToFileURL } from 'node:url';

const runtime = process.env.PLAYWRIGHT_MODULE_PATH || '/Users/admin/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.js';
const imported = await import(pathToFileURL(runtime).href);
const { chromium } = imported.default || imported;
const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'orrery-workers-'));
const artifacts = process.env.ORRERY_E2E_ARTIFACT_DIR || fs.mkdtempSync(path.join(os.tmpdir(), 'orrery-workers-evidence-'));
fs.mkdirSync(artifacts, { recursive: true });
const port = await new Promise(resolve => { const server = net.createServer(); server.listen(0, '127.0.0.1', () => { const selected = server.address().port; server.close(() => resolve(selected)); }); });
const base = `http://127.0.0.1:${port}`;
const server = spawn('python3', ['tests/worker_fixture_server.py', '--port', String(port), '--data-dir', dataDir]);
let serverLog = '';
server.stdout.on('data', chunk => { serverLog += chunk; });
server.stderr.on('data', chunk => { serverLog += chunk; });
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(fn, message) { for (let n = 0; n < 100; n++) { try { if (await fn()) return; } catch {} await sleep(100); } throw new Error(message + '\n' + serverLog.slice(-2000)); }
let csrf;
let browser;
let page;
async function api(route, payload) {
  const response = await fetch(base + route, payload ? { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf }, body: JSON.stringify(payload) } : {});
  const data = await response.json();
  assert.equal(response.status, 200, JSON.stringify(data));
  return data;
}
async function command(binary, args) {
  return new Promise((resolve, reject) => {
    const child = spawn(binary, args, { env: process.env });
    let output = '';
    child.stdout.on('data', chunk => { output += chunk; });
    child.stderr.on('data', chunk => { output += chunk; });
    child.on('error', reject);
    child.on('close', code => code === 0 ? resolve(output) : reject(new Error(output)));
  });
}
let passed = 0;
const errors = [];
try {
  await until(async () => (await fetch(base + '/api/health')).ok, 'Fixture did not start');
  const bootstrap = await api('/api/bootstrap');
  csrf = bootstrap.csrf_token;
  const project = bootstrap.projects.find(item => item.domain === 'quoteotter.example');
  assert.ok(project, 'Seeded QuoteOtter project exists');
  const root = `/api/projects/${project.id}/workers`;
  try { browser = await chromium.launch({ headless: true }); }
  catch { browser = await chromium.launch({ headless: true, executablePath: '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' }); }
  page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(base + '/?view=improve');
  await page.locator('#nav-improve').click();
  await page.locator('#growth-project-select').selectOption(project.id);
  await page.locator('#worker-handoff-panel').waitFor({ state: 'visible' });
  const targetUrl = 'https://quoteotter.example/read/home-insurance-quotes/';
  await page.locator('#worker-target-url').fill(targetUrl);
  await page.locator('#worker-buyer-intent').fill('Compare home insurance quotes and coverage');
  const [created] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/workers/briefs') && response.request().method() === 'POST'),
    page.locator('#worker-create-brief').click(),
  ]);
  assert.equal(created.status(), 200, await created.text());
  let brief = await created.json();
  assert.ok(brief.component_plan.some(item => item.type === 'table'));
  const evidence = brief.evidence.find(item => item.quote);
  assert.ok(evidence);
  const draftText = 'Direct answer: compare coverage limits and exclusions before choosing a policy. Comparison table: review coverage and exclusions side by side. Proof block: consult the captured source. Next step: review comparison inputs.';
  brief = await api(root + `/briefs/${brief.id}/draft`, { expected_source_hash: brief.source_hash, text: draftText, evidence_refs: [{ id: evidence.id, supporting_quote: evidence.quote }] });
  assert.notEqual(brief.draft.status, 'held', JSON.stringify(brief.draft.checks));
  const briefFile = path.join(artifacts, 'brief.json');
  const captureFile = path.join(artifacts, 'capture.json');
  const checksFile = path.join(artifacts, 'interaction-checks.json');
  fs.writeFileSync(briefFile, JSON.stringify(brief));
  fs.writeFileSync(checksFile, JSON.stringify({ tasks: [{ name: 'Helper displays the provided input', steps: [{ action: 'fill', selector: '#estimate-budget', value: '250' }, { action: 'click', selector: '#estimate-calc' }], expect: [{ selector: '#estimate-result', text: 'Input recorded: 250' }] }] }));
  await command('node', ['scripts/capture_page.mjs', '--url', base + '/worker-preview', '--brief-file', briefFile, '--output', captureFile, '--allow-local', '--checks-file', checksFile]);
  const packet = JSON.parse(fs.readFileSync(captureFile));
  assert.equal(packet.viewports.length, 2);
  for (const viewport of packet.viewports) { assert.equal(viewport.interactions[0].status, 'passed'); assert.ok(viewport.tables.length); assert.equal(viewport.horizontal_overflow_px, 0); assert.ok(fs.existsSync(viewport.screenshot.path)); }
  brief = await api(root + `/briefs/${brief.id}/render`, packet);
  assert.equal(brief.render_checks.at(-1).status, 'pass', JSON.stringify(brief.render_checks));
  passed++;
  console.log('PASS: external draft → actual desktop/mobile DOM and interaction capture → checked preview');
  brief = await api(root + `/briefs/${brief.id}/approve`, { expected_source_hash: brief.source_hash, expected_hash: brief.draft.hash, expected_version: brief.draft.version, reviewer: 'Browser fixture reviewer', adequacy_review: { buyer_task_satisfied: true, evidence_matches_claims: true, cta_matches_goal: true } });
  assert.ok(brief.approval);
  brief = await api(root + `/briefs/${brief.id}/verify-publication`, { expected_source_hash: brief.source_hash, expected_hash: brief.draft.hash, expected_version: brief.draft.version, url: targetUrl, published_date: '2026-09-21' });
  assert.equal(brief.publication.status, 'verified', JSON.stringify(brief.publication));
  assert.ok(brief.publication.basis);
  assert.match(brief.measurement.publication_date_basis, /operator-reported/);
  passed++;
  console.log('PASS: approval → independent injected public HTML readback (offline fixture)');
  await page.reload();
  await page.locator('#nav-improve').click();
  await page.locator('#growth-project-select').selectOption(project.id);
  await page.locator('#worker-handoff-panel').waitFor({ state: 'visible' });
  await until(async () => (await page.locator('#worker-handoff-panel').innerText()).includes('browser-handoff') || (await page.locator('#worker-handoff-panel').innerText()).includes('home-insurance-quotes'), 'Saved worker brief missing from UI');
  for (const [name, width] of [['desktop', 1440], ['mobile', 390]]) {
    await page.setViewportSize({ width, height: 1000 });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    assert.ok(overflow <= 2, `${name} overflow ${overflow}`);
    await page.screenshot({ path: path.join(artifacts, `handoff-${name}.png`), fullPage: true });
  }
  assert.deepEqual(errors, []);
  passed++;
  console.log('PASS: saved handoff reopens; desktop/mobile layout and console are clear');
  fs.writeFileSync(path.join(artifacts, 'result.json'), JSON.stringify({ passed, externalModelCalls: 0, actualPublications: 0, publicationFetcher: 'injected offline fixture', briefId: brief.id, renderCollector: packet.collector }, null, 2));
  console.log(`${passed}/3 worker browser journeys passed; evidence: ${artifacts}`);
} catch (error) {
  console.error('Browser errors:', errors);
  console.error('Server tail:', serverLog.slice(-2000));
  if (page) {
    console.error('Body:', (await page.locator('body').innerText()).slice(0, 2500));
    fs.writeFileSync(path.join(artifacts, 'failed-page.html'), await page.content());
    await page.screenshot({ path: path.join(artifacts, 'failure.png'), fullPage: true });
    console.error('Failure evidence:', artifacts);
  }
  throw error;
} finally {
  if (browser) await browser.close();
  server.kill('SIGTERM');
  await new Promise(resolve => { if (server.exitCode !== null) resolve(); else server.once('exit', resolve); });
  fs.rmSync(dataDir, { recursive: true, force: true });
}
