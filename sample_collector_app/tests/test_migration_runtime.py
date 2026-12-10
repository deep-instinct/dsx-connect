"""Exercise the relocated app with fake network responses and temporary files."""
import asyncio
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from dsxa_sdk_py import AsyncDSXAClient

from sample_collector_app.desktop import DEFAULT_CONFIG
from sample_collector_app.models.config import ConfigDPAScanWorker
from sample_collector_app.models.file_info import FileInfoModel
from sample_collector_app.webapps.dsxa_scan import make_dsxa_client, _scan_one
from sample_collector_app.webapps.local_samples import import_files, copy_local
from sample_collector_app.webapps.sample_sets import SampleModel, SampleSetModel
from sample_collector_app.webapps.se_tools_app import app


class MigrationRuntimeTests(unittest.TestCase):
    def test_sdk_performs_upload_and_maps_verdict(self):
        async def run():
            calls = []
            def handler(request):
                calls.append(request)
                return httpx.Response(200, json={
                    'scan_guid': 'test-guid', 'verdict': 'Malicious',
                    'verdict_details': {'event_description': 'Detected', 'threat_type': 'RANSOMWARE'},
                    'file_info': {'file_type': 'PeFileType', 'file_size_in_bytes': 4},
                    'scan_duration_in_microseconds': 1200,
                })
            config = ConfigDPAScanWorker(scan_binary_url='https://scanner.invalid/scan/binary/v2',
                                         scan_auth_token='test-only', protected_entity=7)
            async with make_dsxa_client(config) as client:
                self.assertIsInstance(client, AsyncDSXAClient)
                await client._client.aclose()
                client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
                result = await _scan_one(client, 'a' * 64, b'test')
            self.assertEqual(len(calls), 1)
            self.assertEqual(str(calls[0].url), 'https://scanner.invalid/scan/binary/v2')
            self.assertEqual(calls[0].content, b'test')
            self.assertEqual(calls[0].headers['AUTH_TOKEN'], 'test-only')
            self.assertEqual(calls[0].headers['protected_entity'], '7')
            self.assertEqual(result['category'], 'malicious')
            self.assertEqual(result['threat_type'], 'RANSOMWARE')
        asyncio.run(run())
        self.assertNotIn('dpa_client.dpa_client', sys.modules)

    def test_local_catalog_and_verdict_named_copy_preserve_original(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = root / 'invoice.exe'
            original.write_bytes(b'local-test-sample')
            async def collect():
                return [item async for item in import_files([original])]
            messages = asyncio.run(collect())
            row = next(item['row'] for item in messages if item['type'] == 'file')
            self.assertEqual(row['sha256_hash'], hashlib.sha256(original.read_bytes()).hexdigest())
            sample = SampleModel(**row)
            sample.dpa_verdict = 'Malicious'
            copied = copy_local([sample], root / 'output', '{file_name}_{file_ext}_{dsxa_verdict}')
            self.assertEqual(len(copied), 1)
            self.assertEqual((root / 'output' / 'invoice_exe_mal').read_bytes(), original.read_bytes())
            self.assertTrue(original.exists())
            saved = SampleSetModel(name='test', samples=[sample])
            self.assertEqual(SampleSetModel.model_validate_json(saved.model_dump_json()).samples[0].local_path,
                             str(original.resolve()))

    def test_api_and_packaged_assets_start_from_unrelated_working_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            old = Path.cwd()
            try:
                os.chdir(directory)
                Path('database').mkdir()
                with patch.dict(os.environ, {'SE_TOOLS_CONFIG': str(DEFAULT_CONFIG)}):
                    with TestClient(app) as client:
                        html = client.get('/')
                        self.assertEqual(html.status_code, 200)
                        self.assertIn('Sample sources', html.text)
                        self.assertEqual(client.get('/static/js/hash_import.mjs').status_code, 200)
                        self.assertEqual(client.get('/file_types').status_code, 200)
                        self.assertIn('/samples/hashes', client.get('/openapi.json').json()['paths'])
            finally:
                # Windows cannot remove a directory while it is the process cwd.
                os.chdir(old)

    def test_installer_harvests_nested_runtime_files(self):
        path = Path(__file__).parents[1] / 'desktop' / 'windows' / 'make_installer.py'
        spec = importlib.util.spec_from_file_location('collector_installer', path)
        installer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(installer)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = root / 'payload'
            (payload / '_internal').mkdir(parents=True)
            (payload / 'Sample Collector.exe').write_bytes(b'exe')
            (payload / '_internal' / 'runtime.dll').write_bytes(b'dll')
            output = root / 'installer.wxs'
            installer.generate(payload, output, '0.8.20', root / 'icon.ico')
            import xml.etree.ElementTree as ET
            tree = ET.parse(output)
            ns = {'w': installer.NS}
            self.assertEqual(len(tree.findall('.//w:File', ns)), 2)
            self.assertEqual(len(tree.findall('.//w:Shortcut', ns)), 1)


if __name__ == '__main__':
    unittest.main()
