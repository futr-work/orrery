import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import net from 'node:net';
import { spawn } from 'node:child_process';
import { pathToFileURL } from 'node:url';

const imported = await import(pathToFileURL(process.env.PLAYWRIGHT_MODULE_PATH || '/Users/admin/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.js').href);
const { chromium } = imported.default || imported;
const artifacts = process.env.ORRERY_E2E_ARTIFACT_DIR || fs.mkdtempSync(path.join(os.tmpdir(), 'orrery-user-qa-'));
fs.mkdirSync(artifacts, { recursive: true });
const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'orrery-user-data-'));
const port = await new Promise(resolve => { const s = net.createServer(); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => resolve(p)); }); });
const base = `http://127.0.0.1:${port}`;
const server = spawn('python3', ['tests/worker_fixture_server.py', '--port', String(port), '--data-dir', dataDir], { env: { ...process.env, OPENAI_API_KEY: '', NVIDIA_API_KEY: '' } });
let serverLog = '';
server.stdout.on('data', b => { serverLog += b; });
server.stderr.on('data', b => { serverLog += b; });
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(fn, description) { for (let n = 0; n < 100; n++) { try { if (await fn()) return; } catch {} await sleep(50); } throw new Error(description); }
const results = [];
const browserErrors = [];
let browser;
let page;
let project;
let brief;
const target = 'https://quoteotter.example/read/home-insurance-quotes/';
async function screenshot(name) { await page.screenshot({ path: path.join(artifacts, name + '.png'), fullPage: true }); }
async function test(name, fn) {
  try { await fn(); results.push({ name, status: 'passed' }); console.log('PASS ' + name); }
  catch (error) { results.push({ name, status: 'failed', error: error.message }); console.error('FAIL ' + name + ': ' + error.message); await screenshot(`failure-${results.length}`); fs.writeFileSync(path.join(artifacts, `failure-${results.length}.html`), await page.content()); }
}
async function postForm(form, routeSuffix) {
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith(routeSuffix) && r.request().method() === 'POST'),
    page.locator(form + ' button[type=submit]').click(),
  ]);
  assert.equal(response.status(), 200, await response.text());
  return response.json();
}
async function ensureBrief() {
  if (brief) return;
  await page.locator('#worker-target-url').fill(target);
  await page.locator('#worker-buyer-intent').fill('Compare dwelling coverage and exclusions before choosing a policy');
  brief = await postForm('#worker-brief-form', '/workers/briefs');
  await page.locator('#worker-draft-text').waitFor();
}
try {
  await until(async () => (await fetch(base + '/api/health')).ok, 'Fixture failed to start');
  const bootstrap = await (await fetch(base + '/api/bootstrap')).json();
  project = bootstrap.projects.find(p => p.domain === 'quoteotter.example');
  try { browser = await chromium.launch({ headless: true }); }
  catch { browser = await chromium.launch({ headless: true, executablePath: '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' }); }
  page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  page.on('pageerror', e => browserErrors.push(e.message));
  await page.goto(base);
  await page.locator('#nav-improve').click();
  await page.locator('#growth-project-select').selectOption(project.id);
  await until(async () => (await page.locator('#growth-opportunity-list').innerText()).includes('Home Insurance'), 'Captured page queue missing');

  await test('Entry screen exposes the selected brand and usable page recommendations', async () => {
    assert.match(await page.title(), /^Orrery(?: Research Console)?$/);
    assert.equal(await page.locator('#growth-project-select').inputValue(), project.id);
    assert.ok(await page.locator('#growth-opportunity-list button').count());
    assert.equal(await page.locator('#nav-improve').getAttribute('aria-current'), 'page');
    await screenshot('desktop-entry');
  });
  await test('Brand fact success feedback is visible with analytics import collapsed', async () => {
    assert.equal(await page.locator('#growth-import-details').getAttribute('open'), null);
    await page.locator('details').filter({ has: page.locator('#worker-fact-form') }).locator('summary').click();
    await page.locator('#worker-fact-claim').fill('Fixture source describes comparing coverage limits');
    await page.locator('#worker-fact-source').fill(target);
    await page.locator('#worker-fact-quote').fill('Compare dwelling limits, deductibles, exclusions');
    await postForm('#worker-fact-form', '/workers/facts');
    await until(async () => (await page.locator('#growth-status').textContent()).includes('Brand fact saved'), 'Fact success message missing');
    assert.equal(await page.locator('#growth-status').isVisible(), true, 'Success message is hidden inside the closed analytics import');
    await until(async () => await page.locator('#toast.visible').count() && (await page.locator('#toast.visible').innerText()).includes('Brand fact saved'), 'Worker feedback is not shown in the viewport');
  });
  await test('Selected page is carried into the worker brief without retyping its URL', async () => {
    const opportunity = page.locator('#growth-opportunity-list button').filter({ hasText: 'Home Insurance Quote Comparison Guide' }).first();
    await opportunity.click();
    assert.equal(await page.locator('#worker-target-url').inputValue(), target);
  });
  await test('Choosing another recommendation preserves a manually edited worker target', async () => {
    const manual = 'https://quoteotter.example/read/manual-target/';
    await page.locator('#worker-target-url').fill(manual);
    await page.locator('#growth-opportunity-list button').first().click();
    assert.equal(await page.locator('#worker-target-url').inputValue(), manual);
  });
  await ensureBrief();
  await test('Worker draft and preview evidence have meaningful accessible names', async () => {
    assert.equal(await page.getByRole('textbox', { name: 'Worker draft', exact: true }).count(), 1);
    assert.equal(await page.getByRole('textbox', { name: 'Rendered proof packet', exact: true }).count(), 1);
  });
  await test('Unsupported draft is held and exposes its reason and disabled approval', async () => {
    await page.locator('#worker-draft-text').fill('The policy costs $999 and is guaranteed to rank first.');
    brief = await postForm('#worker-draft-form', '/draft');
    assert.equal(brief.draft.status, 'held');
    await until(async () => (await page.locator('#worker-brief-panel').innerText()).includes('Unsupported numerical claims'), 'Hold reason missing');
    assert.equal(await page.locator('#worker-approve').isDisabled(), true);
    assert.equal(await page.locator('#growth-status').isVisible(), true, 'Draft feedback must be visible');
  });
  await test('Unsaved draft, preview packet and release date survive Refresh', async () => {
    const text = 'Unsaved buyer-focused revision: compare coverage and exclusions.';
    await page.locator('#worker-draft-text').fill(text);
    await page.locator('#worker-render-json').fill('{"collector":"unsaved packet"}');
    await page.locator('#worker-published-date').fill('2026-09-21');
    await page.locator('#growth-refresh').click();
    await until(async () => (await page.locator('#growth-status').textContent()) === '', 'Refresh did not settle');
    assert.equal(await page.locator('#worker-draft-text').inputValue(), text);
    assert.equal(await page.locator('#worker-render-json').inputValue(), '{"collector":"unsaved packet"}');
    assert.equal(await page.locator('#worker-published-date').inputValue(), '2026-09-21');
  });
  await test('Switching briefs and returning preserves each unsaved editor', async () => {
    const original = brief.id;
    const expectedText = await page.locator('#worker-draft-text').inputValue();
    const expectedPacket = await page.locator('#worker-render-json').inputValue();
    await page.locator('#worker-target-url').fill(target);
    await page.locator('#worker-buyer-intent').fill('Understand coverage before choosing a quote');
    await postForm('#worker-brief-form', '/workers/briefs');
    await until(async () => (await page.locator('#worker-brief-select').inputValue()) !== original, 'New brief was not selected');
    await page.locator('#worker-draft-text').fill('A separate unsaved revision');
    await page.locator('#worker-brief-select').selectOption(original);
    assert.equal(await page.locator('#worker-draft-text').inputValue(), expectedText);
    assert.equal(await page.locator('#worker-render-json').inputValue(), expectedPacket);
    assert.equal(await page.locator('#worker-published-date').inputValue(), '2026-09-21');
  });
  await test('Keyboard review restores focus to the resulting review state', async () => {
    await page.locator('#worker-draft-text').fill('Coverage is $998.');
    const button = page.locator('#worker-draft-form button[type=submit]');
    await button.focus();
    const [response] = await Promise.all([page.waitForResponse(r => r.url().endsWith('/draft') && r.request().method() === 'POST'), page.keyboard.press('Enter')]);
    assert.equal(response.status(), 200);
    const reviewed = await response.json();
    await until(async () => (await page.locator('#worker-brief-panel').innerText()).includes(reviewed.draft.checks.find(c => c.id === 'unsupported_numbers').message), 'Updated draft review missing');
    const focused = await page.evaluate(() => ({ tag: document.activeElement.tagName, id: document.activeElement.id }));
    assert.notEqual(focused.tag, 'BODY', 'Review removed the focused control and stranded keyboard focus');
  });
  await test('Malformed preview shows a visible error and preserves the entered packet', async () => {
    await page.locator('#worker-render-json').fill('{broken json');
    await page.locator('#worker-render-form button[type=submit]').click();
    await until(async () => (await page.locator('#growth-status').textContent()).includes('Preview could not be imported'), 'Malformed packet feedback missing');
    assert.equal(await page.locator('#growth-status').isVisible(), true);
    await until(async () => await page.locator('#toast.visible').count() && (await page.locator('#toast.visible').innerText()).includes('Paste the complete capture.json'), 'Render error does not provide a visible recovery action');
    assert.equal(await page.locator('#worker-render-json').inputValue(), '{broken json');
  });
  for (const width of [390, 320]) {
    await test(`Navigation labels and content fit without overlap at ${width}px`, async () => {
      await page.setViewportSize({ width, height: 844 });
      const layout = await page.evaluate(() => {
        const buttons = Array.from(document.querySelectorAll('.workspace-nav button'));
        return { overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
          clipped: buttons.filter(b => b.scrollWidth > b.clientWidth + 1).map(b => b.innerText) };
      });
      fs.writeFileSync(path.join(artifacts, `layout-${width}.json`), JSON.stringify(await page.evaluate(() => Array.from(document.querySelectorAll('body *')).filter(e => e.getBoundingClientRect().right > innerWidth + 2).slice(0, 20).map(e => ({ tag: e.tagName, id: e.id, class: e.className, right: e.getBoundingClientRect().right, width: e.getBoundingClientRect().width, text: e.innerText?.slice(0, 80) }))), null, 2));
      assert.ok(layout.overflow <= 2, `${layout.overflow}px horizontal overflow`);
      assert.deepEqual(layout.clipped, [], 'Mobile navigation text spills into adjacent buttons');
      await screenshot(`mobile-${width}`);
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.screenshot({ path: path.join(artifacts, `mobile-${width}-first-viewport.png`), fullPage: false });
    });
  }
  await test('Journey completes without runtime exceptions', async () => { assert.deepEqual(browserErrors, []); });
} finally {
  fs.writeFileSync(path.join(artifacts, 'result.json'), JSON.stringify({ results, browserErrors, modelCalls: 0, publications: 0 }, null, 2));
  fs.writeFileSync(path.join(artifacts, 'server.log'), serverLog);
  if (browser) await browser.close();
  server.kill('SIGTERM');
  await new Promise(resolve => { if (server.exitCode !== null) resolve(); else server.once('exit', resolve); });
  fs.rmSync(dataDir, { recursive: true, force: true });
}
console.log(`${results.filter(r => r.status === 'passed').length}/${results.length} user-experience journeys passed. Evidence: ${artifacts}`);
if (results.some(r => r.status === 'failed')) process.exitCode = 1;
