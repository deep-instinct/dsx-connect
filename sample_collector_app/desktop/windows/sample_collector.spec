# Run on Windows via desktop/build_windows.ps1.
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

DESKTOP = Path(SPECPATH).parent
ROOT = DESKTOP.parent

a = Analysis(
    [str(ROOT / 'sample_collector_app' / '__main__.py')], pathex=[str(ROOT)],
    datas=collect_data_files('sample_collector_app'),
    hiddenimports=collect_submodules('uvicorn') + ['sample_collector_app.desktop'],
    excludes=['tkinter', 'matplotlib', 'IPython', 'pytest'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='Sample Collector',
          console=False, icon=str(ROOT / 'build' / 'windows' / 'SampleCollector.ico'))
coll = COLLECT(exe, a.binaries, a.datas, name='Sample Collector')
