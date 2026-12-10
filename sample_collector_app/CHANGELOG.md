# Changelog

## 0.8.20 — monorepo migration

- Migrate the complete Sample Collector runtime and UI from SEScripts into an
  independently packaged app, preserving download/file-info/naming utilities.
- Namespace all Python runtime modules to avoid collisions with other apps.
- Use the sibling DSXA Python SDK for scanner calls and connection tests.
- Carry forward Mac PyInstaller and Windows MSI packaging, hashes/VT lookup,
  local sample cataloging, sample-set persistence, DSX/A and DIANNA workflows.
