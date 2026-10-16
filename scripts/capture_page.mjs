#!/usr/bin/env node
// Capture an isolated rendered preview. No account cookies, models or publishing.
import fs from 'node:fs';
import path from 'node:path';
import dns from 'node:dns/promises';
import net from 'node:net';
import http from 'node:http';
import https from 'node:https';
import crypto from 'node:crypto';
import { pathToFileURL } from 'node:url';

const args = process.argv.slice(2);
const get = (flag) => args[args.indexOf(flag) + 1];
if (!args.includes('--url') || !args.includes('--brief-file') || !args.includes('--output')) {
  console.error('Usage: node scripts/capture_page.mjs --url PREVIEW --brief-file brief.json --output /absolute/path/capture.json [--allow-local] [--checks-file checks.json]');
  process.exit(1);
}
const preview = new URL(get('--url'));
const output = path.resolve(get('--output'));
const allowLocal = args.includes('--allow-local');
const input = fs.readFileSync(get('--brief-file'), 'utf8');
if (Buffer.byteLength(input) > 2000000) throw new Error('Brief exceeds 2MB');
const brief = JSON.parse(input);
if (!brief.draft?.hash || !brief.draft?.version) throw new Error('Review a draft before capturing its preview');
const tasks = args.includes('--checks-file') ? JSON.parse(fs.readFileSync(get('--checks-file'), 'utf8')).tasks : [];
if (!Array.isArray(tasks) || tasks.length > 5 || tasks.some(t => !Array.isArray(t.steps) || !t.steps.length || t.steps.length > 10 || !Array.isArray(t.expect) || !t.expect.length || t.expect.length > 5 || t.expect.some(check => !String(check.text || '').trim()))) throw new Error('Each interaction task needs one to ten steps and one to five nonempty result assertions; at most five tasks');
if (!['http:', 'https:'].includes(preview.protocol) || preview.username || preview.password) throw new Error('Use an HTTP(S) preview without credentials');

function publicAddress(address) {
  if (net.isIP(address) === 4) {
    const [a, b] = address.split('.').map(Number);
    return !(a === 0 || a === 10 || a === 127 || a >= 224 || (a === 100 && b >= 64 && b <= 127)
      || (a === 169 && b === 254) || (a === 172 && b >= 16 && b <= 31)
      || (a === 192 && [0, 168].includes(b)) || (a === 198 && [18, 19, 51].includes(b)) || (a === 203 && b === 0));
  }
  const normalized = address.toLowerCase();
  return net.isIP(address) === 6 && /^[23]/.test(normalized) && !normalized.startsWith('2001:db8:');
}
const checked = new Map();
const pinned = new Map();
async function allowed(raw) {
  const url = new URL(raw);
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) return false;
  const host = url.hostname.replace(/^\[|\]$/g, '');
  if (allowLocal && ['localhost', '127.0.0.1', '::1'].includes(host) && url.origin === preview.origin) {
    pinned.set(host, host === '::1' ? '::1' : '127.0.0.1');
    return true;
  }
  if (checked.has(host)) return checked.get(host);
  let timer;
  try {
    const addresses = await Promise.race([dns.lookup(host, { all: true }), new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('DNS timeout')), 3000); })]);
    const ok = addresses.length > 0 && addresses.every(({ address }) => publicAddress(address));
    if (ok) pinned.set(host, (addresses.find(item => item.family === 4) || addresses[0]).address);
    checked.set(host, ok);
    return ok;
  } finally { clearTimeout(timer); }
}
if (!await allowed(preview.href)) throw new Error('Preview must resolve to a public address; explicit --allow-local admits only the same loopback origin');
const modulePath = process.env.PLAYWRIGHT_MODULE_PATH || '/Users/admin/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.js';
const imported = await import(pathToFileURL(modulePath).href);
const { chromium } = imported.default || imported;
let browser;
try { browser = await chromium.launch({ headless: true, args: ['--no-proxy-server'] }); }
catch (error) {
  const chrome = process.env.CHROME_EXECUTABLE || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
  if (!fs.existsSync(chrome)) throw error;
  browser = await chromium.launch({ headless: true, executablePath: chrome, args: ['--no-proxy-server'] });
}
const deadline = setTimeout(() => browser.close(), 90000);
let requestCount = 0;
let responseBytes = 0;
function fetchPinned(raw) {
  if (++requestCount > 100) throw new Error('Capture request limit reached');
  const url = new URL(raw);
  const host = url.hostname.replace(/^\[|\]$/g, '');
  const address = pinned.get(host);
  if (!address) throw new Error('Destination was not admitted');
  return new Promise((resolve, reject) => {
    const request = (url.protocol === 'https:' ? https : http).request(url, {
      lookup: (_hostname, options, callback) => options.all ? callback(null, [{ address, family: net.isIP(address) }]) : callback(null, address, net.isIP(address)),
      headers: { 'User-Agent': 'OrreryPreviewCheck/1.0', 'Accept-Encoding': 'identity' },
    }, response => {
      const chunks = [];
      let size = 0;
      response.on('data', chunk => {
        size += chunk.length;
        responseBytes += chunk.length;
        if (size > 2000000 || responseBytes > 20000000) { response.destroy(new Error('Capture byte limit reached')); return; }
        chunks.push(chunk);
      });
      response.on('error', reject);
      response.on('end', () => {
        const headers = Object.fromEntries(Object.entries(response.headers).filter(([key]) => !['transfer-encoding', 'connection', 'content-length', 'set-cookie'].includes(key)).map(([key, value]) => [key, Array.isArray(value) ? value.join(', ') : String(value)]));
        resolve({ status: response.statusCode, headers, body: Buffer.concat(chunks) });
      });
    });
    request.setTimeout(6000, () => request.destroy(new Error('Capture fetch timeout')));
    request.on('error', reject);
    request.end();
  });
}
const packet = { expected_hash: brief.draft.hash, expected_version: brief.draft.version,
  expected_source_hash: brief.source_hash, url: preview.href, collector: 'orrery-playwright',
  capture_scope: allowLocal ? 'explicit_local_preview' : 'public_page', captured_at: new Date().toISOString(), viewports: [] };
fs.mkdirSync(path.dirname(output), { recursive: true });
try {
  for (const viewport of [{ name: 'desktop', width: 1440, height: 1000 }, { name: 'mobile', width: 390, height: 844 }]) {
    const context = await browser.newContext({ viewport: { width: viewport.width, height: viewport.height }, serviceWorkers: 'block' });
    if (context.routeWebSocket) await context.routeWebSocket('**/*', route => route.close());
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => { if (errors.length < 10) errors.push(error.message.slice(0, 300)); });
    page.on('console', msg => { if (msg.type() === 'error' && errors.length < 10) errors.push(msg.text().slice(0, 300)); });
    await context.route('**/*', async route => {
      try {
        const request = route.request();
        if (!['GET', 'HEAD'].includes(request.method()) || !await allowed(request.url())) return await route.abort();
        return await route.fulfill(await fetchPinned(request.url()));
      } catch { return await route.abort(); }
    });
    const response = await page.goto(preview.href, { waitUntil: 'networkidle', timeout: 25000 });
    if (!response?.ok()) throw new Error(`Preview returned HTTP ${response?.status() || 'unknown'}`);
    const interactions = [];
    for (const task of tasks) {
      try {
        for (const step of task.steps) {
          const target = page.locator(String(step.selector)).first();
          if (step.action === 'fill') await target.fill(String(step.value || ''), { timeout: 3000 });
          else if (step.action === 'click') await target.click({ timeout: 3000 });
          else throw new Error('Only fill and click interaction steps are supported');
        }
        for (const check of task.expect) {
          const text = await page.locator(String(check.selector)).first().innerText({ timeout: 3000 });
          if (!text.includes(String(check.text))) throw new Error('Expected task result was absent');
        }
        interactions.push({ name: String(task.name).slice(0, 160), status: 'passed', assertion_count: task.expect.length, result_observed: true });
      } catch (error) { interactions.push({ name: String(task.name).slice(0, 160), status: 'failed', assertion_count: task.expect.length, result_observed: false, reason: error.message.slice(0, 300) }); }
    }
    const dom = await page.evaluate(() => {
      const shown = element => { const rect = element.getBoundingClientRect(); const css = getComputedStyle(element); return rect.width > 0 && rect.height > 0 && css.visibility !== 'hidden' && css.display !== 'none'; };
      const text = (document.querySelector('main') || document.body).innerText;
      const items = selector => Array.from(document.querySelectorAll(selector)).filter(shown).slice(0, 30);
      return { title: document.title.slice(0, 300), visible_text: text.slice(0, 10000), content_truncated: text.length > 10000,
        headings: items('h1,h2,h3').map(e => ({ level: Number(e.tagName.slice(1)), text: e.innerText.slice(0, 300) })),
        tables: items('table').map(e => ({ headers: Array.from(e.querySelectorAll('th')).slice(0, 12).map(x => x.innerText.slice(0, 100)), rows: e.rows.length })),
        forms: items('form').map(e => ({ labels: Array.from(e.querySelectorAll('label')).slice(0, 10).map(x => x.innerText.slice(0, 100)), controls: e.querySelectorAll('input,select,textarea').length })),
        links: items('a[href]').map(e => ({ text: e.innerText.slice(0, 100), url: e.href.slice(0, 2000) })),
        buttons: items('button,input[type=submit]').map(e => ({ text: (e.innerText || e.value).slice(0, 100), enabled: !e.disabled })),
        images: items('img').map(e => ({ alt: e.alt.slice(0, 100), loaded: e.complete && e.naturalWidth > 0 })),
        horizontal_overflow_px: Math.max(document.documentElement.scrollWidth - document.documentElement.clientWidth, document.body.scrollWidth - document.body.clientWidth) };
    });
    const screenshotPath = output.replace(/\.json$/i, '') + `-${viewport.name}.png`;
    await page.screenshot({ path: screenshotPath, fullPage: true, timeout: 10000 });
    packet.viewports.push({ ...viewport, ...dom, final_url: page.url(), console_errors: errors, interactions,
      screenshot: { path: screenshotPath, sha256: crypto.createHash('sha256').update(fs.readFileSync(screenshotPath)).digest('hex') } });
    await context.close();
  }
  const json = JSON.stringify(packet, null, 2);
  if (Buffer.byteLength(json) > 65000) throw new Error('Capture exceeds import limit; reduce page text or repeated components');
  fs.writeFileSync(output, json + '\n');
  console.log(`Captured desktop/mobile DOM and screenshots: ${output}`);
} finally { clearTimeout(deadline); await browser.close(); }
