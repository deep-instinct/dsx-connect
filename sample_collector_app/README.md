# Sample Collector

Build a sample set from repository searches, pasted hashes, or local files; scan
it with DSX/A or DIANNA, filter the results, and download verdict-labeled copies.
The table stores metadata; local originals stay in place.

This folder is a standalone Python application in the dsx-connect monorepo.
Its repository clients, file-info models, downloads, hashing, filename formatting,
and local-file pipeline are private modules under `sample_collector_app/`.
The connector services do not depend on them. No SEScripts checkout is needed.

## Run locally

Use Python 3.13 (3.12 also works for the web backend; the Windows installer build
selects 3.13 x64 explicitly). From this directory:

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m sample_collector_app
```

On Windows, use `.venv\Scripts\python.exe` instead. `requirements.txt`
installs the SDK from `../dsxa_sdk_py` and this app in editable mode. The local
SDK is the only sibling project dependency. File download clients and DIANNA's
separate API client are included here.

For browser-only development, set `SE_TOOLS_CONFIG` to an absolute copy of
`sample_collector_app/se_tools_config.default.json`, then run:

```sh
.venv/bin/python -m uvicorn sample_collector_app.app:app --host 127.0.0.1 --port 8687
```

Enter your VT key, scanner URL/auth token and optional DIANNA settings in the UI.
Only blank default configuration is packaged. Local API configuration and sample
bytes are never part of a build.

## DSX/A SDK

All scanner uploads and the connection test use
`dsxa_sdk_py.AsyncDSXAClient.scan_binary`. The SDK owns HTTP/auth and parses
scanner responses. The app layers a bounded download/read pipeline on top of
it and streams verdicts to the UI. There is no legacy DPA client implementation
or hand-built DSX/A HTTP request in this app. Passive DPA-named compatibility
models remain for existing metadata/config formats.

## Build desktop apps

```sh
bash desktop/build_mac.sh
```

Outputs `dist/Sample Collector.app`. On Windows with Python 3.13 x64 and .NET 8:

```powershell
powershell -ExecutionPolicy Bypass -File .\desktop\build_windows.ps1 -Version 0.8.20
```

Outputs `dist/windows/SampleCollector-0.8.20-x64.msi`. Windows users need
WebView2 Runtime; they do not need Python. The **Build Sample Collector** GitHub Actions
workflow builds Windows x64,
macOS Intel, and macOS Apple Silicon artifacts. It runs on pushes and pull
requests that change this app or `dsxa_sdk_py`, and can be started manually
from Actions > Build Sample Collector > Run workflow.

Each successful run has three artifact downloads: the Windows MSI and one
app ZIP per Mac architecture, each with a SHA256 checksum (retained 30 days).
Mac ZIPs preserve bundle symlinks and executable permissions. Builds are unsigned
and not notarized; no signing secrets are required.

CI runs the app tests, checks that the frozen archive contains the SDK, and
starts each frozen app's backend against temporary blank settings to verify
its local API and packaged assets. The Windows job also installs and uninstalls
the MSI. These checks do not require a live scanner, API keys, or a GUI session.

Version numbers come from `pyproject.toml` and must agree with
`sample_collector_app/__init__.py` and `sample_collector_app/webapps/version.py`.
Increase all three when distributing an upgrade; Windows rejects downgrades.

## Data compatibility

The macOS launcher retains `~/Library/Application Support/SE Tools` and
`~/Library/Logs/SE Tools` so existing settings, working sets and saved sets
are still found. Windows retains `%LOCALAPPDATA%/Sample Collector`.
Config keys and API paths retain their existing names.

## Tests

```sh
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m pytest
node --test tests/test_hash_import.mjs
```

Tests use fake network transports and temporary sample files; no live scanner
or VirusTotal key is needed.
