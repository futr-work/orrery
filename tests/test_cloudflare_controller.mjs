import test from 'node:test';
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { OrreryController, authorizeRequest, handleWorkerRequest, verifyAccessJWT } from '../cloudflare/controller.mjs';

const origin = 'https://orrery.example.workers.dev';
const token = 'test-cloud-token-with-at-least-32-characters';
const hash = 'a'.repeat(64);
const encode = (value) => Buffer.from(JSON.stringify(value)).toString('base64url');
const defer = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };
class TestFixedLengthStream {
  constructor(length) {
    let received = 0;
    const stream = new TransformStream({
      transform(chunk, controller) { received += chunk.byteLength; controller.enqueue(chunk); },
      flush() { assert.equal(received, length, 'fixed length upload must match its declaration'); },
    });
    this.readable = stream.readable;
    this.writable = stream.writable;
  }
}

function fixture(options = {}) {
  const events = [], values = new Map();
  let ready = options.ready || false, now = 1000000, snapshot = 0, jobs = options.jobs || 0;
  let savedSnapshot = 'sqlite-snapshot!', healthAttempts = 0, healthSuccesses = 0;
  let healthCrashes = options.healthCrashes || 0;
  const restoredBodies = [];
  const ctx = {
    storage: {
      get: async (key) => values.get(key),
      put: async (key, value) => { values.set(key, value); },
      delete: async (key) => values.delete(key),
      setAlarm: async (value) => { values.set('alarm', value); },
      deleteAlarm: async () => { values.delete('alarm'); },
    },
    container: {
      running: options.running || false,
      start(config) {
        if (options.startError) throw options.startError;
        this.running = now >= 1000000 + (options.capacityUnavailableMS || 0);
        events.push(['start', config]);
        events.push(['start-at', now]);
      },
      setInactivityTimeout: async (ms) => {
        events.push(['timeout', ms]);
        if (options.inactivityError) throw options.inactivityError;
        if (options.requireHealthyForInactivity && !healthSuccesses) {
          throw new Error('There is no container instance that can be provided to this Durable Object, try again later');
        }
      },
      destroy: async () => { events.push(['destroy']); ctx.container.running = false; ready = false; },
      getTcpPort: (port) => {
        assert.equal(port, 8787);
        return { fetch: async (input, init) => {
          const request = input instanceof Request ? input : new Request(input, { ...init, ...(init?.body ? { duplex: 'half' } : {}) });
          const path = new URL(request.url).pathname;
          events.push(['fetch', path, request]);
          if (path.startsWith('/__cloud/')) assert.equal(request.headers.get('X-Orrery-Cloud-Token'), token);
          if (path === '/__cloud/health') {
            healthAttempts++;
            if (!ctx.container.running) {
              throw new Error('There is no container instance that can be provided to this Durable Object, try again later');
            }
            if (healthCrashes > 0) {
              healthCrashes--;
              ctx.container.running = false;
              if (options.markUnconfirmedAfterCrash) values.set('checkpointUnconfirmed', true);
              throw new Error('not listening');
            }
            if (now < 1000000 + (options.healthReadyAfterMS || 0)) throw new Error('not listening');
            if (healthAttempts <= (options.healthFailures || 0)) throw new Error('not listening');
            healthSuccesses++;
            return Response.json({ ready, boot_id: 'boot1' });
          }
          if (path === '/__cloud/restore') {
            if (options.restoreGate) await options.restoreGate.promise;
            options.onRestore?.(request);
            restoredBodies.push(request.body ? await request.text() : '');
            ready = true;
            return Response.json({ ready, boot_id: 'boot1' });
          }
          if (path === '/__cloud/status') return Response.json({ ready, active_jobs: jobs });
          if (path === '/__cloud/checkpoint') {
            snapshot++;
            if (options.checkpointGate && snapshot === 1) await options.checkpointGate.promise;
            return new Response(`snapshot-${snapshot}`, { headers: { 'Content-Length': '10', 'X-Orrery-DB-SHA256': hash } });
          }
          assert.equal(ready, true, 'no public traffic before restore');
          if (options.onPublic) return options.onPublic(request);
          if (options.publicGate) await options.publicGate.promise;
          return Response.json({ ok: true });
        } };
      },
    },
  };
  const env = {
    PUBLIC_ORIGIN: origin, ORRERY_CLOUD_TOKEN: token, STATE_REQUIRED: 'true',
    ORRERY_STATE: {
      get: async (key) => {
        events.push(['get', key]);
        return options.missing ? null : { size: Buffer.byteLength(savedSnapshot), body: new Response(savedSnapshot).body, customMetadata: { sha256: hash } };
      },
      put: async (key, body, metadata) => {
        events.push(['put-at', now]);
        const text = await new Response(body).text();
        events.push(['put', key, text, metadata]);
        if (options.putGate) await options.putGate.promise;
        if (options.putFails) throw new Error('R2 outage');
        savedSnapshot = text;
        events.push(['put-durable', key, text]);
        return { key };
      },
    },
  };
  const controller = new OrreryController(ctx, env, {
    authorize: options.authorize || (async () => null), cryptoImpl: webcrypto, FixedLengthStreamImpl: TestFixedLengthStream,
    now: () => now, sleep: async (ms) => { now += ms; },
    report: (record) => { events.push(['diagnostic', record]); },
  });
  return {
    controller, ctx, env, events, values, restoredBodies,
    dependencies: {
      authorize: async () => null, cryptoImpl: webcrypto, FixedLengthStreamImpl: TestFixedLengthStream,
      now: () => now, sleep: async (ms) => { now += ms; }, report: (record) => { events.push(['diagnostic', record]); },
    },
    advance: (ms) => { now += ms; }, setJobs: (value) => { jobs = value; },
    crash: () => { ctx.container.running = false; ready = false; events.push(['crash']); },
  };
}

test('restores once behind a readiness gate before concurrent public requests', async () => {
  const restoreGate = defer();
  const { controller, events } = fixture({ restoreGate, onRestore(request) {
    assert.equal(request.headers.get('X-Orrery-DB-SHA256'), hash);
    assert.equal(request.headers.get('Content-Length'), '16');
  } });
  const first = controller.fetch(new Request(`${origin}/api/projects`));
  const second = controller.fetch(new Request(`${origin}/`));
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(events.filter(([name]) => name === 'start').length, 1);
  assert.equal(events.filter(([name, path]) => name === 'fetch' && path === '/api/projects').length, 0);
  restoreGate.resolve();
  assert.equal((await first).status, 200);
  assert.equal((await second).status, 200);
  assert.equal(events.filter(([name, path]) => name === 'fetch' && path === '/__cloud/restore').length, 1);
  assert.deepEqual(events.find(([name]) => name === 'start')[1].env, { ORRERY_CLOUD_TOKEN: token, ORRERY_PUBLIC_ORIGIN: origin });
});

test('forwards configured measurement-pod cutover and freeze environment variables to the container', async () => {
  const f = fixture();
  f.env.ORRERY_MEASUREMENT_AUTHORITY = 'pod';
  f.env.ORRERY_MEASUREMENT_FREEZE_WRITES = '1';
  f.env.ORRERY_MEASUREMENT_POD_URL = 'https://measurement-pod.example';
  f.env.ORRERY_MEASUREMENT_POD_TOKEN = 'scoped-pod-token';
  f.env.ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN = 'scoped-raw-token';
  f.env.ORRERY_MEASUREMENT_TENANT_ID = 'orrery';
  f.env.ORRERY_MEASUREMENT_RESOURCE_MAP = '{"callfinix.com":{"tenantId":"orrery","resourceId":"site:callfinix.com"}}';
  f.env.ORRERY_MEASUREMENT_POD_VERSION = '2026-07-28';
  f.env.ORRERY_MEASUREMENT_POD_TIMEOUT_S = '45';
  f.env.ORRERY_MEASUREMENT_POD_MAX_BYTES = '2097152';
  f.env.ORRERY_MEASUREMENT_POD_BATCH_SIZE = '125';
  f.env.ORRERY_MEASUREMENT_ALLOW_LOOPBACK_HTTP = '1';
  f.env.ORRERY_ACCOUNTS_POD_URL = 'https://accounts-pod.example';
  f.env.ORRERY_ACCOUNTS_POD_TOKEN = 'scoped-accounts-token';
  f.env.ORRERY_ACCOUNTS_TENANT_ID = 'orrery';
  f.env.ORRERY_ACCOUNTS_ALLOW_LOOPBACK = '1';
  assert.equal((await f.controller.fetch(new Request(`${origin}/api/projects`))).status, 200);
  const startEnv = f.events.find(([name]) => name === 'start')[1].env;
  assert.deepEqual(startEnv, {
    ORRERY_CLOUD_TOKEN: token,
    ORRERY_PUBLIC_ORIGIN: origin,
    ORRERY_MEASUREMENT_AUTHORITY: 'pod',
    ORRERY_MEASUREMENT_FREEZE_WRITES: '1',
    ORRERY_MEASUREMENT_POD_URL: 'https://measurement-pod.example',
    ORRERY_MEASUREMENT_POD_TOKEN: 'scoped-pod-token',
    ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN: 'scoped-raw-token',
    ORRERY_MEASUREMENT_TENANT_ID: 'orrery',
    ORRERY_MEASUREMENT_RESOURCE_MAP: '{"callfinix.com":{"tenantId":"orrery","resourceId":"site:callfinix.com"}}',
    ORRERY_MEASUREMENT_POD_VERSION: '2026-07-28',
    ORRERY_MEASUREMENT_POD_TIMEOUT_S: '45',
    ORRERY_MEASUREMENT_POD_MAX_BYTES: '2097152',
    ORRERY_MEASUREMENT_POD_BATCH_SIZE: '125',
    ORRERY_MEASUREMENT_ALLOW_LOOPBACK_HTTP: '1',
    ORRERY_ACCOUNTS_POD_URL: 'https://accounts-pod.example',
    ORRERY_ACCOUNTS_POD_TOKEN: 'scoped-accounts-token',
    ORRERY_ACCOUNTS_TENANT_ID: 'orrery',
    ORRERY_ACCOUNTS_ALLOW_LOOPBACK: '1',
  });
});

test('pod measurement import durably checkpoints staged bytes to R2 before remote publication and preserves durability on 503', async () => {
  const phases = [];
  let publishStatus = 503;
  const f = fixture({
    onPublic: async (req) => {
      const phase = req.headers.get('X-Orrery-Measurement-Phase');
      const stageTok = req.headers.get('X-Orrery-Stage-Token');
      assert.equal(req.headers.get('X-Orrery-Cloud-Token'), token);
      phases.push({ phase, stageTok });
      if (phase === 'stage') {
        assert.equal(stageTok, null);
        return Response.json({ staged: true, stage_token: 'stg_durable_123', digest: 'a'.repeat(64) });
      }
      assert.equal(phase, 'publish');
      assert.equal(stageTok, 'stg_durable_123');
      return Response.json(
        { error: 'ambiguous pod publish', status: 'unavailable' },
        { status: publishStatus, headers: { 'X-Orrery-State-Dirty': '1' } },
      );
    },
  });
  f.env.ORRERY_MEASUREMENT_AUTHORITY = 'pod';
  const res = await f.controller.fetch(new Request(`${origin}/api/measurement/import`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Orrery-Measurement-Phase': 'spoofed',
      'X-Orrery-Stage-Token': 'spoofed',
    },
    body: JSON.stringify({ kind: 'gsc', data: 'AA==' }),
  }));
  assert.equal(res.status, 503);
  assert.equal(res.headers.get('X-Orrery-State-Dirty'), null);
  assert.deepEqual(phases, [
    { phase: 'stage', stageTok: null },
    { phase: 'publish', stageTok: 'stg_durable_123' },
  ]);
  // Verify exact causal ordering: stage fetch -> R2 put-durable -> publish fetch -> second R2 put-durable!
  const stageIdx = f.events.findIndex(([name, path, req]) => name === 'fetch' && path === '/api/measurement/import' && req.headers.get('X-Orrery-Measurement-Phase') === 'stage');
  const firstDurablePut = f.events.findIndex(([name]) => name === 'put-durable');
  const publishIdx = f.events.findIndex(([name, path, req]) => name === 'fetch' && path === '/api/measurement/import' && req.headers.get('X-Orrery-Measurement-Phase') === 'publish');
  const lastDurablePut = f.events.findLastIndex(([name]) => name === 'put-durable');
  assert.ok(stageIdx >= 0 && firstDurablePut > stageIdx, 'staged SQLite must checkpoint to R2 before remote publish');
  assert.ok(publishIdx > firstDurablePut, 'remote publish must not start until R2 checkpoint is durable');
  assert.ok(lastDurablePut > publishIdx, 'post-publish 503 outcome must also checkpoint to R2');
  assert.equal(f.values.get('checkpointUnconfirmed'), undefined);
});

test('pod measurement import fails closed before remote publish when pre-publish R2 checkpoint fails', async () => {
  const phases = [];
  const f = fixture({
    putFails: true,
    onPublic: async (req) => {
      const phase = req.headers.get('X-Orrery-Measurement-Phase');
      phases.push(phase);
      return Response.json({ staged: true, stage_token: 'stg_never_published', digest: 'b'.repeat(64) });
    },
  });
  f.env.ORRERY_MEASUREMENT_AUTHORITY = 'pod';
  const res = await f.controller.fetch(new Request(`${origin}/api/measurement/import`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind: 'gsc', data: 'AA==' }),
  }));
  assert.equal(res.status, 503);
  assert.deepEqual(phases, ['stage']);
  assert.equal(f.values.get('checkpointUnconfirmed'), true);
});

test('non-2xx backend response with X-Orrery-State-Dirty checkpoints to R2 and strips internal header', async () => {
  const f = fixture({
    onPublic: async () => Response.json(
      { error: 'ambiguous publish' },
      { status: 503, headers: { 'X-Orrery-State-Dirty': '1' } },
    ),
  });
  const res = await f.controller.fetch(new Request(`${origin}/api/measurement`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
  }));
  assert.equal(res.status, 503);
  assert.equal(res.headers.get('X-Orrery-State-Dirty'), null);
  assert.equal(f.events.filter(([name]) => name === 'put-durable').length, 1);
});

test('one cold request waits beyond 30 immediate failures and restores successfully', async () => {
  const f = fixture({ healthFailures: 40, advanceClockOnSleep: true });
  assert.equal((await f.controller.fetch(new Request(`${origin}/api/projects`))).status, 200);
  assert.equal(f.events.filter(([name, path]) => name === 'fetch' && path === '/__cloud/health').length, 41);
  assert.equal(f.events.filter(([name]) => name === 'start').length, 1);
  assert.equal(f.events.filter(([name, path]) => name === 'fetch' && path === '/__cloud/restore').length, 1);
  assert.equal(f.values.get('lastRequestAt'), 1010000);
});

test('one cold request waits 45 seconds for assignment and completes within its 90-second budget', async () => {
  const f = fixture({ healthReadyAfterMS: 45000 });
  assert.equal((await f.controller.fetch(new Request(`${origin}/api/projects`))).status, 200);
  assert.equal(f.values.get('lastRequestAt'), 1045000);
  assert.equal(f.events.filter(([name]) => name === 'start').length, 1);
  assert.equal(f.events.filter(([name, path]) => name === 'fetch' && path === '/__cloud/restore').length, 1);
});

test('a late failed start retries within the same readiness request without bypassing restoration', async () => {
  const f = fixture({ healthCrashes: 1 });
  assert.equal((await f.controller.fetch(new Request(`${origin}/api/projects`))).status, 200);
  assert.equal(f.events.filter(([name]) => name === 'start').length, 2);
  assert.equal(f.events.filter(([name, path]) => name === 'fetch' && path === '/__cloud/restore').length, 1);
});

test('late failed start retries stop after three attempts and retain the recovery fence', async () => {
  const f = fixture({ healthCrashes: Infinity });
  const response = await f.controller.fetch(new Request(`${origin}/api/projects`));
  assert.equal(response.status, 503);
  assert.equal(response.headers.get('X-Orrery-Runtime-Error'), 'health:readiness_timeout');
  assert.equal(f.events.filter(([name]) => name === 'start').length, 3);
  assert.equal(f.events.some(([name]) => name === 'get'), false);
  const fenced = fixture({ healthCrashes: 1, markUnconfirmedAfterCrash: true });
  const blocked = await fenced.controller.fetch(new Request(`${origin}/api/projects`));
  assert.equal(blocked.status, 503);
  assert.equal(blocked.headers.get('X-Orrery-Runtime-Error'), 'recovery:unconfirmed_durable_state');
  assert.equal(fenced.events.filter(([name]) => name === 'start').length, 1);
  assert.equal(fenced.events.some(([name]) => name === 'get'), false);
});

test('pending platform capacity spaces starts at zero, 30 and 60 seconds and succeeds in one request', async () => {
  const f = fixture({ capacityUnavailableMS: 45000 });
  const response = await f.controller.fetch(new Request(`${origin}/api/projects`));
  assert.equal(response.status, 200);
  assert.deepEqual(f.events.filter(([name]) => name === 'start-at').map(([, at]) => at), [1000000, 1030000, 1060000]);
  const restored = f.events.findIndex(([name, path]) => name === 'fetch' && path === '/__cloud/restore');
  const lastStart = f.events.findLastIndex(([name]) => name === 'start');
  assert.ok(restored > lastStart);
  assert.equal(f.events.filter(([name]) => name === 'get').length, 1);
  assert.equal(f.values.get('lastRequestAt'), 1060250);
});

test('permanent pending assignment uses the full 90-second window with three starts and zero R2 reads', async () => {
  const f = fixture({ capacityUnavailableMS: Infinity });
  const response = await f.controller.fetch(new Request(`${origin}/api/projects`));
  assert.equal(response.status, 503);
  assert.equal(response.headers.get('X-Orrery-Runtime-Error'), 'health:readiness_timeout');
  assert.deepEqual(f.events.filter(([name]) => name === 'start-at').map(([, at]) => at), [1000000, 1030000, 1060000]);
  assert.equal(f.events.some(([name]) => name === 'get'), false);
  assert.equal(f.events.some(([name, path]) => name === 'fetch' && path === '/__cloud/restore'), false);
  const diagnostic = f.events.find(([name]) => name === 'diagnostic')[1];
  assert.equal(diagnostic.elapsed_ms, 90000);
  assert.equal(diagnostic.start_attempts, 3);
  assert.equal(diagnostic.container_running, false);
  assert.equal(diagnostic.last_health_error, 'container_instance_pending');
});

test('cold startup sets inactivity timeout only after the first successful health check', async () => {
  const f = fixture({ requireHealthyForInactivity: true, healthFailures: 3 });
  assert.equal((await f.controller.fetch(new Request(`${origin}/api/projects`))).status, 200);
  const timeoutIndex = f.events.findIndex(([name]) => name === 'timeout');
  const healthChecksBeforeTimeout = f.events.slice(0, timeoutIndex).filter(([name, path]) => name === 'fetch' && path === '/__cloud/health');
  assert.equal(healthChecksBeforeTimeout.length, 4);
  assert.equal(f.events.filter(([name]) => name === 'timeout').length, 1);
});

test('initialization tolerates only pending instance assignment and later readiness retries the timeout', async () => {
  const f = fixture({ running: true, requireHealthyForInactivity: true });
  await f.controller.initialize();
  assert.equal(f.controller.ready, false);
  assert.equal((await f.controller.fetch(new Request(`${origin}/api/projects`))).status, 200);
  assert.equal(f.events.filter(([name]) => name === 'timeout').length, 2);
  const unexpected = fixture({ running: true, inactivityError: new TypeError('unexpected platform failure') });
  await assert.rejects(unexpected.controller.initialize(), (error) => {
    assert.equal(error.orreryDiagnostic.stage, 'inactivity');
    assert.equal(error.orreryDiagnostic.code, 'runtime_error');
    return true;
  });
});

test('health retry budget ends after 90 seconds and emits fixed safe diagnostics', async () => {
  const f = fixture({ healthFailures: Infinity, advanceClockOnSleep: true });
  const response = await f.controller.fetch(new Request(`${origin}/api/projects`));
  assert.equal(response.status, 503);
  assert.equal(response.headers.get('X-Orrery-Runtime-Error'), 'health:readiness_timeout');
  const diagnostic = f.events.find(([name]) => name === 'diagnostic')[1];
  assert.deepEqual(diagnostic, {
    event: 'orrery_runtime_failure', stage: 'health', code: 'readiness_timeout', error_name: 'Error',
    attempts: 360, start_attempts: 1, elapsed_ms: 90000, container_running: true, last_health_status: null, last_health_error: 'port_unavailable',
  });
  assert.equal(f.events.some(([name]) => name === 'get'), false);
  assert.equal(f.events.some(([name, path]) => name === 'fetch' && path === '/api/projects'), false);
});

test('runtime diagnostics identify start stage without exposing arbitrary error messages or credentials', async () => {
  const f = fixture({ startError: new Error(`${token} https://provider.example/private?key=sensitive`) });
  const response = await f.controller.fetch(new Request(`${origin}/`));
  assert.equal(response.status, 503);
  assert.equal(response.headers.get('X-Orrery-Runtime-Error'), 'start:runtime_error');
  const diagnostic = f.events.find(([name]) => name === 'diagnostic')[1];
  assert.deepEqual(diagnostic, { event: 'orrery_runtime_failure', stage: 'start', code: 'runtime_error', error_name: 'Error' });
  const output = JSON.stringify({ diagnostic, headers: [...response.headers], body: await response.text() });
  for (const value of [token, 'provider.example', 'sensitive', 'stack']) assert.equal(output.includes(value), false);
});

test('missing required R2 snapshot fails closed; empty initialization requires explicit configuration', async () => {
  const f = fixture({ missing: true });
  assert.equal((await f.controller.fetch(new Request(`${origin}/`))).status, 503);
  assert.equal(f.events.some(([name, path]) => name === 'fetch' && path === '/__cloud/restore'), false);
  f.env.STATE_REQUIRED = 'false';
  assert.equal((await f.controller.fetch(new Request(`${origin}/`))).status, 200);
  const restore = f.events.find(([name, path]) => name === 'fetch' && path === '/__cloud/restore')[2];
  assert.equal(restore.headers.get('X-Orrery-Empty-State'), '1');
});

test('a ready container survives a Durable Object restart without a second restore', async () => {
  const f = fixture({ ready: true, running: true, missing: true });
  await f.ctx.storage.put('checkpointUnconfirmed', true);
  await f.controller.initialize();
  assert.equal((await f.controller.fetch(new Request(`${origin}/`))).status, 200);
  assert.equal(f.events.some(([name]) => name === 'get' || name === 'start'), false);
  assert.ok(f.events.some(([name, ms]) => name === 'timeout' && ms === 300000));
});

test('recovery waits for a stalled durable put before starting and restores the confirmed snapshot', async () => {
  const putGate = defer();
  const f = fixture({ ready: true, running: true, putGate });
  const mutation = f.controller.fetch(new Request(`${origin}/api/projects`, { method: 'POST' }));
  while (!f.events.some(([name]) => name === 'put')) await new Promise((resolve) => setImmediate(resolve));
  f.crash();
  let readReturned = false;
  const recoveredRead = f.controller.fetch(new Request(`${origin}/api/projects`)).then((response) => { readReturned = true; return response; });
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(readReturned, false);
  assert.equal(f.events.some(([name]) => name === 'start' || name === 'get'), false);
  putGate.resolve();
  assert.equal((await mutation).status, 200);
  assert.equal((await recoveredRead).status, 200);
  assert.deepEqual(f.restoredBodies, ['snapshot-1']);
  assert.ok(f.events.findIndex(([name]) => name === 'put-durable') < f.events.findIndex(([name]) => name === 'start'));
  assert.equal(f.values.has('checkpointUnconfirmed'), false);
});

test('failed checkpoint and lost runtime fail closed, including after a Durable Object restart', async () => {
  const putGate = defer();
  const f = fixture({ ready: true, running: true, putGate, putFails: true });
  const mutation = f.controller.fetch(new Request(`${origin}/api/projects`, { method: 'POST' }));
  while (!f.events.some(([name]) => name === 'put')) await new Promise((resolve) => setImmediate(resolve));
  f.crash();
  const recoveredRead = f.controller.fetch(new Request(`${origin}/api/projects`));
  putGate.resolve();
  assert.equal((await mutation).status, 503);
  assert.equal((await recoveredRead).status, 503);
  assert.equal(f.values.get('checkpointUnconfirmed'), true);
  const afterRestart = new OrreryController(f.ctx, f.env, {
    authorize: async () => null, cryptoImpl: webcrypto, FixedLengthStreamImpl: TestFixedLengthStream,
    report: (record) => { f.events.push(['diagnostic', record]); },
  });
  assert.equal((await afterRestart.fetch(new Request(`${origin}/api/projects`))).status, 503);
  assert.equal(f.events.some(([name]) => name === 'start' || name === 'get'), false);
});

test('a running but unrestored replacement cannot bypass persisted unconfirmed state', async () => {
  const f = fixture({ ready: false, running: true });
  await f.ctx.storage.put('checkpointUnconfirmed', true);
  assert.equal((await f.controller.fetch(new Request(`${origin}/api/projects`))).status, 503);
  assert.equal(f.events.some(([name]) => name === 'start' || name === 'get'), false);
  assert.equal(f.events.some(([name, path]) => name === 'fetch' && path === '/__cloud/restore'), false);
  assert.equal(f.values.get('checkpointUnconfirmed'), true);
});

test('checkpoint fetch and R2 put share one serialized chain; response waits for durable put', async () => {
  const putGate = defer();
  const f = fixture({ ready: true, running: true, putGate });
  let returned = false;
  const first = f.controller.fetch(new Request(`${origin}/api/projects`, { method: 'POST' })).then((response) => { returned = true; return response; });
  const second = f.controller.fetch(new Request(`${origin}/api/projects`));
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(returned, false);
  assert.equal(f.events.filter(([name, path]) => name === 'fetch' && path === '/__cloud/checkpoint').length, 1);
  putGate.resolve();
  assert.equal((await first).status, 200);
  assert.equal((await second).status, 200);
  assert.deepEqual(f.events.filter(([name]) => name === 'put').map((event) => event[2]), ['snapshot-1', 'snapshot-2']);
  assert.equal(f.events.find(([name]) => name === 'put')[3].customMetadata.sha256, hash);
});

test('concurrent API reads and writes pace every R2 attempt at least 1100ms apart', async () => {
  const f = fixture({ ready: true, running: true });
  const responses = await Promise.all([
    f.controller.fetch(new Request(`${origin}/api/projects`)),
    f.controller.fetch(new Request(`${origin}/api/projects`, { method: 'POST' })),
    f.controller.fetch(new Request(`${origin}/api/missions`)),
    f.controller.fetch(new Request(`${origin}/api/projects`, { method: 'POST' })),
  ]);
  responses.forEach((response) => assert.equal(response.status, 200));
  const attempts = f.events.filter(([name]) => name === 'put-at').map(([, at]) => at);
  assert.equal(attempts.length, 4);
  for (let index = 1; index < attempts.length; index++) assert.ok(attempts[index] - attempts[index - 1] >= 1100);
  assert.equal(f.values.get('lastCheckpointAttemptAt'), attempts.at(-1));
});

test('new Durable Object controller preserves R2 write pacing from durable storage', async () => {
  const f = fixture({ ready: true, running: true });
  assert.equal((await f.controller.fetch(new Request(`${origin}/api/projects`))).status, 200);
  const afterRestart = new OrreryController(f.ctx, f.env, f.dependencies);
  assert.equal((await afterRestart.fetch(new Request(`${origin}/api/projects`))).status, 200);
  const attempts = f.events.filter(([name]) => name === 'put-at').map(([, at]) => at);
  assert.equal(attempts.length, 2);
  assert.equal(attempts[1] - attempts[0], 1100);
});

test('R2 pacing waits only the remaining gap and retains failed attempt timestamps', async () => {
  const f = fixture({ ready: true, running: true, putFails: true });
  assert.equal((await f.controller.fetch(new Request(`${origin}/api/projects`))).status, 503);
  const first = f.values.get('lastCheckpointAttemptAt');
  f.advance(800);
  assert.equal((await f.controller.fetch(new Request(`${origin}/api/projects`))).status, 503);
  const attempts = f.events.filter(([name]) => name === 'put-at').map(([, at]) => at);
  assert.deepEqual(attempts, [first, first + 1100]);
  assert.equal(f.values.get('checkpointUnconfirmed'), true);
});

test('R2 failure prevents successful mutation and state GET responses while retaining a retry alarm', async () => {
  const f = fixture({ ready: true, running: true, putFails: true });
  for (const request of [new Request(`${origin}/api/projects`, { method: 'POST' }), new Request(`${origin}/api/projects`)]) {
    assert.equal((await f.controller.fetch(request)).status, 503);
  }
  assert.ok(f.values.get('alarm'));
  assert.equal(f.events.filter(([name]) => name === 'put').length, 2, 'failure does not poison checkpoint chain');
});

test('proxy preserves Origin and Referer and removes caller supplied internal credentials', async () => {
  const f = fixture();
  const response = await f.controller.fetch(new Request(`${origin}/api/projects`, { method: 'POST', headers: {
    Origin: 'https://foreign.example', Referer: 'https://foreign.example/form',
    'X-Orrery-Cloud-Token': 'forged', 'X-Orrery-Admin-Token': 'forged',
  } }));
  assert.equal(response.status, 200);
  const proxy = f.events.find(([name, path]) => name === 'fetch' && path === '/api/projects')[2];
  assert.equal(proxy.headers.get('Origin'), 'https://foreign.example');
  assert.equal(proxy.headers.get('Referer'), 'https://foreign.example/form');
  assert.equal(proxy.headers.get('X-Orrery-Cloud-Token'), null);
  assert.equal(proxy.headers.get('X-Orrery-Admin-Token'), null);
  assert.equal(proxy.headers.get('Host'), 'orrery.example.workers.dev');
});

test('browser JSON bodies get an exact byte length and oversized bodies fail before container startup', async () => {
  const f = fixture();
  const body = '{"name":"café"}';
  const response = await f.controller.fetch(new Request(`${origin}/api/projects`, { method: 'POST', body }));
  assert.equal(response.status, 200);
  const proxy = f.events.find(([name, path]) => name === 'fetch' && path === '/api/projects')[2];
  assert.equal(proxy.headers.get('Content-Length'), String(Buffer.byteLength(body)));
  assert.equal(await proxy.text(), body);
  const tooLarge = fixture();
  assert.equal((await tooLarge.controller.fetch(new Request(`${origin}/api/projects`, { method: 'POST', body: 'x'.repeat(65537) }))).status, 413);
  assert.equal(tooLarge.events.length, 0);
});

test('externally requested internal paths and preview origins never reach the container', async () => {
  const f = fixture();
  for (const path of ['/__cloud', '/__cloud/health', '/%5f%5fcloud%2frestore']) {
    assert.equal((await f.controller.fetch(new Request(`${origin}${path}`))).status, 404);
    assert.equal((await authorizeRequest(new Request(`${origin}${path}`), f.env)).status, 404);
  }
  assert.equal((await authorizeRequest(new Request('https://preview.example/'), f.env)).status, 403);
  assert.equal(f.events.length, 0);
});

test('admin restart requires Access and secret, checkpoints before destroy and does not destroy on R2 failure', async () => {
  const f = fixture({ ready: true, running: true });
  assert.equal((await f.controller.fetch(new Request(`${origin}/__admin/restart`, { method: 'POST' }))).status, 403);
  const request = new Request(`${origin}/__admin/restart`, { method: 'POST', headers: { 'X-Orrery-Admin-Token': token } });
  assert.equal((await f.controller.fetch(request)).status, 200);
  assert.ok(f.events.findIndex(([name]) => name === 'put') < f.events.findIndex(([name]) => name === 'destroy'));
  const failed = fixture({ ready: true, running: true, putFails: true });
  assert.equal((await failed.controller.fetch(request)).status, 503);
  assert.equal(failed.events.some(([name]) => name === 'destroy'), false);
  const denied = fixture({ authorize: async () => new Response('denied', { status: 401 }) });
  assert.equal((await denied.controller.fetch(request)).status, 401);
  assert.equal(denied.events.length, 0);
});

test('restart drains concurrent public requests before its final snapshot and blocks newcomers', { timeout: 5000 }, async () => {
  const publicGate = defer();
  const f = fixture({ ready: true, running: true, publicGate });
  const active = f.controller.fetch(new Request(`${origin}/api/projects`));
  await new Promise((resolve) => setImmediate(resolve));
  const restart = f.controller.fetch(new Request(`${origin}/__admin/restart`, { method: 'POST', headers: { 'X-Orrery-Admin-Token': token } }));
  while (!f.controller.stopping) await new Promise((resolve) => setImmediate(resolve));
  assert.equal((await f.controller.fetch(new Request(`${origin}/`))).status, 503);
  assert.equal(f.events.some(([name]) => name === 'destroy'), false);
  publicGate.resolve();
  assert.equal((await active).status, 200);
  assert.equal((await restart).status, 200);
});

test('alarms checkpoint active work every 30 seconds with a finite deadline, then stop', async () => {
  const f = fixture({ ready: true, running: true, jobs: 1 });
  assert.equal((await f.controller.fetch(new Request(`${origin}/api/projects`))).status, 200);
  assert.equal(f.values.get('alarm'), 1030000);
  assert.equal(f.values.get('activeDeadline'), 4900000);
  f.advance(30000);
  await f.controller.alarm();
  assert.equal(f.values.get('alarm'), 1060000);
  f.advance(65 * 60000);
  await f.controller.alarm();
  assert.equal(f.ctx.container.running, false);
  assert.equal(f.values.has('alarm'), false);
});

test('idle alarm saves and stops after five minutes without launching work', async () => {
  const f = fixture({ ready: true, running: true });
  await f.controller.fetch(new Request(`${origin}/`));
  f.advance(300001);
  await f.controller.alarm();
  assert.equal(f.ctx.container.running, false);
  assert.equal(f.values.has('alarm'), false);
  assert.equal(f.events.some(([name]) => name === 'start'), false);
});

const pair = await webcrypto.subtle.generateKey({ name: 'RSASSA-PKCS1-v1_5', modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' }, true, ['sign', 'verify']);
const jwk = { ...await webcrypto.subtle.exportKey('jwk', pair.publicKey), kid: 'test-key', alg: 'RS256', use: 'sig' };
const accessEnv = { PUBLIC_ORIGIN: origin, ACCESS_TEAM_DOMAIN: 'orrery-test.cloudflareaccess.com', ACCESS_AUD: 'test-aud' };
async function accessRequest(overrides = {}, header = {}) {
  const parts = [encode({ alg: 'RS256', kid: 'test-key', ...header }), encode({ iss: 'https://orrery-test.cloudflareaccess.com', aud: ['test-aud'], exp: 2000, ...overrides })];
  const signature = await webcrypto.subtle.sign('RSASSA-PKCS1-v1_5', pair.privateKey, new TextEncoder().encode(parts.join('.')));
  return new Request(`${origin}/`, { headers: { 'Cf-Access-Jwt-Assertion': `${parts.join('.')}.${Buffer.from(signature).toString('base64url')}` } });
}
const authDependencies = { cryptoImpl: webcrypto, now: () => 1000000, fetchImpl: async () => Response.json({ keys: [jwk] }) };

test('Access JWT verifies the native RS256 signature and expected issuer and audience', async () => {
  const request = await accessRequest();
  assert.equal((await verifyAccessJWT(request, accessEnv, authDependencies)).aud[0], 'test-aud');
  assert.equal(await authorizeRequest(request, accessEnv, authDependencies), null);
  let delegated = false;
  const env = { ...accessEnv, ORRERY_CONTAINER: { idFromName: () => 'singleton', get: () => ({ fetch: async () => { delegated = true; return new Response('ok'); } }) } };
  assert.equal((await handleWorkerRequest(request, env, authDependencies)).status, 200);
  assert.equal(delegated, true);
});

test('edge UI objects require a verified Access signature and do not wake the container', async () => {
  const signed = await accessRequest();
  let reads = 0;
  const env = { ...accessEnv, UI_VERSION: '0123456789abcdef', UI_ASSETS_PREFIX: 'ui/0123456789abcdef', ORRERY_STATE: {
    get: async key => { reads++; assert.equal(key, 'ui/0123456789abcdef/index.html'); return { size: 26, text: async () => '__ORRERY_UI_VERSION__' }; },
  }, ORRERY_CONTAINER: { idFromName() { throw new Error('Static UI cannot wake the container'); } } };
  assert.equal((await handleWorkerRequest(signed, env, authDependencies)).status, 200);
  assert.equal(reads, 1);
  assert.equal((await handleWorkerRequest(new Request(origin + '/'), env, authDependencies)).status, 401);
  assert.equal(reads, 1);
});

test('edge UI bootstrap preserves native project and CSRF data while reporting the delivered UI version', async () => {
  const signed = await accessRequest();
  const env = { ...accessEnv, UI_VERSION: '0123456789abcdef', UI_ASSETS_PREFIX: 'ui/0123456789abcdef', ORRERY_CONTAINER: {
    idFromName: () => 'singleton', get: () => ({ fetch: async () => Response.json({ ui_version: 'old-container-ui', csrf_token: 'native-csrf', projects: [{ id: 'existing-project' }], capabilities: { hosting: 'cloudflare' } }) }),
  } };
  const response = await handleWorkerRequest(new Request(origin + '/api/bootstrap', { headers: signed.headers }), env, authDependencies);
  assert.deepEqual(await response.json(), { ui_version: env.UI_VERSION, csrf_token: 'native-csrf', projects: [{ id: 'existing-project' }], capabilities: { hosting: 'cloudflare' } });
});

test('authenticated UI version polling stays at the edge and still requires Access', async () => {
  const signed = await accessRequest();
  const request = new Request(`${origin}/api/ui-version`, { headers: signed.headers });
  let delegated = 0;
  const env = { ...accessEnv, UI_VERSION: 'verified-ui-version', ORRERY_CONTAINER: {
    idFromName: () => { delegated++; return 'singleton'; },
    get: () => ({ fetch: async () => new Response('runtime') }),
  } };
  const response = await handleWorkerRequest(request, env, authDependencies);
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), { version: 'verified-ui-version' });
  assert.equal(delegated, 0);
  assert.equal((await handleWorkerRequest(new Request(`${origin}/api/ui-version`), env, authDependencies)).status, 401);
  assert.equal(delegated, 0);
  assert.equal(await (await handleWorkerRequest(request, { ...env, UI_VERSION: '' }, authDependencies)).text(), 'runtime');
  assert.equal(delegated, 1);
});

test('Access rejects expired, future, wrong audience, wrong issuer, unknown kid, unsupported alg and invalid signatures', async () => {
  for (const request of [
    await accessRequest({ exp: 999 }), await accessRequest({ nbf: 1001 }),
    await accessRequest({ aud: ['other'] }), await accessRequest({ iss: 'https://attacker.example' }),
    await accessRequest({}, { kid: 'unknown' }), await accessRequest({}, { alg: 'HS256' }),
  ]) assert.equal((await authorizeRequest(request, accessEnv, authDependencies)).status, 401);
  const signed = await accessRequest();
  const parts = signed.headers.get('Cf-Access-Jwt-Assertion').split('.');
  parts[2] = (parts[2][0] === 'A' ? 'B' : 'A') + parts[2].slice(1);
  const invalid = new Request(signed, { headers: { 'Cf-Access-Jwt-Assertion': parts.join('.') } });
  assert.equal((await authorizeRequest(invalid, accessEnv, authDependencies)).status, 401);
});

test('plain email headers and missing Access configuration are never authentication', async () => {
  const request = new Request(`${origin}/`, { headers: { 'Cf-Access-Authenticated-User-Email': 'operator@example.com' } });
  assert.equal((await authorizeRequest(request, accessEnv, authDependencies)).status, 401);
  assert.equal((await authorizeRequest(await accessRequest(), { ...accessEnv, ACCESS_AUD: '' }, authDependencies)).status, 401);
});

test('machine credential admits only the exact audit operation on the configured host', async () => {
  const env = {PUBLIC_ORIGIN: origin, ORRERY_AUDIT_TOKEN_SHA256: Buffer.from(await webcrypto.subtle.digest('SHA-256', new TextEncoder().encode(token))).toString('hex')};
  const call = (url, method, credential) => authorizeRequest(new Request(url, {
    method, headers: {Authorization: 'Bearer ' + credential}
  }), env, {crypto: webcrypto});
  assert.equal(await call(origin + '/api/audit', 'POST', token), null);
  for (const path of ['/api/bootstrap', '/api/config', '/__admin/restart']) {
    assert.ok(await call(origin + path, 'POST', token));
  }
  assert.ok(await call(origin + '/api/audit', 'GET', token));
  assert.ok(await call(origin + '/api/audit', 'POST', 'invalid'));
  assert.ok(await call('https://other.example/api/audit', 'POST', token));
});

test('authenticated audit reaches the container with a CSRF session and without the service bearer', async () => {
  const paths = [];
  const f = fixture({onPublic(request) {
    const path = new URL(request.url).pathname;
    paths.push(path);
    assert.equal(request.headers.get('Authorization'), null);
    assert.equal(request.headers.get('X-Orrery-Connector'), null);
    if (path === '/api/bootstrap') return Response.json({csrf_token: 'test-session'});
    assert.equal(request.headers.get('X-CSRF-Token'), 'test-session');
    return Response.json({status: 'completed'});
  }});
  f.env.ORRERY_AUDIT_TOKEN_SHA256 = Buffer.from(await webcrypto.subtle.digest('SHA-256', new TextEncoder().encode(token))).toString('hex');
  const response = await f.controller.fetch(new Request(origin + '/api/audit', {
    method: 'POST', headers: {Authorization: 'Bearer ' + token, 'X-Orrery-Connector': '1'}, body: '{}'
  }));
  assert.equal(response.status, 200);
  assert.deepEqual(paths, ['/api/bootstrap', '/api/audit']);
});
