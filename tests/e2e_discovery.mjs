#!/usr/bin/env node
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import net from 'node:net';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const modulePath = process.env.PLAYWRIGHT_MODULE_PATH || '/Users/admin/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.js';
const playwright = await import(pathToFileURL(modulePath));
const { chromium } = playwright.default || playwright;
const artifacts = process.env.ORRERY_E2E_ARTIFACT_DIR || fs.mkdtempSync(path.join(os.tmpdir(), 'orrery-discovery-e2e-'));
const data = fs.mkdtempSync(path.join(os.tmpdir(), 'orrery-discovery-data-'));
fs.mkdirSync(artifacts, {recursive:true});
const port = await new Promise(resolve => {
  const s = net.createServer(); s.listen(0,'127.0.0.1',()=> {const p=s.address().port;s.close(()=>resolve(p));});
});
const origin = `http://127.0.0.1:${port}`;
const child = spawn('python3',['tests/worker_fixture_server.py','--port',String(port),'--data-dir',data], {cwd:root,env:{...process.env,OPENAI_API_KEY:'',NVIDIA_API_KEY:'',ORRERY_TEST_MODE:'1'},stdio:['ignore','pipe','pipe']});
let logs=''; for(const stream of [child.stdout,child.stderr]) stream.on('data',b=>{logs=(logs+b).slice(-30000);});
const sleep = ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function ready() {
  for(let i=0;i<100;i++) {try {if((await fetch(origin+'/api/health')).ok)return;}catch{} await sleep(100);}
  throw new Error('Fixture did not start: '+logs);
}
let browser,page;
const failures=[],errors=[],requests=[],external=[];
const passed=[];
async function check(name,fn) {await fn();passed.push(name);console.log('PASS '+name);}
try {
  await ready();
  try {browser=await chromium.launch({headless:true});} catch {browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});}
  page=await browser.newPage({viewport:{width:1280,height:900}});
  page.on('pageerror',e=>errors.push(e.message));
  page.on('console',m=>{if(m.type()==='error'&&!m.text().startsWith('Failed to load resource:'))errors.push(m.text());});
  page.on('request',r=>requests.push({method:r.method(),url:r.url()}));
  await page.route('**/*',route=>{if(!route.request().url().startsWith(origin)) {external.push(route.request().url());return route.abort();}return route.continue();});
  await check('Improve pages opens safely while initial brand data is still loading',async()=>{
    let releaseBootstrap;
    let capturedBootstrap;
    const held=new Promise(resolve=>{releaseBootstrap=resolve;});
    const captured=new Promise(resolve=>{capturedBootstrap=resolve;});
    const holdBootstrap=async route=>{
      const response=await route.fetch();capturedBootstrap();await held;await route.fulfill({response});
    };
    await page.route(origin+'/api/bootstrap',holdBootstrap,{times:1});
    try {
      await page.goto(origin,{waitUntil:'domcontentloaded'});
      await captured;
      await page.locator('#nav-improve').click();
      await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
      assert.deepEqual(errors,[], 'early workspace navigation must not dereference a missing project or ledger');
    } finally {releaseBootstrap();await page.unroute(origin+'/api/bootstrap',holdBootstrap);}
    await page.locator('#growth-project-select option').first().waitFor({state:'attached'});
  });
  const bootstrap=await (await page.request.get(origin+'/api/bootstrap')).json();
  const project=bootstrap.projects.find(p=>p.domain==='quoteotter.example');assert.ok(project);
  const endpoint=origin+`/api/projects/${project.id}/discovery`;
  const getData=async()=> (await page.request.get(endpoint)).json();
  const open=async()=>{
    await page.locator('#nav-improve').click();
    await page.locator('#growth-project-select').selectOption(project.id);
    if(!await page.locator('#discovery-details').evaluate(e=>e.open))await page.locator('#discovery-details > summary').click();
    await page.locator('#discovery-list').getByText(/No saved prospects|directory.example/).first().waitFor();
  };
  await check('collapsed discovery remains idle, then generates topic-specific search links',async()=>{
    await page.locator('#nav-improve').click();
    assert.equal(await page.locator('#discovery-details').evaluate(e=>e.open),false);
    assert.equal(requests.some(r=>r.url.endsWith('/discovery')),false);
    await open();
    await page.locator('#discovery-topic').fill('home insurance comparison');
    await page.locator('#discovery-market').fill('United States homeowners');
    await page.locator('#discovery-query-form button').click();
    await page.locator('#discovery-queries a').first().waitFor();
    assert.equal(await page.locator('#discovery-queries a').count(),5);
    assert.match(await page.locator('#discovery-queries').innerText(),/home insurance comparison/);
  });
  await check('historical catalog selection never submits a listing',async()=>{
    await page.locator('#discovery-catalog-details > summary').click();
    await page.locator('#discovery-catalog-query').fill('producthunt');
    await page.locator('#discovery-catalog-form button').click();
    await page.locator('#discovery-catalog button').first().waitFor();
    await page.locator('#discovery-catalog button').first().click();
    assert.match(await page.locator('#discovery-url').inputValue(),/producthunt.com/);
    assert.equal((await getData()).prospects.length,0);
  });
  await check('prospect quality review, manual approval and uncertain-outcome ledger work end to end',async()=>{
    await page.locator('#discovery-url').fill('https://directory.example/submit?utm_source=example');
    await page.locator('#discovery-notes').fill('Relevant audience <img src=x onerror="window.discoveryXss=true">');
    await page.locator('#discovery-prospect-form button').click();
    await page.locator('[data-discovery-prospect]').first().waitFor();
    let item=(await getData()).prospects[0];
    assert.equal(item.url,'https://directory.example/submit');
    assert.equal(item.status,'requires_review');
    await page.locator('#discovery-reviewer').fill('Test reviewer');
    const card=page.locator(`[data-discovery-prospect="${item.id}"]`);
    await card.locator('summary').filter({hasText:'Review seven quality checks'}).click();
    const form=card.locator('[data-discovery-review]');
    for(const gate of ['relevance','discovery','governance','paid','network','automation','reciprocal']){
      await form.locator(`[name="${gate}.status"]`).selectOption('pass');
      await form.locator(`[name="${gate}.evidence_url"]`).fill('https://directory.example/rules');
      await form.locator(`[name="${gate}.note"]`).fill('Reviewed the audience and the published rules.');
    }
    await form.locator('button').click();
    await card.getByText(/Quality: eligible/).waitFor();
    await card.locator('.discovery-select').check();
    await page.locator('#discovery-acknowledge').check();
    await page.locator('#discovery-approve').click();
    await card.getByText(/approved for manual submission/).waitFor();
    await card.locator('summary').filter({hasText:'Record a manual submission outcome'}).click();
    const outcome=card.locator('[data-discovery-outcome]');
    await outcome.locator('[name="status"]').selectOption('outcome_unknown');
    await outcome.locator('[name="evidence_url"]').fill('https://directory.example/account');
    await outcome.locator('[name="note"]').fill('Manual operator saw no conclusive receipt; do not resubmit.');
    await outcome.locator('button').click();
    await card.getByText(/outcome unknown/).first().waitFor();
    item=(await getData()).prospects[0];
    assert.equal(item.status,'outcome_unknown');
    assert.equal(await page.evaluate(()=>window.discoveryXss),undefined);
    assert.ok(item.events.length>=4);
    const exported=await page.request.get(endpoint+'/export?format=markdown');
    assert.ok(exported.ok());assert.match(await exported.text(),/outcome_unknown/);
    await page.locator('#discovery-details').screenshot({path:path.join(artifacts,'desktop-discovery.png')});
  });
  await check('estimate comparisons preserve zero-baseline uncertainty and reload safely',async()=>{
    await page.locator('.discovery-import > summary').click();
    for(const [date,value] of [['2026-10-01','0'],['2026-10-15','40']]) {
      await page.locator('#discovery-source').fill('https://columbus.tools/');
      await page.locator('#discovery-date').fill(date);
      await page.locator('#discovery-metric').selectOption('payment_intent_visits');
      await page.locator('#discovery-csv').fill(`domain,value\ncompetitor.example,${value}\n`);
      const count=(await getData()).snapshots.length;
      await page.locator('#discovery-snapshot-form button').click();
      await page.waitForFunction(n=>document.querySelectorAll('.discovery-snapshot').length===n,count+1);
    }
    const snapshots=(await getData()).snapshots;
    assert.equal(snapshots[0].comparison.items[0].percent_change,null);
    await page.locator('.discovery-snapshot').first().locator('summary').click();
    assert.match(await page.locator('#discovery-snapshots').innerText(),/percentage change unknown/);
    assert.match(await page.locator('.discovery-import').innerText(),/not verified revenue/);
    await page.reload();await open();
    await page.locator('#discovery-list').getByText(/outcome unknown/).first().waitFor();
    assert.match(await page.locator('#discovery-list').innerText(),/outcome unknown/);
    assert.equal((await getData()).snapshots.length,2);
  });
  await check('project isolation and mobile layout preserve readable safe state',async()=>{
    const other=bootstrap.projects.find(p=>p.id!==project.id);assert.ok(other);
    await page.locator('#growth-project-select').selectOption(other.id);
    await page.locator('#discovery-list').getByText(/No saved prospects/).waitFor();
    assert.equal(await page.locator('[data-discovery-prospect]').count(),0);
    await page.locator('#growth-project-select').selectOption(project.id);
    await page.locator('[data-discovery-prospect]').first().waitFor();
    await page.setViewportSize({width:390,height:844});
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth+1),false);
    await page.locator('#discovery-details').screenshot({path:path.join(artifacts,'mobile-discovery.png')});
    await page.setViewportSize({width:320,height:844});
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth+1),false);
    assert.deepEqual(errors,[]);assert.deepEqual(external,[]);
  });
} catch(e) {failures.push(e.stack);if(page)await page.screenshot({path:path.join(artifacts,'failure.png'),fullPage:true}).catch(()=>{});}
finally {
  if(browser)await browser.close();child.kill('SIGTERM');await new Promise(resolve=>child.exitCode!==null?resolve():child.once('exit',resolve));
  fs.rmSync(data,{recursive:true,force:true});
  fs.writeFileSync(path.join(artifacts,'result.json'),JSON.stringify({passed,failures,errors,external},null,2));
}
if(failures.length){console.error(failures.join('\n'));console.error(logs.slice(-4000));process.exit(1);}
console.log(`${passed.length}/${passed.length} discovery E2E journeys passed. Artifacts: ${artifacts}`);
