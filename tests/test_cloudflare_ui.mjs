import test from 'node:test';
import assert from 'node:assert/strict';
import { serveUI } from '../cloudflare/ui.mjs';

const version = '0123456789abcdef';
function fixture(body = '<meta content="__ORRERY_UI_VERSION__">') {
  const keys = [];
  return { keys, env: { UI_VERSION: version, UI_ASSETS_PREFIX: `ui/${version}`, ORRERY_STATE: {
    get: async key => { keys.push(key); return { size: body.length, text: async () => body, body: new Response(body).body }; },
  } } };
}

test('private versioned HTML and static files are served without the Python runtime', async () => {
  const f = fixture();
  const response = await serveUI(new Request('https://orrery.example/'), f.env);
  assert.equal(response.status, 200);
  assert.match(await response.text(), new RegExp(version));
  assert.match(response.headers.get('Content-Security-Policy'), /script-src 'self'/);
  assert.equal(response.headers.get('Cache-Control'), 'no-store');
  const script = await serveUI(new Request('https://orrery.example/app.js?v=anything'), f.env);
  assert.match(script.headers.get('Content-Type'), /javascript/);
  assert.deepEqual(f.keys, [`ui/${version}/index.html`, `ui/${version}/app.js`]);
});

test('head omits the body; API, exports, unknown files and write requests stay on native routing', async () => {
  const f = fixture();
  assert.equal(await (await serveUI(new Request('https://orrery.example/', { method: 'HEAD' }), f.env)).text(), '');
  for (const path of ['/api/bootstrap', '/api/site-scans/id/export?format=html', '/private.sqlite3']) {
    assert.equal(await serveUI(new Request('https://orrery.example' + path), f.env), null);
  }
  assert.equal(await serveUI(new Request('https://orrery.example/', { method: 'POST' }), f.env), null);
  assert.equal(await serveUI(new Request('https://orrery.example/'), { ...f.env, UI_ASSETS_PREFIX: undefined }), null);
});

test('missing, invalid or oversized UI objects fail closed and cannot read the database key', async () => {
  const f = fixture();
  const bad = await serveUI(new Request('https://orrery.example/'), { ...f.env, UI_ASSETS_PREFIX: 'state/orrery.sqlite3' });
  assert.equal(bad.status, 503); assert.deepEqual(f.keys, []);
  for (const result of [null, { size: 0 }, { size: 3 * 1024 * 1024 }]) {
    assert.equal((await serveUI(new Request('https://orrery.example/'), { ...f.env, ORRERY_STATE: { get: async () => result } })).status, 503);
  }
});
