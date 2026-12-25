#!/usr/bin/env python3
"""Deploy the authenticated interface through existing R2/Worker resources.

The existing container application, image, namespace and database are retained.
Credentials are supplied by the operator's Cloudflare wrapper environment.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cf-cli', required=True, help='Canonical operator bin/cf path')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    config = json.loads((root / 'cloudflare/wrangler.jsonc').read_text())
    original_containers = config.pop('containers')
    assert original_containers and all(item['class_name'] == 'OrreryContainer' for item in original_containers)
    public_files = [
        'index.html', 'app.js', 'style.css', 'growth.js',
        'opportunities.html', 'opportunities.css', 'opportunities.js', 'opportunities-demo.js',
        'assortment.js', 'journey.js', 'review.js', 'explorer.js',
        'search-opportunities.js',
    ]
    bodies = {name: (root / 'public' / name).read_bytes() for name in public_files}
    assert all(0 < len(body) <= 2 * 1024 * 1024 for body in bodies.values())
    digest = hashlib.sha256()
    for body in bodies.values(): digest.update(body)
    version = digest.hexdigest()[:16]
    assert config['vars']['UI_VERSION'] == version, 'Pin the current public UI_VERSION before deploying'
    prefix = f'ui/{version}'
    config['vars']['UI_ASSETS_PREFIX'] = prefix
    config['main'] = str(root / 'cloudflare/worker.mjs')
    # Preserve the normal Worker upload's container-class marker while omitting
    # container provisioning/build configuration. No Cloudchamber call is made.
    metadata = config.setdefault('unsafe', {}).setdefault('metadata', {})
    metadata['containers'] = [{'class_name': item['class_name']} for item in original_containers]
    bucket = next(item['bucket_name'] for item in config['r2_buckets'] if item['binding'] == 'ORRERY_STATE')
    cf = str(Path(args.cf_cli).resolve(strict=True))

    def api(method, path, body=None):
        command = [cf, 'api', method, path, '--json']
        if body is not None:
            request = staging / 'request.json'; request.write_text(json.dumps(body))
            command += ['--data-file', str(request)]
        result = subprocess.run(command, check=True, capture_output=True, text=True)
        data = json.loads(result.stdout)
        assert data.get('success'), 'Cloudflare deployment API refused the operation'
        return data['result']

    with tempfile.TemporaryDirectory(prefix='orrery-ui-deploy-') as directory:
        staging = Path(directory)
        config_file = staging / 'wrangler.json'; config_file.write_text(json.dumps(config, indent=2))
        if not args.dry_run:
            # This mode may update only an already provisioned Orrery runtime.
            api('GET', f"/accounts/{config['account_id']}/workers/scripts/{config['name']}/deployments")
            for name, body in bodies.items():
                file = staging / name; file.write_bytes(body)
                subprocess.run([cf, 'wrangler', 'r2', 'object', 'put', f'{bucket}/{prefix}/{name}', '--file', str(file), '--remote'], check=True)
        command = [cf, 'wrangler', 'deploy', '--config', str(config_file)]
        if args.dry_run: command += ['--dry-run']
        result = subprocess.run(command, capture_output=True, text=True)
        print(result.stdout, end=''); print(result.stderr, end='')
        if result.returncode: return result.returncode
        if not args.dry_run:
            match = re.search(r'Current Version ID: ([0-9a-f-]{36})', result.stdout)
            assert match, 'No uploaded Worker version was returned'
            api('POST', f"/accounts/{config['account_id']}/workers/scripts/{config['name']}/deployments", {
                'strategy': 'percentage', 'versions': [{'version_id': match[1], 'percentage': 100}],
                'code_update_strategy': {'mode': 'immediate'},
                'annotations': {'workers/message': 'Publish authenticated Orrery report interface; retain existing container image'},
            })
            print(json.dumps({'version': match[1], 'ui_version': version, 'ui_prefix': prefix, 'container_image_changed': False}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
