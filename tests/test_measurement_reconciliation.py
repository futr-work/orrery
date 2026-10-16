import json
import unittest
import threading
from contextlib import closing
from unittest.mock import patch

from tests import test_worker_api as worker_api
from tests.test_growth_api import HOME_INSURANCE_URL


class MeasurementReconciliationTests(unittest.TestCase):
    setUp = worker_api.WorkerApiTests.setUp
    tearDown = worker_api.WorkerApiTests.tearDown
    request = worker_api.WorkerApiTests.request
    get = worker_api.WorkerApiTests.get
    post = worker_api.WorkerApiTests.post

    def prepared(self):
        worker_api.WorkerApiTests.create_fact(self)
        brief = worker_api.WorkerApiTests.create_brief(self)
        draft = worker_api.WorkerApiTests.submit_good_draft(self, brief)
        rendered = worker_api.WorkerApiTests.render_good_draft(self, brief, draft)
        self.assertEqual(rendered.json['render_checks'][-1]['status'], 'pass')
        self.published_text = draft['draft']['text'] + ' Direct answer Comparison table Proof block Buyer checklist Next step'
        expected = {'expected_hash': draft['draft']['hash'], 'expected_version': draft['draft']['version'], 'expected_source_hash': brief['source_hash']}
        path = f"/api/projects/{brief['project_id']}/workers/briefs/{brief['id']}"
        approve = {**expected, 'reviewer': 'api-test', 'adequacy_review': {'buyer_task_satisfied': True, 'evidence_matches_claims': True, 'cta_matches_goal': True}}
        return path, expected, approve

    def database_state(self):
        with closing(self.server.store._connect()) as conn:
            return {table: [tuple(row) for row in conn.execute(f'SELECT id,data_json FROM {table} ORDER BY id')] for table in ('growth_cycles', 'worker_briefs')}

    def test_approval_projection_failure_is_visible_and_reconciles_without_new_revision(self):
        path, expected, approve = self.prepared()
        with patch.object(self.server.growth, 'approve', side_effect=RuntimeError('PRIVATE_TRANSPORT_DETAIL')):
            response = self.post(path + '/approve', approve)
        self.assertEqual(response.status, 200, response.json)
        self.assertTrue(response.json['approval'])
        self.assertEqual(response.json['measurement']['sync_status'], 'pending')
        self.assertNotIn('PRIVATE_TRANSPORT_DETAIL', json.dumps(response.json))
        before = self.database_state()
        read = self.get(path)
        self.assertEqual(read.json['measurement']['sync_status'], 'pending')
        self.assertEqual(before, self.database_state(), 'GET must not repair or rewrite records')
        repaired = self.post(path + '/reconcile', expected)
        self.assertEqual(repaired.status, 200, repaired.json)
        self.assertEqual(repaired.json['measurement']['sync_status'], 'synced')
        self.assertEqual(repaired.json['measurement']['status'], 'approved')
        self.assertEqual(repaired.json['draft']['version'], response.json['draft']['version'])
        self.assertEqual(repaired.json['approval'], response.json['approval'])
        after = self.database_state()
        repeated = self.post(path + '/reconcile', expected)
        self.assertEqual(repeated.json['measurement']['cycle_id'], repaired.json['measurement']['cycle_id'])
        self.assertEqual(after, self.database_state())

    def test_publication_projection_reconciles_using_durable_reported_date(self):
        path, expected, approve = self.prepared()
        self.assertEqual(self.post(path + '/approve', approve).status, 200)
        with patch.object(self.server.growth, 'record_publication', side_effect=RuntimeError('interrupted')):
            response = self.post(path + '/verify-publication', {**expected, 'url': HOME_INSURANCE_URL, 'published_date': '2026-09-21'})
        self.assertEqual(response.status, 200, response.json)
        self.assertEqual(response.json['publication']['status'], 'verified')
        self.assertEqual(response.json['publication']['reported_published_date'], '2026-09-21')
        self.assertEqual(response.json['measurement']['sync_status'], 'pending')
        repaired = self.post(path + '/reconcile', expected)
        self.assertEqual(repaired.json['measurement']['sync_status'], 'synced')
        cycle = self.server.growth.get_cycle(self.project['id'], repaired.json['measurement']['cycle_id'])
        self.assertEqual(cycle['publication']['published_date'], '2026-09-21')
        self.assertEqual(cycle['budget']['actual_calls'], 0)
        before = self.database_state()
        self.assertEqual(self.post(path + '/reconcile', expected).status, 200)
        self.assertEqual(before, self.database_state())

    def test_interrupted_placeholder_recovers_same_frozen_cycle_on_explicit_write(self):
        worker_api.WorkerApiTests.create_fact(self)
        with patch.object(self.server.growth, '_save_cycle', side_effect=RuntimeError('interrupted')):
            brief = worker_api.WorkerApiTests.create_brief(self)
        path = f"/api/projects/{brief['project_id']}/workers/briefs/{brief['id']}"
        before = self.database_state()
        read = self.get(path).json
        self.assertEqual(read['measurement']['sync_status'], 'pending')
        self.assertEqual(before, self.database_state())
        cycle_id = read['measurement']['cycle_id']
        cycle = self.server.growth.get_cycle(self.project['id'], cycle_id)
        self.assertEqual(cycle['versions'], [])
        recovered = worker_api.WorkerApiTests.submit_good_draft(self, brief)
        self.assertEqual(recovered['measurement']['cycle_id'], cycle_id)
        self.assertEqual(recovered['measurement']['sync_status'], 'synced')
        self.assertEqual(self.server.growth.get_cycle(self.project['id'], cycle_id)['source_import_ids'], cycle['source_import_ids'])

    def test_divergent_approved_journal_cannot_inherit_worker_publication(self):
        path, expected, approve = self.prepared()
        brief = self.get(path).json
        cycle_id = brief['measurement']['cycle_id']
        cycle = self.server.growth.get_cycle(self.project['id'], cycle_id)
        current = cycle['versions'][-1]
        journal_payload = {'expected_hash': current['hash'], 'expected_version': current['version'], 'revised_text': 'A different journal revision.', 'reviewer': 'legacy-editor'}
        external = self.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/approve", journal_payload)
        self.assertEqual(external.status, 400)
        self.server.growth.approve(self.project['id'], cycle_id, journal_payload, worker_reconciliation=True)
        approved = self.post(path + '/approve', approve)
        self.assertEqual(approved.json['measurement']['sync_status'], 'conflict')
        published = self.post(path + '/verify-publication', {**expected, 'url': HOME_INSURANCE_URL, 'published_date': '2026-09-21'})
        self.assertEqual(published.status, 200, published.json)
        self.assertEqual(published.json['publication']['status'], 'verified')
        self.assertEqual(published.json['measurement']['sync_status'], 'conflict')
        self.assertFalse(self.server.growth.get_cycle(self.project['id'], cycle_id).get('publication'))
        retried = self.post(path + '/reconcile', expected)
        self.assertEqual(retried.json['measurement']['sync_status'], 'conflict')

    def test_expected_deployment_scan_keeps_original_measurement_cycle(self):
        path, expected, approve = self.prepared()
        approved = self.post(path + '/approve', approve).json
        cycle_id = approved['measurement']['cycle_id']
        original = self.server.growth.get_cycle(self.project['id'], cycle_id)
        scan, _ = self.server.store.create_site_scan({'url': 'https://quoteotter.example/read/', 'client_request_id': 'deployed', 'crawl_mode': 'full'})
        captured = worker_api.completed_scan(scan['url'])
        for page in captured['pages']:
            if page['url'] == HOME_INSURANCE_URL:
                page['content_hash'] = 'expected-deployment'
                page['title'] = 'Updated home insurance comparison'
        self.server.store.update_site_scan(scan['id'], captured)
        current = self.get(path).json
        self.assertTrue(current['applicability']['delivery_check_available'])
        self.assertEqual(self.post(path + '/verify-publication', {**expected, 'url': HOME_INSURANCE_URL}).status, 400)
        checked = self.post(path + '/verify-publication', {**expected, 'url': HOME_INSURANCE_URL, 'published_date': '2026-09-21', 'accept_deployment_change': True, 'reviewer': 'deploy-reviewer'})
        self.assertEqual(checked.status, 200, checked.json)
        self.assertTrue(checked.json['applicability']['delivery_verified'])
        self.assertEqual(checked.json['measurement']['cycle_id'], cycle_id)
        self.assertEqual(checked.json['measurement']['sync_status'], 'synced')
        self.assertEqual(self.post(path + '/reconcile', expected).status, 200)
        self.assertEqual(self.server.growth.get_cycle(self.project['id'], cycle_id)['source_import_ids'], original['source_import_ids'])

    def test_reconciliation_refuses_changed_binding(self):
        path, expected, approve = self.prepared()
        self.assertEqual(self.post(path + '/approve', approve).status, 200)
        self.assertEqual(self.post(path + '/reconcile', {**expected, 'expected_hash': 'stale'}).status, 400)

    def test_public_readback_does_not_block_or_verify_a_concurrent_new_revision(self):
        path, expected, approve = self.prepared()
        self.assertEqual(self.post(path + '/approve', approve).status, 200)
        entered, release = threading.Event(), threading.Event()
        original = self.server.workers.fetcher
        responses = []

        def delayed_fetch(url):
            entered.set()
            release.wait(3)
            return original(url)

        self.server.workers.fetcher = delayed_fetch
        request = threading.Thread(target=lambda: responses.append(self.post(path + '/verify-publication', {**expected, 'url': HOME_INSURANCE_URL})))
        request.start()
        try:
            self.assertTrue(entered.wait(2))
            brief = self.get(path).json
            ref = brief['evidence'][0]
            revised = self.post(path + '/draft', {'expected_source_hash': brief['source_hash'], 'text': brief['draft']['text'] + ' Compare policy exclusions before requesting a quote.', 'evidence_refs': [{'id': ref['id'], 'supporting_quote': ref['quote']}]})
            self.assertEqual(revised.status, 200, revised.json)
            self.assertEqual(revised.json['draft']['version'], expected['expected_version'] + 1)
        finally:
            release.set()
            request.join(5)
        self.assertFalse(request.is_alive())
        self.assertEqual(responses[0].status, 400, responses[0].json)
        self.assertIsNone(self.get(path).json['publication'])


if __name__ == '__main__':
    unittest.main()
