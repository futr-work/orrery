import { serveUI } from './ui.mjs';

// Platform-independent controller; platform bindings are injected for Node tests.
const STATE_KEY = 'state/orrery.sqlite3';
const MAX_DATABASE_BYTES = 64 * 1024 * 1024;
const IDLE_MS = 5 * 60 * 1000;
const ACTIVE_MS = 65 * 60 * 1000;
const CHECKPOINT_MS = 30 * 1000;
const CHECKPOINT_WRITE_GAP_MS = 1100;
// Cloudflare's Containers SDK identifies this assignment-pending condition by
// the same fixed platform text (src/lib/container.ts NO_CONTAINER_INSTANCE_ERROR).
const NO_CONTAINER_INSTANCE_ERROR = 'there is no container instance that can be provided to this durable object';
const jwksCache = new Map();
const diagnosticStages = new Set(['configuration', 'recovery', 'start', 'inactivity', 'health', 'restore', 'checkpoint', 'activity', 'request', 'restart']);
const knownFailureCodes = new Map([
  ['Cloud persistence configuration required', 'cloud_configuration_required'],
  ['Lost runtime has unconfirmed durable state', 'unconfirmed_durable_state'],
  ['Required durable snapshot is missing', 'durable_snapshot_missing'],
  ['Invalid durable snapshot size', 'durable_snapshot_size_invalid'],
  ['Durable snapshot restore failed', 'durable_restore_failed'],
  ['Invalid container checkpoint', 'checkpoint_invalid'],
  ['Durable checkpoint write failed', 'checkpoint_write_failed'],
  ['Container status unavailable', 'status_unavailable'],
  ['Invalid container status', 'status_invalid'],
  ['Checkpoint pacing clock is invalid', 'checkpoint_clock_invalid'],
]);

function safeFailureCode(error) {
  if (knownFailureCodes.has(error?.message)) return knownFailureCodes.get(error.message);
  const message = String(error?.message || '').toLowerCase();
  if (message.includes(NO_CONTAINER_INSTANCE_ERROR)) return 'container_instance_pending';
  if (message.includes('already running')) return 'container_already_running';
  if (message.includes('not running')) return 'container_not_running';
  if (message.includes('connection refused')) return 'connection_refused';
  if (message.includes('not listening')) return 'port_unavailable';
  if (message.includes('timeout') || error?.name === 'TimeoutError') return 'operation_timeout';
  if (error?.name === 'AbortError') return 'operation_aborted';
  return 'runtime_error';
}

function taggedFailure(error, stage) {
  if (error?.orreryDiagnostic) return error;
  // Retain only fixed codes. Platform exception messages may include URLs or
  // credentials, so neither the message, stack, nor cause is copied to logs.
  const tagged = new Error('Orrery runtime unavailable');
  tagged.orreryDiagnostic = {
    stage: diagnosticStages.has(stage) ? stage : 'request',
    code: safeFailureCode(error),
    error_name: ['Error', 'TypeError', 'RangeError', 'AbortError', 'TimeoutError'].includes(error?.name) ? error.name : 'Error',
  };
  return tagged;
}

async function publicBody(request) {
  if (!request.body) return null;
  const declared = request.headers.get('Content-Length');
  if (declared !== null && (!/^\d+$/.test(declared) || Number(declared) > 65536)) {
    throw Object.assign(new Error('Request body exceeds the JSON limit'), { status: 413 });
  }
  const reader = request.body.getReader();
  const chunks = [];
  let length = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      length += value.byteLength;
      if (length > 65536) {
        await reader.cancel();
        throw Object.assign(new Error('Request body exceeds the JSON limit'), { status: 413 });
      }
      chunks.push(value);
    }
  } finally { reader.releaseLock(); }
  if (declared !== null && Number(declared) !== length) throw Object.assign(new Error('Invalid request body length'), { status: 400 });
  const body = new Uint8Array(length);
  let offset = 0;
  for (const chunk of chunks) { body.set(chunk, offset); offset += chunk.byteLength; }
  return body;
}

function json(value, status = 200) {
  return Response.json(value, { status, headers: { 'Cache-Control': 'no-store' } });
}

function privatePath(pathname) {
  let path;
  try { path = decodeURIComponent(pathname); } catch { return true; }
  return path === '/__cloud' || path.startsWith('/__cloud/');
}

function decodePart(part) {
  if (!/^[A-Za-z0-9_-]+$/.test(part)) throw new Error('Invalid JWT encoding');
  const raw = atob(part.replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from(raw, (char) => char.charCodeAt(0));
}

/** Match RS256 signing keys against the fixed Access team, never a JWT URL. */
export async function verifyAccessJWT(request, env, { fetchImpl = fetch, now = Date.now, cryptoImpl = crypto } = {}) {
  const team = env.ACCESS_TEAM_DOMAIN;
  if (!/^[a-z0-9-]+\.cloudflareaccess\.com$/.test(team || '') || !env.ACCESS_AUD) {
    throw new Error('Access configuration is required');
  }
  const token = request.headers.get('Cf-Access-Jwt-Assertion');
  if (!token || token.length > 16384) throw new Error('Access authentication required');
  const parts = token.split('.');
  if (parts.length !== 3) throw new Error('Invalid Access token');
  const header = JSON.parse(new TextDecoder().decode(decodePart(parts[0])));
  const claims = JSON.parse(new TextDecoder().decode(decodePart(parts[1])));
  const seconds = now() / 1000;
  if (header.alg !== 'RS256' || typeof header.kid !== 'string' || !header.kid || header.kid.length > 256 || header.crit) {
    throw new Error('Unsupported Access signing key');
  }
  const audiences = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
  if (claims.iss !== `https://${team}` || !audiences.includes(env.ACCESS_AUD)
      || !Number.isFinite(claims.exp) || claims.exp <= seconds
      || (claims.nbf !== undefined && (!Number.isFinite(claims.nbf) || claims.nbf > seconds))) {
    throw new Error('Invalid Access claims');
  }
  const cacheKey = `${team}:${env.ACCESS_AUD}`;
  let entry = jwksCache.get(cacheKey);
  async function loadKeys() {
    const response = await fetchImpl(`https://${team}/cdn-cgi/access/certs`, { signal: AbortSignal.timeout(10000) });
    if (!response.ok) throw new Error('Access signing keys unavailable');
    const body = await response.json();
    if (!Array.isArray(body.keys) || body.keys.length > 32) throw new Error('Invalid Access signing keys');
    entry = { keys: body.keys, expires: now() + 300000 };
    jwksCache.set(cacheKey, entry);
  }
  if (!entry || entry.expires <= now()) await loadKeys();
  let jwk = entry.keys.find((key) => key.kid === header.kid);
  if (!jwk) {
    // Refresh once for key rotation. Unknown keys still fail closed.
    await loadKeys();
    jwk = entry.keys.find((key) => key.kid === header.kid);
  }
  if (!jwk || jwk.kty !== 'RSA' || jwk.alg !== 'RS256' || (jwk.use && jwk.use !== 'sig')) {
    throw new Error('Unknown Access signing key');
  }
  const key = await cryptoImpl.subtle.importKey('jwk', jwk, { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' }, false, ['verify']);
  const valid = await cryptoImpl.subtle.verify('RSASSA-PKCS1-v1_5', key, decodePart(parts[2]), new TextEncoder().encode(parts.slice(0, 2).join('.')));
  if (!valid) throw new Error('Invalid Access signature');
  return claims;
}

function isAuditCall(request) {
  return request.method === 'POST' && new URL(request.url).pathname === '/api/audit';
}

async function hasAuditCredential(request, env, cryptoImpl) {
  const bearer = /^Bearer ([^ ]+)$/.exec(request.headers.get('Authorization') || '');
  if (!bearer || !/^[a-f0-9]{64}$/.test(env.ORRERY_AUDIT_TOKEN_SHA256 || '')) return false;
  const hash = new Uint8Array(await cryptoImpl.subtle.digest('SHA-256', new TextEncoder().encode(bearer[1])));
  let mismatch = 0;
  for (let i = 0; i < hash.length; i++) {
    mismatch |= hash[i] ^ parseInt(env.ORRERY_AUDIT_TOKEN_SHA256.slice(2 * i, 2 * i + 2), 16);
  }
  return mismatch === 0;
}

export async function authorizeRequest(request, env, dependencies = {}) {
  const url = new URL(request.url);
  let origin;
  try { origin = new URL(env.PUBLIC_ORIGIN); } catch { return json({ error: 'Public origin configuration required' }, 503); }
  if (origin.protocol !== 'https:' || origin.origin !== env.PUBLIC_ORIGIN) return json({ error: 'Public origin configuration required' }, 503);
  if (url.origin !== origin.origin) return json({ error: 'Host not allowed' }, 403);
  if (privatePath(url.pathname)) return json({ error: 'Not found' }, 404);
  if (isAuditCall(request)) {
    if (await hasAuditCredential(request, env, dependencies.crypto || globalThis.crypto)) return null;
  }
  try { await verifyAccessJWT(request, env, dependencies); } catch { return json({ error: 'Access authentication required' }, 401); }
  return null;
}

export async function handleWorkerRequest(request, env, dependencies = {}) {
  const denied = await authorizeRequest(request, env, dependencies);
  if (denied) return denied;
  if (request.method === 'GET' && new URL(request.url).pathname === '/api/ui-version' && env.UI_VERSION) {
    return json({ version: env.UI_VERSION });
  }
  const ui = await serveUI(request, env);
  if (ui) return ui;
  const id = env.ORRERY_CONTAINER.idFromName('orrery-singleton');
  const response = await env.ORRERY_CONTAINER.get(id).fetch(request);
  if (env.UI_ASSETS_PREFIX && request.method === 'GET' && new URL(request.url).pathname === '/api/bootstrap' && response.ok) {
    const headers = new Headers(response.headers);
    headers.delete('Content-Length'); headers.delete('Content-Encoding');
    return Response.json({ ...await response.json(), ui_version: env.UI_VERSION }, { status: response.status, headers });
  }
  return response;
}

async function secretMatches(actual, expected, cryptoImpl) {
  if (!actual || !expected || expected.length < 32) return false;
  // Compare fixed-size digests rather than exiting at the first unequal byte.
  const encoder = new TextEncoder();
  const [left, right] = await Promise.all([
    cryptoImpl.subtle.digest('SHA-256', encoder.encode(actual)),
    cryptoImpl.subtle.digest('SHA-256', encoder.encode(expected)),
  ]);
  const a = new Uint8Array(left), b = new Uint8Array(right);
  let mismatch = 0;
  for (let i = 0; i < a.length; i++) mismatch |= a[i] ^ b[i];
  return mismatch === 0;
}

export class OrreryController {
  constructor(ctx, env, dependencies = {}) {
    this.ctx = ctx;
    this.env = env;
    this.now = dependencies.now || Date.now;
    this.sleep = dependencies.sleep || ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
    this.crypto = dependencies.cryptoImpl || crypto;
    this.FixedLengthStream = dependencies.FixedLengthStreamImpl || globalThis.FixedLengthStream;
    this.authorize = dependencies.authorize || ((request) => authorizeRequest(request, env, dependencies));
    this.report = dependencies.report || ((record) => console.error(JSON.stringify(record)));
    this.readinessStage = null;
    this.starting = null;
    this.ready = false;
    this.checkpoints = Promise.resolve();
    this.unconfirmedCheckpoint = false;
    this.housekeeping = Promise.resolve();
    this.inFlight = 0;
    this.drain = [];
    this.stopping = false;
  }

  async initialize() {
    if (this.ctx.container?.running) {
      try { await this.setInactivityTimeout(); }
      catch (error) {
        // A running flag can precede VM assignment. The request readiness gate
        // will poll health and retry the timeout after the process is reachable.
        if (!String(error?.message || error).toLowerCase().includes(NO_CONTAINER_INSTANCE_ERROR)) {
          throw taggedFailure(error, 'inactivity');
        }
      }
    }
  }

  async setInactivityTimeout() {
    if (this.ctx.container.setInactivityTimeout) await this.ctx.container.setInactivityTimeout(IDLE_MS);
  }

  portFetch(path, options = {}) {
    const headers = new Headers(options.headers);
    headers.set('X-Orrery-Cloud-Token', this.env.ORRERY_CLOUD_TOKEN);
    return this.ctx.container.getTcpPort(8787).fetch(`http://container:8787${path}`, {
      ...options, headers, signal: AbortSignal.timeout(30000),
    });
  }

  fixedLengthBody(body, size) {
    const stream = new this.FixedLengthStream(size);
    const completion = body.pipeTo(stream.writable);
    // Register immediately, and also await completion alongside the consumer.
    this.ctx.waitUntil?.(completion);
    completion.catch(() => {});
    return { body: stream.readable, completion };
  }

  async ensureReady() {
    if (!this.ctx.container) throw new Error('Container binding unavailable');
    if (this.ready && this.ctx.container.running) return;
    if (!this.starting) {
      this.starting = this.prepareContainer().finally(() => { this.starting = null; });
    }
    await this.starting;
  }

  async fenceRecovery() {
    while (true) {
      const pending = this.checkpoints;
      await pending;
      const unconfirmed = await this.ctx.storage.get('checkpointUnconfirmed');
      if (pending !== this.checkpoints) continue;
      if (unconfirmed || this.unconfirmedCheckpoint) throw new Error('Lost runtime has unconfirmed durable state');
      return;
    }
  }

  async prepareContainer() {
    this.readinessStage = 'configuration';
    try {
      this.ready = false;
      if (!this.env.ORRERY_CLOUD_TOKEN || this.env.ORRERY_CLOUD_TOKEN.length < 32 || !this.env.ORRERY_STATE) {
        throw new Error('Cloud persistence configuration required');
      }
      const deadline = this.now() + 90000;
      let startAttempts = 0;
      let nextStartAt = this.now();
      const startContainer = async () => {
        // A prior request may still be writing the lost runtime's last snapshot.
        // Do not read an older R2 object or start serving a replacement until
        // the entire prior checkpoint chain has settled durably.
        this.readinessStage = 'recovery';
        await this.fenceRecovery();
        if (this.now() >= deadline) return false;
        this.readinessStage = 'start';
        startAttempts++;
        nextStartAt = this.now() + 30000;
        const containerEnv = {
          ORRERY_CLOUD_TOKEN: this.env.ORRERY_CLOUD_TOKEN,
          ORRERY_PUBLIC_ORIGIN: this.env.PUBLIC_ORIGIN,
        };
        for (const key of [
          'ORRERY_MEASUREMENT_AUTHORITY',
          'ORRERY_MEASUREMENT_FREEZE_WRITES',
          'ORRERY_MEASUREMENT_POD_URL',
          'ORRERY_MEASUREMENT_POD_TOKEN',
          'ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN',
          'ORRERY_MEASUREMENT_TENANT_ID',
          'ORRERY_MEASUREMENT_RESOURCE_MAP',
          'ORRERY_MEASUREMENT_RESOURCE_MAP_FILE',
          'ORRERY_MEASUREMENT_POD_VERSION',
          'ORRERY_MEASUREMENT_POD_TIMEOUT_S',
          'ORRERY_MEASUREMENT_POD_MAX_BYTES',
          'ORRERY_MEASUREMENT_POD_BATCH_SIZE',
          'ORRERY_MEASUREMENT_ALLOW_LOOPBACK_HTTP',
          'ORRERY_ACCOUNTS_POD_URL',
          'ORRERY_ACCOUNTS_POD_TOKEN',
          'ORRERY_ACCOUNTS_TENANT_ID',
          'ORRERY_ACCOUNTS_ALLOW_LOOPBACK',
        ]) {
          const value = this.env[key];
          if (typeof value === 'string' && value.length > 0) {
            containerEnv[key] = value;
          }
        }
        this.ctx.container.start({ env: containerEnv, enableInternet: true });
        return true;
      };
      if (!this.ctx.container.running) await startContainer();
      this.readinessStage = 'health';
      let health;
      let attempts = 0, lastHealthStatus = null, lastHealthError = null;
      for (; attempts < 360 && this.now() < deadline;) {
        attempts++;
        this.readinessStage = 'health';
        try {
          const response = await this.ctx.container.getTcpPort(8787).fetch('http://container:8787/__cloud/health', {
            headers: { 'X-Orrery-Cloud-Token': this.env.ORRERY_CLOUD_TOKEN },
            signal: AbortSignal.timeout(Math.max(1, Math.min(5000, deadline - this.now()))),
          });
          lastHealthStatus = response.status;
          if (response.ok) { health = await response.json(); break; }
        } catch (error) { lastHealthError = safeFailureCode(error); }
        // Assignment can stay unavailable for several probes. Space the three
        // start attempts across the readiness window instead of exhausting
        // them immediately, and continue polling after the last attempt.
        if (!this.ctx.container.running && startAttempts < 3 && this.now() >= nextStartAt) await startContainer();
        const remaining = deadline - this.now();
        if (remaining > 0) await this.sleep(Math.min(250, remaining));
      }
      if (!health || typeof health.ready !== 'boolean' || !health.boot_id) {
        const error = taggedFailure(new Error('Container readiness timed out'), 'health');
        error.orreryDiagnostic.code = 'readiness_timeout';
        Object.assign(error.orreryDiagnostic, {
          attempts, start_attempts: startAttempts, elapsed_ms: 90000 - Math.max(0, deadline - this.now()),
          container_running: Boolean(this.ctx.container.running),
          last_health_status: lastHealthStatus, last_health_error: lastHealthError,
        });
        throw error;
      }
      this.readinessStage = 'inactivity';
      await this.setInactivityTimeout();
      if (!health.ready) {
        // A VM may already be running while its original Python process has been
        // replaced. Readiness, rather than VM liveness, determines restore safety.
        this.readinessStage = 'recovery';
        await this.fenceRecovery();
        this.readinessStage = 'restore';
        const object = await this.env.ORRERY_STATE.get(STATE_KEY);
        const headers = {};
        let body;
        if (object) {
          if (!object.size || object.size > MAX_DATABASE_BYTES) throw new Error('Invalid durable snapshot size');
          body = object.body;
          headers['Content-Length'] = String(object.size);
          if (object.customMetadata?.sha256) headers['X-Orrery-DB-SHA256'] = object.customMetadata.sha256;
        } else {
          if (this.env.STATE_REQUIRED !== 'false') throw new Error('Required durable snapshot is missing');
          headers['X-Orrery-Empty-State'] = '1';
          headers['Content-Length'] = '0';
        }
        const upload = body ? this.fixedLengthBody(body, object.size) : null;
        const [restored] = await Promise.all([
          this.portFetch('/__cloud/restore', { method: 'POST', headers, body: upload?.body }),
          upload?.completion,
        ]);
        if (!restored.ok) throw new Error('Durable snapshot restore failed');
      }
      this.ready = true;
    } catch (error) {
      throw taggedFailure(error, this.readinessStage);
    } finally { this.readinessStage = null; }
  }

  reportFailure(error, stage) {
    const diagnostic = taggedFailure(error, stage).orreryDiagnostic;
    this.report({ event: 'orrery_runtime_failure', ...diagnostic });
    return diagnostic;
  }

  async paceCheckpointWrite() {
    const lastAttemptAt = await this.ctx.storage.get('lastCheckpointAttemptAt');
    if (Number.isFinite(lastAttemptAt)) {
      let remaining = lastAttemptAt + CHECKPOINT_WRITE_GAP_MS - this.now();
      // A future timestamp or a nonadvancing clock must not create an unbounded
      // sleep or permit writes inside R2's one-write-per-second key limit.
      if (remaining > CHECKPOINT_WRITE_GAP_MS) throw new Error('Checkpoint pacing clock is invalid');
      for (let attempt = 0; remaining > 0 && attempt < 4; attempt++) {
        await this.sleep(remaining);
        remaining = lastAttemptAt + CHECKPOINT_WRITE_GAP_MS - this.now();
      }
      if (remaining > 0) throw new Error('Checkpoint pacing clock is invalid');
    }
    await this.ctx.storage.put('lastCheckpointAttemptAt', this.now());
  }

  checkpoint() {
    // Both snapshot creation and put are serialized. Serializing only the put
    // would allow an older request's snapshot to overwrite newer state.
    const next = this.checkpoints.then(async () => {
      try {
        this.unconfirmedCheckpoint = true;
        await this.ctx.storage.put('checkpointUnconfirmed', true);
        const snapshot = await this.portFetch('/__cloud/checkpoint');
        const size = Number(snapshot.headers.get('Content-Length'));
        const sha256 = snapshot.headers.get('X-Orrery-DB-SHA256');
        if (!snapshot.ok || !snapshot.body || !Number.isSafeInteger(size) || size <= 0 || size > MAX_DATABASE_BYTES || !/^[a-f0-9]{64}$/i.test(sha256 || '')) {
          throw new Error('Invalid container checkpoint');
        }
        await this.paceCheckpointWrite();
        const upload = this.fixedLengthBody(snapshot.body, size);
        const [saved] = await Promise.all([
          this.env.ORRERY_STATE.put(STATE_KEY, upload.body, {
            httpMetadata: { contentType: 'application/vnd.sqlite3' },
            customMetadata: { sha256: sha256.toLowerCase(), savedAt: new Date(this.now()).toISOString() },
          }),
          upload.completion,
        ]);
        if (!saved) throw new Error('Durable checkpoint write failed');
        await this.ctx.storage.delete('checkpointUnconfirmed');
        this.unconfirmedCheckpoint = false;
      } catch (error) { throw taggedFailure(error, 'checkpoint'); }
    });
    this.checkpoints = next.catch(() => {});
    return next;
  }

  activity(touch = false) {
    const next = this.housekeeping.then(async () => {
      try {
        const now = this.now();
        let lastRequest = await this.ctx.storage.get('lastRequestAt');
        if (touch || !lastRequest) {
          lastRequest = now;
          await this.ctx.storage.put('lastRequestAt', now);
        }
        const response = await this.portFetch('/__cloud/status');
        if (!response.ok) throw new Error('Container status unavailable');
        const status = await response.json();
        if (!status.ready || !Number.isSafeInteger(status.active_jobs) || status.active_jobs < 0) throw new Error('Invalid container status');
        let deadline = await this.ctx.storage.get('activeDeadline');
        if (status.active_jobs > 0 && !deadline) {
          deadline = now + ACTIVE_MS;
          await this.ctx.storage.put('activeDeadline', deadline);
        } else if (status.active_jobs === 0 && deadline) {
          await this.ctx.storage.delete('activeDeadline');
          deadline = null;
        }
        const active = status.active_jobs > 0;
        const expired = active ? now >= deadline : now >= lastRequest + IDLE_MS;
        await this.ctx.storage.setAlarm(active
          ? (expired ? now + CHECKPOINT_MS : Math.min(now + CHECKPOINT_MS, deadline))
          : Math.max(now + 1000, lastRequest + IDLE_MS));
        return { active, expired };
      } catch (error) { throw taggedFailure(error, 'activity'); }
    });
    this.housekeeping = next.catch(() => {});
    return next;
  }

  async fetch(request) {
    const denied = await this.authorize(request);
    if (denied) return denied;
    const url = new URL(request.url);
    if (privatePath(url.pathname)) return json({ error: 'Not found' }, 404);
    if (url.pathname.startsWith('/__admin')) {
      if (url.pathname !== '/__admin/restart' || request.method !== 'POST') return json({ error: 'Not found' }, 404);
      if (!await secretMatches(request.headers.get('X-Orrery-Admin-Token'), this.env.ORRERY_CLOUD_TOKEN, this.crypto)) return json({ error: 'Admin authentication required' }, 403);
      return this.restart();
    }
    if (this.stopping) return json({ error: 'Container restart in progress; retry shortly' }, 503);
    this.inFlight++;
    try {
      // Native JSON endpoints cap payloads at 64KiB. A bounded buffer gives the
      // container an exact Content-Length even for HTTP/2 chunked browser input.
      const body = await publicBody(request);
      await this.ensureReady();
      const headers = new Headers(request.headers);
      headers.delete('X-Orrery-Cloud-Token');
      headers.delete('X-Orrery-Admin-Token');
      headers.delete('X-Orrery-Measurement-Phase');
      headers.delete('X-Orrery-Stage-Token');
      headers.delete('Transfer-Encoding');
      if (isAuditCall(request) && headers.has('Authorization')) {
        // Never forward a fleet credential to the application process.
        headers.delete('Authorization');
        headers.delete('X-Orrery-Connector');
        if (await hasAuditCredential(request, this.env, this.crypto)) {
          const bootstrap = await this.portFetch('/api/bootstrap', {headers: {Host: url.host}});
          if (!bootstrap.ok) throw new Error('Audit session unavailable');
          const session = await bootstrap.json();
          if (!session.csrf_token) throw new Error('Audit session unavailable');
          headers.set('X-CSRF-Token', session.csrf_token);
        }
      }
      if (body) headers.set('Content-Length', String(body.byteLength));
      // Keep browser Origin/Referer intact so the Python CSRF boundary can
      // reject foreign origins. Only the transport address changes.
      headers.set('Host', url.host);
      const target = `http://container:8787${url.pathname}${url.search}`;
      const normalizedPath = url.pathname.replace(/\/+$/, '') || '/';
      const isPodMeasurementImport = request.method === 'POST'
        && normalizedPath === '/api/measurement/import'
        && String(this.env.ORRERY_MEASUREMENT_AUTHORITY || '').trim().toLowerCase() === 'pod';
      let backend;
      if (isPodMeasurementImport) {
        // Two-phase hosted import durability (#11):
        // 1. Stage raw evidence bytes & lease in SQLite without publishing to the pod.
        // 2. Durably checkpoint SQLite to R2 BEFORE remote publication.
        // 3. Publish observations to the pod using the durable stage token.
        // 4. Checkpoint the post-publish state (commit, rollback, or ambiguous preservation).
        const stageHeaders = new Headers(headers);
        stageHeaders.set('X-Orrery-Cloud-Token', this.env.ORRERY_CLOUD_TOKEN);
        stageHeaders.set('X-Orrery-Measurement-Phase', 'stage');
        const stageRes = await this.ctx.container.getTcpPort(8787).fetch(new Request(target, {
          method: 'POST', headers: stageHeaders, body: body ? body.slice() : null, redirect: 'manual',
        }));
        if (!stageRes.ok) {
          await this.activity(true);
          const response = new Response(stageRes.body, stageRes);
          response.headers.delete('X-Orrery-State-Dirty');
          response.headers.set('Cache-Control', 'no-store');
          return response;
        }
        const stageData = await stageRes.json();
        if (!stageData || typeof stageData.stage_token !== 'string' || !stageData.stage_token) {
          throw new Error('Invalid container staged import response');
        }
        await this.checkpoint();
        const publishHeaders = new Headers(headers);
        publishHeaders.set('X-Orrery-Cloud-Token', this.env.ORRERY_CLOUD_TOKEN);
        publishHeaders.set('X-Orrery-Measurement-Phase', 'publish');
        publishHeaders.set('X-Orrery-Stage-Token', stageData.stage_token);
        backend = await this.ctx.container.getTcpPort(8787).fetch(new Request(target, {
          method: 'POST', headers: publishHeaders, body, redirect: 'manual',
        }));
        await Promise.all([this.activity(true), this.checkpoint()]);
      } else {
        backend = await this.ctx.container.getTcpPort(8787).fetch(new Request(target, {
          method: request.method, headers, body, redirect: 'manual',
        }));
        // Establish the bounded housekeeping alarm even if R2 is temporarily
        // unavailable. Persist on successful mutations/API calls OR whenever
        // the backend signals local SQLite state changed (e.g. preserved staged
        // evidence on an ambiguous remote publish 503).
        const stateDirty = backend.headers.get('X-Orrery-State-Dirty') === '1';
        const persist = stateDirty || (backend.ok && (request.method === 'POST' || url.pathname.startsWith('/api/')));
        await Promise.all([this.activity(true), ...(persist ? [this.checkpoint()] : [])]);
      }
      const response = new Response(backend.body, backend);
      response.headers.delete('X-Orrery-State-Dirty');
      response.headers.set('Cache-Control', 'no-store');
      return response;
    } catch (error) {
      if (error.status === 400 || error.status === 413) return json({ error: error.message }, error.status);
      const diagnostic = this.reportFailure(error, 'request');
      const response = json({ error: 'Orrery durable storage or runtime unavailable; retry shortly' }, 503);
      response.headers.set('X-Orrery-Runtime-Error', `${diagnostic.stage}:${diagnostic.code}`);
      return response;
    } finally {
      this.inFlight--;
      if (!this.inFlight) this.drain.splice(0).forEach((resolve) => resolve());
    }
  }

  async restart() {
    if (this.stopping) return json({ error: 'Container restart already in progress' }, 409);
    this.stopping = true;
    try {
      if (this.inFlight) await new Promise((resolve) => this.drain.push(resolve));
      await this.ensureReady();
      await this.checkpoint();
      await this.ctx.container.destroy();
      this.ready = false;
      await this.ctx.storage.deleteAlarm();
      await this.ctx.storage.delete('activeDeadline');
      return json({ restarted: true });
    } catch (error) {
      this.reportFailure(error, 'restart');
      return json({ error: 'Checkpoint failed; container was not restarted' }, 503);
    } finally { this.stopping = false; }
  }

  async alarm() {
    if (this.stopping) return;
    if (!this.ctx.container?.running) {
      this.ready = false;
      await this.ctx.storage.deleteAlarm();
      return;
    }
    await this.ensureReady();
    await this.checkpoint();
    const status = await this.activity();
    if (status.expired && !this.inFlight) {
      // Set the gate before the next await so new requests cannot race destroy.
      this.stopping = true;
      try {
        await this.checkpoint();
        await this.ctx.container.destroy();
        this.ready = false;
        await this.ctx.storage.deleteAlarm();
        await this.ctx.storage.delete('activeDeadline');
      } finally { this.stopping = false; }
    }
  }
}
