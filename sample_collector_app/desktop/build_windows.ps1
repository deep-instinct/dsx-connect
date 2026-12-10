# Run on Windows x64 with Python 3.13 and .NET SDK 8 installed.
param([string]$Version = '')
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ($env:OS -ne 'Windows_NT') { throw 'This build must run on Windows.' }
$Desktop = $PSScriptRoot
$AppRoot = Split-Path $Desktop -Parent
Set-Location $AppRoot
$Venv = Join-Path $AppRoot '.venv-windows'
$Build = Join-Path $AppRoot 'build/windows'
$Dist = Join-Path $AppRoot 'dist/windows'
$Python = Join-Path $Venv 'Scripts/python.exe'
function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe failed with exit code $LASTEXITCODE" }
}
# Resolve a supported interpreter explicitly, even if "python" on PATH is 3.14+.
$Probe = 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 13) and sys.maxsize > 2**32 else 1)'
$BasePython = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    $Candidate = & py -3.13 -c 'import sys; print(sys.executable)' 2>$null
    if ($LASTEXITCODE -eq 0 -and $Candidate) {
        & $Candidate -c $Probe
        if ($LASTEXITCODE -eq 0) { $BasePython = $Candidate }
    }
}
if (-not $BasePython -and (Get-Command python -ErrorAction SilentlyContinue)) {
    $Candidate = & python -c 'import sys; print(sys.executable)' 2>$null
    if ($LASTEXITCODE -eq 0 -and $Candidate) {
        & $Candidate -c $Probe
        if ($LASTEXITCODE -eq 0) { $BasePython = $Candidate }
    }
}
if (-not $BasePython) {
    throw 'Python 3.13 x64 is required. Install it with: winget install --exact --id Python.Python.3.13 ; then reopen PowerShell and rerun this script.'
}
$PackageVersion = & $BasePython "$Desktop/release_version.py"
if ($LASTEXITCODE -ne 0) { throw 'App version validation failed' }
if (-not $Version) { $Version = $PackageVersion }
if ($Version -ne $PackageVersion) { throw "Installer version $Version must match the package version $PackageVersion" }
if (Test-Path $Python) {
    & $Python -c $Probe
    if ($LASTEXITCODE -ne 0) {
        $Backup = "$Venv.unsupported-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
        Move-Item -LiteralPath $Venv -Destination $Backup
        Write-Host "Preserved incompatible virtual environment at $Backup"
    }
}
if (-not (Test-Path $Python)) { Invoke-Checked $BasePython @('-m', 'venv', $Venv) }
Invoke-Checked $Python @('-c', $Probe)
Invoke-Checked $Python @('--version')
Invoke-Checked $Python @('-m', 'pip', 'install', '-r', "$AppRoot/requirements.txt", 'Pillow==11.3.0')
New-Item -ItemType Directory -Force $Build, $Dist | Out-Null
# Make an ICO from the existing app artwork; no SVG renderer needed on Windows.
$Icon = Join-Path $Build 'SampleCollector.ico'
Invoke-Checked $Python @("$Desktop/windows/make_icon.py", "$AppRoot/sample_collector_app/webapps/static/images/se_tools_icon_180.png", $Icon)
Invoke-Checked $Python @('-m', 'PyInstaller', '--noconfirm', '--clean', '--workpath', $Build, '--distpath', $Dist, "$Desktop/windows/sample_collector.spec")
$WixDir = Join-Path $Build 'tools'
$Wix = Join-Path $WixDir 'wix.exe'
if (-not (Test-Path $Wix)) {
    Invoke-Checked 'dotnet' @('tool', 'install', 'wix', '--version', '4.0.6', '--tool-path', $WixDir)
}
$Source = Join-Path $Build 'SampleCollector.wxs'
$Msi = Join-Path $Dist "SampleCollector-$Version-x64.msi"
Invoke-Checked $Python @("$Desktop/windows/make_installer.py", '--payload', "$Dist/Sample Collector", '--output', $Source, '--version', $Version, '--icon', $Icon)
Invoke-Checked $Wix @('build', '-arch', 'x64', $Source, '-o', $Msi)
Write-Host "Built: $Msi"
