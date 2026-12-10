"""Offline startup check for frozen builds, without opening a GUI or using personal settings."""
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
import urllib.request


def run():
    import uvicorn
    from dsxa_sdk_py import AsyncDSXAClient

    with tempfile.TemporaryDirectory(prefix='sample-collector-smoke-') as directory:
        old_cwd = Path.cwd()
        old_config = os.environ.get('SE_TOOLS_CONFIG')
        try:
            os.chdir(directory)
            config = Path(__file__).with_name('se_tools_config.default.json')
            os.environ['SE_TOOLS_CONFIG'] = str(config)
            Path('database').mkdir()
            from sample_collector_app.webapps.se_tools_app import app
            from sample_collector_app.webapps.dsxa_scan import make_dsxa_client
            from sample_collector_app.models.config import ConfigDPAScanWorker
            import asyncio
            async def check_sdk():
                async with make_dsxa_client(ConfigDPAScanWorker(scan_binary_url='https://scanner.invalid')) as client:
                    assert isinstance(client, AsyncDSXAClient)
            asyncio.run(check_sdk())  # instantiate and close only; never contact a scanner

            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                listener.bind(('127.0.0.1', 0))
                port = listener.getsockname()[1]
                server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_config=None))
                thread = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
                thread.start()
                try:
                    deadline = time.monotonic() + 30
                    while not server.started:
                        if not thread.is_alive() or time.monotonic() >= deadline:
                            raise RuntimeError('Frozen API failed to start')
                        time.sleep(.05)
                    base = f'http://127.0.0.1:{port}'
                    with urllib.request.urlopen(base + '/', timeout=5) as response:
                        assert '<title>Sample Collector</title>' in response.read().decode()
                    with urllib.request.urlopen(base + '/static/js/hash_import.mjs', timeout=5) as response:
                        assert 'extractSha256' in response.read().decode()
                    with urllib.request.urlopen(base + '/openapi.json', timeout=5) as response:
                        schema = json.load(response)
                        assert '/samples/hashes' in schema['paths'] and '/results/scan' in schema['paths']
                finally:
                    server.should_exit = True
                    thread.join(timeout=10)
        finally:
            os.chdir(old_cwd)
            if old_config is None:
                os.environ.pop('SE_TOOLS_CONFIG', None)
            else:
                os.environ['SE_TOOLS_CONFIG'] = old_config
