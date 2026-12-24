# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for the Sample Collector (SE Tools) macOS app.  Build with desktop/build_mac.sh (run from anywhere).
import pathlib
import runpy
from PyInstaller.utils.hooks import collect_submodules, collect_data_files
from importlib.util import find_spec

DESKTOP_DIR = pathlib.Path(SPECPATH)
REPO_ROOT = DESKTOP_DIR.parent
APP_VERSION = runpy.run_path(str(DESKTOP_DIR / 'release_version.py'))['resolve_version']()

# Editable SDK installs use a meta-path finder that PyInstaller's static graph does
# not follow. Add the resolved source root explicitly so the SDK is actually frozen.
sdk_spec = find_spec('dsxa_sdk_py')
if sdk_spec is None or sdk_spec.origin is None:
    raise RuntimeError('Install the sibling dsxa_sdk_py project before building Sample Collector')
SDK_ROOT = pathlib.Path(sdk_spec.origin).resolve().parent.parent

a = Analysis(
    [str(REPO_ROOT / 'sample_collector_app' / '__main__.py')],
    pathex=[str(REPO_ROOT), str(SDK_ROOT)],
    datas=collect_data_files('sample_collector_app'),
    # uvicorn picks its loop/protocol implementations at runtime, which static analysis misses
    hiddenimports=collect_submodules('uvicorn') + ['sample_collector_app.desktop', 'dsxa_sdk_py', 'dsxa_sdk_py.client', 'dsxa_sdk_py.models', 'dsxa_sdk_py.exceptions'],
    excludes=['tkinter', 'matplotlib', 'IPython', 'pytest'],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Sample Collector',
    console=False,
    target_arch=None,  # native arch of the build interpreter; use 'universal2' only with all-universal wheels
)
coll = COLLECT(exe, a.binaries, a.datas, name='Sample Collector')

app = BUNDLE(
    coll,
    name='Sample Collector.app',
    icon=str(DESKTOP_DIR / 'icon' / 'Sample Collector.icns'),  # regenerate with desktop/icon/make_icons.sh
    bundle_identifier='com.deepinstinct.sample-collector',
    info_plist={
        'CFBundleDisplayName': 'Sample Collector',
        'CFBundleShortVersionString': APP_VERSION,
        'NSHighResolutionCapable': True,
    },
)
