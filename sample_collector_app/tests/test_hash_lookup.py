"""Offline regression checks: no requests are sent to VirusTotal."""
import asyncio
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from sample_collector_app.webapps.hash_lookup import lookup_hashes
from sample_collector_app.webapps.se_tools_app import app

HASHES = [f'{n:064x}' for n in range(1, 7)]


def found_payload():
    return {'data': {'attributes': {
        'meaningful_name': r'C:\samples\invoice.exe', 'type_tag': 'peexe',
        'type_extension': 'exe', 'size': 184320, 'first_submission_date': 1700000000,
        'last_analysis_stats': {'malicious': 45, 'undetected': 25},
    }}}


class HashLookupTests(unittest.TestCase):
    def run_lookup(self, handler, hashes=HASHES, concurrency=2):
        async def collect():
            return [row async for row in lookup_hashes(hashes, 'test-key', concurrency=concurrency,
                                                       transport=httpx.MockTransport(handler))]
        return asyncio.run(collect())

    def test_mixed_outcomes_and_metadata(self):
        def handler(req):
            self.assertEqual(req.headers['x-apikey'], 'test-key')
            index = HASHES.index(req.url.path.rsplit('/', 1)[-1])
            if index == 0:
                return httpx.Response(200, json=found_payload())
            if index == 1:
                return httpx.Response(404)
            if index == 2:
                return httpx.Response(503)
            if index == 3:
                raise httpx.ConnectError('offline')
            return httpx.Response(200, json={'data': {}})
        results = self.run_lookup(handler)
        by_hash = {r['sha256_hash']: r for r in results}
        self.assertEqual(len(results), len(HASHES))
        self.assertEqual(by_hash[HASHES[0]]['status'], 'found')
        row = by_hash[HASHES[0]]['row']
        self.assertEqual(row['file_name'], 'invoice')
        self.assertEqual(row['file_ext'], 'exe')
        self.assertEqual(row['last_analysis_stats'], '45 of 70')
        self.assertTrue(row['first_seen'])
        self.assertEqual(by_hash[HASHES[1]]['status'], 'not_found')
        self.assertTrue(all(by_hash[h]['status'] == 'error' for h in HASHES[2:]))

    def test_auth_and_quota_stop_remaining_requests(self):
        for status in (401, 403, 429):
            with self.subTest(status=status):
                calls = []
                def handler(req):
                    calls.append(req.url)
                    return httpx.Response(status)
                results = self.run_lookup(handler, concurrency=1)
                self.assertEqual(len(calls), 1)
                self.assertEqual(results[0]['status'], 'error')
                self.assertTrue(all(row['status'] == 'not_checked' for row in results[1:]))

    def test_endpoint_validation_config_and_stream(self):
        with patch.object(app, 'config_worker', SimpleNamespace(config=SimpleNamespace(
                repositories=SimpleNamespace(virustotal=SimpleNamespace(api_key='')))), create=True):
            client = TestClient(app)
            self.assertEqual(client.post('/samples/hashes', json={'hashes': [HASHES[0]]}).status_code, 400)
            self.assertEqual(client.post('/samples/hashes', json={'hashes': ['bad']}).status_code, 422)
            self.assertEqual(client.post('/samples/hashes', json={'hashes': []}).status_code, 422)
            app.config_worker.config.repositories.virustotal.api_key = 'test-key'
            transport = httpx.MockTransport(lambda req: httpx.Response(200, json=found_payload()))
            with patch('sample_collector_app.webapps.se_tools_app.lookup_hashes',
                       side_effect=lambda hashes, key: lookup_hashes(hashes, key, transport=transport)):
                response = client.post('/samples/hashes', json={'hashes': [HASHES[0], HASHES[0].upper()]})
            self.assertEqual(response.status_code, 200)
            import json
            lines = [json.loads(line) for line in response.text.splitlines()]
            self.assertEqual(len(lines), 2)
            self.assertEqual(lines[0]['status'], 'found')
            self.assertEqual(lines[1]['counts'], {'found': 1})


if __name__ == '__main__':
    unittest.main()
