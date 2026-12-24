"""Check the frozen SDK archive and run a bounded offline executable startup check."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile


def verify_archive(path):
    from PyInstaller.archive.readers import ZlibArchiveReader
    modules = ZlibArchiveReader(str(path)).toc
    required = {'dsxa_sdk_py', 'dsxa_sdk_py.client', 'dsxa_sdk_py.models', 'dsxa_sdk_py.exceptions',
                'sample_collector_app.desktop', 'sample_collector_app.webapps.se_tools_app'}
    missing = required - modules.keys()
    if missing:
        raise RuntimeError(f'Missing frozen runtime modules: {sorted(missing)}')
    print('Frozen SDK and app modules verified')


def verify_executable(path):
    with tempfile.TemporaryDirectory(prefix='collector-build-check-') as directory:
        report = Path(directory) / 'report.json'
        env = {**os.environ, 'SAMPLE_COLLECTOR_SMOKE_REPORT': str(report)}
        result = subprocess.run([str(path.resolve()), '--smoke-test'], env=env, timeout=60,
                                capture_output=True, text=True)
        data = json.loads(report.read_text()) if report.exists() else {}
        if result.returncode != 0 or data.get('status') != 'ok':
            raise RuntimeError(f'Frozen startup failed (exit {result.returncode}): {data or result.stderr}')
        print('Installed/frozen app startup, local API, frontend assets, and SDK verified')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--executable', type=Path)
    args = parser.parse_args()
    if not (args.archive or args.executable):
        parser.error('Provide --archive and/or --executable')
    if args.archive:
        verify_archive(args.archive)
    if args.executable:
        verify_executable(args.executable)
