import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('deploy_ui', ROOT / 'scripts/deploy_cloudflare_ui.py')
deploy_ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy_ui)


class UIDeploymentTests(unittest.TestCase):
    def exercise(self, *, dry=False, exists=True):
        calls, configurations, uploads, activations = [], [], [], []
        version = '01234567-89ab-cdef-0123-456789abcdef'

        def run(command, **kwargs):
            calls.append(command)
            if command[1:3] == ['api', 'GET']:
                return subprocess.CompletedProcess(command, 0, json.dumps({'success': exists, 'result': {}}), '')
            if command[1:3] == ['api', 'POST']:
                activations.append(json.loads(Path(command[command.index('--data-file') + 1]).read_text()))
                return subprocess.CompletedProcess(command, 0, json.dumps({'success': True, 'result': {}}), '')
            if command[1:5] == ['wrangler', 'r2', 'object', 'put']:
                uploads.append((command[5], Path(command[command.index('--file') + 1]).read_bytes()))
                return subprocess.CompletedProcess(command, 0, '', '')
            self.assertEqual(command[1:3], ['wrangler', 'deploy'])
            configurations.append(json.loads(Path(command[command.index('--config') + 1]).read_text()))
            return subprocess.CompletedProcess(command, 0, f'Current Version ID: {version}\n', '')

        args = ['deploy-ui', '--cf-cli', '/usr/bin/true'] + (['--dry-run'] if dry else [])
        with patch.object(sys, 'argv', args), patch.object(deploy_ui.subprocess, 'run', side_effect=run), contextlib.redirect_stdout(io.StringIO()):
            if not exists:
                with self.assertRaisesRegex(AssertionError, 'refused'): deploy_ui.main()
            else:
                self.assertEqual(deploy_ui.main(), 0)
        return calls, configurations, uploads, activations

    def test_dry_run_does_not_upload_or_change_remote_state(self):
        calls, configs, uploads, activations = self.exercise(dry=True)
        self.assertEqual(len(calls), 1)
        self.assertIn('--dry-run', calls[0])
        self.assertEqual(uploads, []); self.assertEqual(activations, [])
        self.assertNotIn('containers', configs[0])
        self.assertEqual(configs[0]['unsafe']['metadata']['containers'], [{'class_name': 'OrreryContainer'}])

    def test_publish_uploads_only_staged_ui_files_and_preserves_existing_runtime_bindings(self):
        calls, configs, uploads, activations = self.exercise()
        original = json.loads((ROOT / 'cloudflare/wrangler.jsonc').read_text())
        config = configs[0]
        self.assertEqual(config['durable_objects'], original['durable_objects'])
        self.assertEqual(config['r2_buckets'], original['r2_buckets'])
        self.assertEqual(config['vars']['ACCESS_AUD'], original['vars']['ACCESS_AUD'])
        self.assertEqual(config['vars']['STATE_REQUIRED'], 'true')
        self.assertEqual({key.split("/")[-1] for key, _ in uploads}, {
            'index.html', 'app.js', 'style.css', 'growth.js',
            'opportunities.html', 'opportunities.css', 'opportunities.js', 'opportunities-demo.js',
            'assortment.js', 'journey.js', 'review.js', 'explorer.js',
            'search-opportunities.js',
        })
        for key, body in uploads:
            self.assertTrue(key.startswith('orrery-state/ui/' + original['vars']['UI_VERSION'] + '/'))
            self.assertEqual(body, (ROOT / 'public' / key.split('/')[-1]).read_bytes())
        self.assertFalse(any('state/orrery.sqlite3' in arg for command in calls for arg in command))
        self.assertEqual(activations[0]['code_update_strategy'], {'mode': 'immediate'})
        self.assertEqual(activations[0]['versions'][0]['percentage'], 100)

    def test_missing_existing_worker_stops_before_upload_or_provisioning(self):
        calls, configs, uploads, activations = self.exercise(exists=False)
        self.assertEqual(len(calls), 1)
        self.assertEqual((configs, uploads, activations), ([], [], []))
