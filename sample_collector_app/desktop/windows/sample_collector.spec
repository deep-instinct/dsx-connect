# Run on Windows via desktop/build_windows.ps1.
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules, collect_data_files
from importlib.util import find_spec

DESKTOP = Path(SPECPATH).parent
ROOT = DESKTOP.parent

# Editable SDK installs use a meta-path finder that PyInstaller's static graph does
# not follow. Add the resolved source root explicitly so the SDK is actually frozen.
sdk_spec = find_spec('dsxa_sdk_py')
if sdk_spec is None or sdk_spec.origin is None:
    raise RuntimeError('Install the sibling dsxa_sdk_py project before building Sample Collector')
SDK_ROOT = Path(sdk_spec.origin).resolve().parent.parent

a = Analysis(
    [str(ROOT / 'sample_collector_app' / '__main__.py')], pathex=[str(ROOT), str(SDK_ROOT)],
    datas=collect_data_files('sample_collector_app'),
    hiddenimports=collect_submodules('uvicorn') + ['sample_collector_app.desktop', 'dsxa_sdk_py', 'dsxa_sdk_py.client', 'dsxa_sdk_py.models', 'dsxa_sdk_py.exceptions'],
    excludes=['tkinter', 'matplotlib', 'IPython', 'pytest'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='Sample Collector',
          console=False, icon=str(ROOT / 'build' / 'windows' / 'SampleCollector.ico'))
coll = COLLECT(exe, a.binaries, a.datas, name='Sample Collector')
