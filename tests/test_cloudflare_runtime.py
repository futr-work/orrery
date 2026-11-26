"""Cloud container tests use only temporary databases and loopback HTTP."""
from contextlib import closing
import hashlib
import http.client
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

import cloudflare_server as cloud


TEST_TOKEN = "test-cloud-token-for-temporary-fixtures-only-123456"
PUBLIC_ORIGIN = "https://orrery.example"


class CloudflareRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.servers = []
        self.server = self.start_server("first")

    def start_server(self, name):
        server = cloud.build_server(0, Path(self.tmp.name) / name,
                                    cloud_token=TEST_TOKEN, public_origin=PUBLIC_ORIGIN)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.shutdown)
        self.servers.append(server)
        return server

    def request(self, method, path, body=None, headers=None, *, server=None, internal=False):
        server = server or self.server
        values = {"Host": "orrery.example"}
        if internal:
            values["X-Orrery-Cloud-Token"] = TEST_TOKEN
        values.update(headers or {})
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        try:
            connection.request(method, path, body=body, headers=values)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def empty_restore(self, server=None):
        status, _, body = self.request("POST", "/__cloud/restore", b"",
                                       {"X-Orrery-Empty-State": "1"}, server=server, internal=True)
        self.assertEqual(status, 200, body)

    def test_restore_gate_and_internal_authentication(self):
        for path in ("/", "/api/bootstrap", "/api/health", "/api/projects"):
            self.assertEqual(self.request("GET", path)[0], 503)
        self.assertEqual(self.request("POST", "/api/projects", b"{}")[0], 503)
        self.assertEqual(self.request("OPTIONS", "/api/projects")[0], 503)
        for path in ("health", "status", "checkpoint"):
            self.assertEqual(self.request("GET", f"/__cloud/{path}")[0], 403)
        self.assertEqual(self.request("POST", "/__cloud/restore", b"")[0], 403)
        self.assertEqual(self.request("GET", "/__cloud/health", headers={"X-Orrery-Cloud-Token": "wrong"})[0], 403)
        health = json.loads(self.request("GET", "/__cloud/health", internal=True)[2])
        self.assertFalse(health["ready"])
        self.assertTrue(health["boot_id"])
        self.assertEqual(self.request("GET", "/__cloud/checkpoint", internal=True)[0], 503)
        self.assertEqual(json.loads(self.request("GET", "/__cloud/status", internal=True)[2]), {"ready": False, "active_jobs": 0})
        self.empty_restore()
        self.assertEqual(self.request("GET", "/api/bootstrap")[0], 200)
        self.assertEqual(self.request("POST", "/__cloud/restore", b"", {"X-Orrery-Empty-State": "1"}, internal=True)[0], 409)
        self.assertEqual(json.loads(self.request("GET", "/__cloud/health", internal=True)[2])["boot_id"], health["boot_id"])

    def test_discovery_records_survive_cloud_checkpoint_restore(self):
        self.empty_restore()
        project = self.server.store.list_projects()[0]
        before_projects = self.server.store.list_projects()
        prospect = self.server.discovery.save_prospect(project["id"], {
            "url": "https://directory.example/submit", "kind": "directory"})
        snapshot = self.server.discovery.import_snapshot(project["id"], {
            "client_request_id": "cloud-discovery", "source_url": "https://columbus.tools/",
            "observed_at": "2026-10-01", "metric_kind": "estimated_visits",
            "csv_text": "domain,value\ncompetitor.example,40\n"})
        checkpoint = self.server.checkpoint()
        restored = self.start_server("discovery-restore")
        restored.restore(checkpoint)
        self.assertEqual(restored.store.list_projects(), before_projects)
        overview = restored.discovery.overview(project["id"])
        self.assertEqual(overview["prospects"][0], prospect)
        self.assertEqual(overview["snapshots"][0], snapshot)
        self.assertFalse(overview["capabilities"]["automatic_submission"])

    def test_invalid_restore_is_fail_closed_and_temporary_files_removed(self):
        cases = [
            (b"", {}),
            (b"not a database", {}),
            (cloud.SQLITE_HEADER + b"corrupt" * 40, {}),
            (b"bytes", {"X-Orrery-Empty-State": "1"}),
            (b"", {"X-Orrery-Empty-State": "1", "X-Orrery-DB-SHA256": "0" * 64}),
        ]
        for body, headers in cases:
            with self.subTest(body_length=len(body), headers=headers):
                self.assertEqual(self.request("POST", "/__cloud/restore", body, headers, internal=True)[0], 400)
                self.assertFalse(self.server.ready)
        self.assertEqual(self.request("POST", "/__cloud/restore", b"", {"Content-Length": str(cloud.MAX_DATABASE_BYTES + 1)}, internal=True)[0], 413)
        self.assertEqual(self.request("POST", "/__cloud/restore", b"", {"Content-Length": "-1"}, internal=True)[0], 400)
        self.assertEqual(self.request("POST", "/__cloud/restore", b"", {"Transfer-Encoding": "chunked"}, internal=True)[0], 400)
        self.assertFalse(self.server.ready)
        self.assertFalse(list(self.server.store.data_dir.glob("orrery-restore-*")))

    def populate_records(self):
        store = self.server.store
        project = store.create_project({"name": "Runtime fixture", "brand": "Fixture", "domain": "fixture.example", "scenario": "software"})
        scan, _ = store.create_site_scan({"url": "https://fixture.example/", "client_request_id": "fixture-scan"})
        store.update_site_scan(scan["id"], {"status": "running", "pages": [{"url": "https://fixture.example/", "source_analysis": {"basis": "captured HTML", "answer": "Fixture retained source evidence."}}]})
        mission, _ = store.create_mission({"project_id": project["id"], "client_request_id": "fixture-mission", "intent": "Fixture analysis", "mode": "sandbox"})
        store.add_answer(mission["id"], {"id": "answer_fixture", "text": "Recorded answer", "source_analysis": {"basis": "captured HTML", "citations": ["https://fixture.example/"]}})
        store.add_source(mission["id"], {"id": "source_fixture", "url": "https://fixture.example/", "title": "Fixture source", "text": "Recorded source evidence", "kind": "captured_html", "is_synthetic": False})
        store.add_task(mission["id"], "Source", "Inspect frozen source", "fixture")
        store.mark_running(mission["id"])
        fact = self.server.workers.save_fact(project["id"], {"claim": "Fixture supports retained evidence.", "source_url": "https://fixture.example/", "supporting_quote": "retained evidence", "availability": "released", "reviewer": "fixture"})
        return project, scan, mission, fact

    def test_checkpoint_restores_records_and_schema_and_recovers_jobs_without_dispatch(self):
        self.empty_restore()
        project, scan, mission, fact = self.populate_records()
        original_mission = self.server.store.get_mission(mission["id"])
        self.assertEqual(json.loads(self.request("GET", "/__cloud/status", internal=True)[2]), {"ready": True, "active_jobs": 2})
        status, headers, body = self.request("GET", "/__cloud/checkpoint", internal=True)
        self.assertEqual(status, 200)
        self.assertEqual(int(headers["Content-Length"]), len(body))
        self.assertEqual(headers["X-Orrery-DB-SHA256"], hashlib.sha256(body).hexdigest())
        self.assertTrue(body.startswith(cloud.SQLITE_HEADER))
        target = self.start_server("restored")
        with patch.object(target.runner, "dispatch", side_effect=AssertionError("must not dispatch")), patch.object(target.scan_runner, "dispatch", side_effect=AssertionError("must not crawl")):
            result = self.request("POST", "/__cloud/restore", body, {"X-Orrery-DB-SHA256": headers["X-Orrery-DB-SHA256"]}, server=target, internal=True)
        self.assertEqual(result[0], 200, result[2])
        self.assertEqual(target.store.get_project(project["id"]), project)
        restored = target.store.get_mission(mission["id"])
        self.assertEqual(restored["id"], mission["id"])
        self.assertEqual(restored["answers"], original_mission["answers"])
        self.assertEqual(restored["sources"], original_mission["sources"])
        self.assertEqual(restored["status"], "failed")
        self.assertEqual(restored["stopping_reason"], "server_restarted")
        self.assertTrue(all(task["status"] == "failed" for task in restored["tasks"]))
        restored_scan = target.store.get_site_scan(scan["id"])
        self.assertEqual(restored_scan["status"], "partial")
        self.assertEqual(restored_scan["pages"], self.server.store.get_site_scan(scan["id"])["pages"])
        with closing(target.store._connect()) as conn:
            stored_fact = json.loads(conn.execute("SELECT data_json FROM worker_facts WHERE id = ?", (fact["id"],)).fetchone()[0])
            self.assertEqual(stored_fact, fact)
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"projects", "missions", "site_scans", "growth_imports", "growth_cycles", "worker_facts", "worker_briefs", "worker_evidence_gaps"} <= tables)
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(target.active_jobs(), 0)
        self.assertFalse(target.runner._futures)
        self.assertFalse(target.scan_runner._futures)
        self.assertNotEqual(target.boot_id, self.server.boot_id)
        self.assertFalse(list(target.store.data_dir.glob("orrery-restore-*")))
        self.assertFalse(list(self.server.store.data_dir.glob("orrery-checkpoint-*")))

    def test_completed_snapshot_roundtrip_preserves_logical_database_exactly(self):
        self.empty_restore()
        project = self.server.store.create_project({"name": "Exact fixture", "brand": "Exact", "domain": "exact.example", "scenario": "local"})
        snapshot = self.server.checkpoint()
        target = self.start_server("exact")
        target.restore(snapshot, digest=hashlib.sha256(snapshot).hexdigest())
        with closing(self.server.store._connect()) as before, closing(target.store._connect()) as after:
            self.assertEqual(list(before.iterdump()), list(after.iterdump()))
        self.assertEqual(target.store.get_project(project["id"]), project)

    def test_checksum_failure_and_oversize_checkpoint_never_return_partial_data(self):
        self.empty_restore()
        snapshot = self.server.checkpoint()
        target = self.start_server("bad-checksum")
        self.assertEqual(self.request("POST", "/__cloud/restore", snapshot, {"X-Orrery-DB-SHA256": "0" * 64}, server=target, internal=True)[0], 400)
        self.assertFalse(target.ready)
        with patch.object(cloud, "MAX_DATABASE_BYTES", 1):
            status, headers, body = self.request("GET", "/__cloud/checkpoint", internal=True)
        self.assertEqual(status, 503)
        self.assertNotIn("X-Orrery-DB-SHA256", headers)
        self.assertFalse(body.startswith(cloud.SQLITE_HEADER))
        self.assertFalse(list(self.server.store.data_dir.glob("orrery-checkpoint-*")))

    def test_incompatible_sqlite_schema_does_not_replace_existing_database(self):
        path = Path(self.tmp.name) / "incompatible.sqlite3"
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("CREATE TABLE projects (id TEXT PRIMARY KEY)")
            conn.commit()
        before = self.server.store.list_projects()
        status, _, _ = self.request("POST", "/__cloud/restore", path.read_bytes(), internal=True)
        self.assertEqual(status, 400)
        self.assertFalse(self.server.ready)
        self.assertEqual(self.server.store.list_projects(), before)
        self.assertFalse(list(self.server.store.data_dir.glob("orrery-restore-*")))

    def test_original_host_csrf_and_origin_guards_remain_and_capabilities_are_hosted(self):
        self.empty_restore()
        bootstrap = json.loads(self.request("GET", "/api/bootstrap")[2])
        self.assertFalse(bootstrap["capabilities"]["local_only"])
        self.assertEqual(bootstrap["capabilities"]["hosting"], "cloudflare")
        headers = {"X-CSRF-Token": bootstrap["csrf_token"], "Content-Type": "application/json", "Origin": PUBLIC_ORIGIN}
        payload = json.dumps({"name": "HTTP fixture", "brand": "HTTP", "domain": "http.example", "scenario": "local"}).encode()
        self.assertEqual(self.request("POST", "/api/projects", payload, {"Origin": PUBLIC_ORIGIN})[0], 403)
        self.assertEqual(self.request("POST", "/api/projects", payload, {**headers, "Origin": "https://foreign.example"})[0], 403)
        self.assertEqual(self.request("POST", "/api/projects", payload, {**headers, "Referer": "https://foreign.example/page"})[0], 403)
        self.assertEqual(self.request("GET", "/api/bootstrap", headers={"Host": "foreign.example"})[0], 403)
        self.assertEqual(self.request("GET", "/__cloud/health", headers={"Host": "foreign.example"}, internal=True)[0], 403)
        self.assertEqual(self.request("POST", "/api/projects", payload, headers)[0], 200)
        self.assertEqual(self.request("GET", "/api/bootstrap", headers={"Host": f"container:{self.server.server_port}"})[0], 200)
        self.assertEqual(self.request("OPTIONS", "/api/projects", headers={"Origin": "https://foreign.example"})[0], 403)

    def test_configuration_requires_secure_explicit_values(self):
        for origin in ("", "http://orrery.example", "https://orrery.example/", "https://user@orrery.example", "https://orrery.example?x", "https://orrery.example:bad"):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                cloud.validate_origin(origin)
        self.assertEqual(cloud.validate_origin("http://127.0.0.1:8787", allow_loopback_http=True), "http://127.0.0.1:8787")
        with self.assertRaises(ValueError):
            cloud.validate_origin("http://orrery.example", allow_loopback_http=True)
        with self.assertRaises(ValueError):
            cloud.build_server(0, Path("relative"), cloud_token=TEST_TOKEN, public_origin=PUBLIC_ORIGIN)
        for token in ("", "short", " " * 40, "é" * 40):
            with self.subTest(token_length=len(token)), self.assertRaises(ValueError):
                cloud.build_server(0, Path(self.tmp.name) / "invalid", cloud_token=token, public_origin=PUBLIC_ORIGIN)
        self.assertFalse((Path(self.tmp.name) / "invalid").exists())

    def test_two_phase_measurement_import_requires_cloud_token_and_checkpoints_staged_bytes(self):
        import base64
        from tests.test_measurement_pod import _FakeMeasurementPodState, _sample_gsc_zip, _start_fake_pod
        from measurement_pod import MeasurementPodClient, MeasurementPodConfig, build_explicit_resource_map
        from measurement import MeasurementService

        self.empty_restore()
        pod_state = _FakeMeasurementPodState()
        pod_server, pod_url = _start_fake_pod(pod_state)
        try:
            rmap = build_explicit_resource_map(["callfinix.com"], tenant_id="orrery", raw_evidence_allowed=True)
            pod_client = MeasurementPodClient(MeasurementPodConfig(
                base_url=pod_url,
                bearer_token="scoped-orrery-token",
                raw_evidence_token="scoped-raw-evidence-token",
                resource_map=rmap,
                tenant_id="orrery",
                allow_loopback_http=True,
            ))
            self.server.measurement = MeasurementService(self.server.store, authority="pod", pod_client=pod_client)
            self.server.measurement.max_db_bytes = cloud.MAX_DATABASE_BYTES

            bootstrap = json.loads(self.request("GET", "/api/bootstrap")[2])
            zip_bytes = _sample_gsc_zip("callfinix.com")
            import_payload = json.dumps({
                "kind": "gsc",
                "filename": "export.zip",
                "domain": "callfinix.com",
                "property": "https://callfinix.com/",
                "data": base64.b64encode(zip_bytes).decode("ascii"),
            }).encode("utf-8")
            base_headers = {
                "X-CSRF-Token": bootstrap["csrf_token"],
                "Content-Type": "application/json",
                "Origin": PUBLIC_ORIGIN,
            }
            # Untrusted caller attempting to spoof X-Orrery-Measurement-Phase without cloud token MUST get 403
            st_spoof, _, _ = self.request(
                "POST", "/api/measurement/import", import_payload,
                {**base_headers, "X-Orrery-Measurement-Phase": "stage"},
            )
            self.assertEqual(st_spoof, 403)
            # Unphased direct POST /api/measurement/import under pod authority MUST fail closed with 403!
            st_unphased, _, _ = self.request("POST", "/api/measurement/import", import_payload, base_headers)
            self.assertEqual(st_unphased, 403)
            # Semicolon route alias (/api/measurement/import;bypass) MUST NOT reach import handler (urlsplit -> 404)!
            st_alias, _, _ = self.request("POST", "/api/measurement/import;bypass", import_payload, base_headers)
            self.assertEqual(st_alias, 404)
            self.assertEqual(len(pod_state.observations), 0)

            # Integrated cross-layer check: real JS OrreryController -> live CloudflareHTTPServer -> live HTTP pod
            # with forced R2 write failure on BOTH canonical /api/measurement/import AND semicolon alias /api/measurement/import;bypass
            import os
            import subprocess
            node_script = """
import http from 'node:http';
import { webcrypto } from 'node:crypto';
import { OrreryController } from './cloudflare/controller.mjs';

const port = Number(process.env.TEST_BACKEND_PORT);
const token = process.env.TEST_CLOUD_TOKEN;
const origin = process.env.TEST_PUBLIC_ORIGIN;
const csrf = process.env.TEST_CSRF_TOKEN;
const payload = process.env.TEST_IMPORT_PAYLOAD;

class TestFixedLengthStream {
  constructor(length) {
    let received = 0;
    const stream = new TransformStream({
      transform(chunk, controller) { received += chunk.byteLength; controller.enqueue(chunk); },
      flush() { if (received !== length) throw new Error(`Length mismatch: ${received} != ${length}`); },
    });
    this.readable = stream.readable;
    this.writable = stream.writable;
  }
}

let publishPhaseCalls = 0;
function tcpFetch(input, init) {
  return new Promise(async (resolve, reject) => {
    try {
      const reqObj = input instanceof Request ? input : new Request(input, init);
      const u = new URL(reqObj.url);
      const headers = {};
      for (const [k, v] of reqObj.headers.entries()) headers[k] = v;
      if (!headers['host']) headers['host'] = `container:${port}`;
      if (headers['x-orrery-measurement-phase'] === 'publish') publishPhaseCalls++;
      const bodyBuf = reqObj.body ? Buffer.from(await reqObj.arrayBuffer()) : null;
      const req = http.request({
        hostname: '127.0.0.1',
        port,
        path: `${u.pathname}${u.search}`,
        method: reqObj.method,
        headers,
      }, (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => {
          const respHeaders = new Headers();
          for (const [k, v] of Object.entries(res.headers)) {
            if (Array.isArray(v)) v.forEach((item) => respHeaders.append(k, item));
            else if (v !== undefined) respHeaders.set(k, String(v));
          }
          resolve(new Response(Buffer.concat(chunks), { status: res.statusCode || 500, headers: respHeaders }));
        });
      });
      req.on('error', reject);
      if (bodyBuf) req.write(bodyBuf);
      req.end();
    } catch (err) { reject(err); }
  });
}

let r2PutCalls = 0;
let r2PutBytes = 0;
const diagnostics = [];
const values = new Map();
const ctx = {
  storage: {
    get: async (k) => values.get(k),
    put: async (k, v) => { values.set(k, v); },
    delete: async (k) => values.delete(k),
    setAlarm: async () => {},
    deleteAlarm: async () => {},
  },
  container: {
    running: true,
    start() {},
    setInactivityTimeout: async () => {},
    destroy: async () => {},
    getTcpPort: () => ({ fetch: tcpFetch }),
  },
};
const env = {
  PUBLIC_ORIGIN: origin,
  ORRERY_CLOUD_TOKEN: token,
  STATE_REQUIRED: 'false',
  ORRERY_MEASUREMENT_AUTHORITY: 'pod',
  ORRERY_STATE: {
    get: async () => null,
    put: async (_key, body) => {
      r2PutCalls++;
      const buf = await new Response(body).arrayBuffer();
      r2PutBytes += buf.byteLength;
      throw new Error('Simulated R2 outage');
    },
  },
};
const controller = new OrreryController(ctx, env, {
  authorize: async () => null,
  cryptoImpl: webcrypto,
  FixedLengthStreamImpl: TestFixedLengthStream,
  now: () => Date.now(),
  sleep: async () => {},
  report: (d) => { diagnostics.push(d); },
});
const headers = {
  'Content-Type': 'application/json',
  'X-CSRF-Token': csrf,
  'Origin': origin,
};
const r1 = await controller.fetch(new Request(`${origin}/api/measurement/import`, { method: 'POST', headers, body: payload }));
const r2 = await controller.fetch(new Request(`${origin}/api/measurement/import;bypass`, { method: 'POST', headers, body: payload }));
console.log(JSON.stringify({
  canonical: r1.status,
  alias: r2.status,
  r2_put_calls: r2PutCalls,
  r2_put_bytes: r2PutBytes,
  publish_phase_calls: publishPhaseCalls,
  diagnostics,
}));
"""
            proc = subprocess.run(
                ["node", "--input-type=module", "-e", node_script],
                cwd=str(Path(__file__).resolve().parent.parent),
                env={
                    **os.environ,
                    "TEST_BACKEND_PORT": str(self.server.server_port),
                    "TEST_CLOUD_TOKEN": TEST_TOKEN,
                    "TEST_PUBLIC_ORIGIN": PUBLIC_ORIGIN,
                    "TEST_CSRF_TOKEN": bootstrap["csrf_token"],
                    "TEST_IMPORT_PAYLOAD": import_payload.decode("utf-8"),
                },
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            )
            integrated = json.loads(proc.stdout.strip())
            self.assertEqual(integrated["canonical"], 503)
            self.assertEqual(integrated["alias"], 404)
            self.assertEqual(integrated["r2_put_calls"], 1)
            self.assertGreater(integrated["r2_put_bytes"], 0)
            self.assertEqual(integrated["publish_phase_calls"], 0)
            self.assertTrue(all(d.get("error_name") != "TypeError" for d in integrated["diagnostics"]))
            self.assertEqual(len(pod_state.observations), 0)

            # Phase 1: Stage bytes into SQLite without publishing to pod
            st_stage, _, stage_raw = self.request(
                "POST", "/api/measurement/import", import_payload,
                {**base_headers, "X-Orrery-Measurement-Phase": "stage"},
                internal=True,
            )
            self.assertEqual(st_stage, 200)
            stage_body = json.loads(stage_raw)
            self.assertTrue(stage_body["staged"])
            self.assertEqual(len(pod_state.observations), 0)

            # Phase 2: Checkpoint SQLite before remote publish (bytes are now in the checkpoint!)
            st_ckpt, ckpt_headers, ckpt_bytes = self.request("GET", "/__cloud/checkpoint", internal=True)
            self.assertEqual(st_ckpt, 200)

            # Phase 3: Simulate ambiguous remote publish failure -> 503 with X-Orrery-State-Dirty: 1
            pod_state.raw_publish_body = b'{"inserted":0}'
            st_pub, pub_headers, _ = self.request(
                "POST", "/api/measurement/import", import_payload,
                {**base_headers, "X-Orrery-Measurement-Phase": "publish", "X-Orrery-Stage-Token": stage_body["stage_token"]},
                internal=True,
            )
            pod_state.raw_publish_body = None
            self.assertEqual(st_pub, 503)
            self.assertEqual(pub_headers.get("X-Orrery-State-Dirty"), "1")
            self.assertGreater(len(pod_state.observations), 0)

            # Simulate container loss & restore from the PRE-PUBLISH Phase-2 checkpoint:
            # raw evidence bytes MUST survive and be downloadable via read-repair!
            target = cloud.build_server(0, Path(self.tmp.name) / "restored-pod", cloud_token=TEST_TOKEN, public_origin=PUBLIC_ORIGIN)
            target_thread = threading.Thread(target=target.serve_forever, daemon=True)
            target_thread.start()
            try:
                st_res, _, _ = self.request(
                    "POST", "/__cloud/restore", ckpt_bytes,
                    {"X-Orrery-DB-SHA256": ckpt_headers["X-Orrery-DB-SHA256"]},
                    server=target, internal=True,
                )
                self.assertEqual(st_res, 200)
                target.measurement = MeasurementService(target.store, authority="pod", pod_client=pod_client)
                self.assertEqual(target.measurement.source(stage_body["digest"]), (zip_bytes, "zip"))
            finally:
                target.shutdown()
                target.server_close()
        finally:
            pod_server.shutdown()
            pod_server.server_close()


if __name__ == "__main__":
    unittest.main()
