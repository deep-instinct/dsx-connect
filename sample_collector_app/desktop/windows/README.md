# Windows MSI

The Windows build bundles Python and the webapp with PyInstaller, then WiX
4.0.6 packages the complete directory into an x64 MSI. Python is not needed
on users' computers. The native window uses Microsoft Edge WebView2 Runtime,
which must be installed on the target computer.

## Build

On Windows x64, install Python 3.13 and the .NET 8 SDK. Python 3.14 does
not work with the pinned dependencies. Python 3.13 can coexist with it:

```powershell
winget install --exact --id Python.Python.3.13
```

Reopen PowerShell, then run:

```powershell
./build_windows.ps1 -Version 0.8.20
```

The script selects Python 3.13 x64 explicitly (using `py -3.13` when
available). If an existing virtual environment uses an unsupported Python,
it preserves that environment under a timestamped name and creates a new one.

The script installs its tools into ./.venv-windows and build,
and outputs `dist/windows/SampleCollector-0.8.20-x64.msi`.

Alternatively run **Sample Collector Windows MSI** in GitHub Actions, provide
a three-part version, and download the MSI from the successful run's artifacts.
The workflow installs the MSI, launches the installed app, checks its local
HTTP page, and uninstalls it before uploading the artifact.

## Install and upgrade

Double-click the MSI (administrator privileges required). It installs under
Program Files, creates a Start Menu shortcut, and registers in Windows
Settings > Apps for uninstall. Silent installation:

```powershell
msiexec /i SampleCollector-0.8.20-x64.msi /qn /norestart
```

Increase the three-part version for each distributed release. The installer
replaces older versions and prevents downgrades. Close the app before upgrading.
Config, saved sets, browser storage and logs live under
`%LOCALAPPDATA%\Sample Collector` and survive upgrade/uninstall. These files are
created on first launch and are never included in the MSI.

The MSI and executable are unsigned. Organization-wide distribution should
sign both with your Windows code-signing certificate. The installer does not
download prerequisites: provision WebView2 Runtime separately if needed.

This build must run on Windows; the macOS PyInstaller build remains
`bash build_mac.sh`.
