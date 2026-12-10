# Changelog

## 0.8.20 — desktop CI

- Restore the test working directory before temporary-directory cleanup on Windows.

- Build Windows x64 MSI and separate Intel/Apple Silicon Mac app ZIPs in one
  path-filtered/manual GitHub Actions workflow, with tests and SHA256 checksums.
- Verify bundled SDK modules and offline frozen-app startup in CI; test MSI
  install/uninstall and Mac ad-hoc code signatures.
- Validate app/API/package versions together before building artifacts.

## 0.8.20 — monorepo migration

- Migrate the complete Sample Collector runtime and UI from SEScripts into an
  independently packaged app, preserving download/file-info/naming utilities.
- Namespace all Python runtime modules to avoid collisions with other apps.
- Use the sibling DSXA Python SDK for scanner calls and connection tests.
- Carry forward Mac PyInstaller and Windows MSI packaging, hashes/VT lookup,
  local sample cataloging, sample-set persistence, DSX/A and DIANNA workflows.
