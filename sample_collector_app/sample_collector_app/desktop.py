"""
Desktop launcher for Sample Collector (the SE Tools webapp): runs sample_collector_app.webapps.se_tools_app on a free localhost port in a background thread
and shows it in a native window via pywebview. Build with build_mac.sh or build_windows.ps1.

Per-user state lives outside the installed app. Windows uses %LOCALAPPDATA%/Sample Collector (logs under logs/).
On macOS:
  ~/Library/Application Support/SE Tools/   config, search database, relative download folders (working dir)
  ~/Library/Logs/SE Tools/se-tools.log      log file (a windowed app has no console)
  ~/Downloads/Sample Collector/             default download folder (users can pick another in the UI)
"""
import logging
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import threading
import time

APP_NAME = 'Sample Collector'
# per-user folders keep the original SE Tools name so existing config and saved sample sets are found
DATA_DIR_NAME = 'SE Tools'
if sys.platform == 'win32':
    DATA_DIR = pathlib.Path(os.environ.get('LOCALAPPDATA', pathlib.Path.home() / 'AppData' / 'Local')) / APP_NAME
    LOG_DIR = DATA_DIR / 'logs'
else:
    DATA_DIR = pathlib.Path.home() / 'Library' / 'Application Support' / DATA_DIR_NAME
    LOG_DIR = pathlib.Path.home() / 'Library' / 'Logs' / DATA_DIR_NAME

# when frozen, bundled data files are unpacked under sys._MEIPASS; from source they sit next to this file
BUNDLE_DIR = pathlib.Path(__file__).resolve().parent
DEFAULT_CONFIG = BUNDLE_DIR / 'se_tools_config.default.json'
DEFAULT_DOWNLOAD_DIR = pathlib.Path.home() / 'Downloads' / 'Sample Collector'
# a stable port keeps the page origin stable, so the webview's localStorage (remembered folder, name format) persists
PREFERRED_PORT = 8687


class DesktopApi:
    """Native helpers exposed to the page as window.pywebview.api.*"""

    def __init__(self):
        self._window = None  # private: pywebview exposes public attributes to the page

    def default_download_folder(self) -> str:
        return str(DEFAULT_DOWNLOAD_DIR)

    def choose_folder(self, start_folder: str = '') -> str | None:
        import webview
        start = pathlib.Path(start_folder).expanduser() if start_folder else DEFAULT_DOWNLOAD_DIR
        while not start.is_dir() and start != start.parent:
            start = start.parent
        result = self._window.create_file_dialog(webview.FileDialog.FOLDER, directory=str(start))
        return result[0] if result else None

    def choose_files(self, start_folder: str = '') -> list[str]:
        import webview
        start = pathlib.Path(start_folder).expanduser() if start_folder else pathlib.Path.home()
        while not start.is_dir() and start != start.parent:
            start = start.parent
        result = self._window.create_file_dialog(webview.FileDialog.OPEN, directory=str(start), allow_multiple=True)
        return list(result) if result else []

    def save_text_file(self, default_name: str, text: str) -> str | None:
        """Native Save dialog for exports; returns the written path, or None if cancelled."""
        import webview
        start = DEFAULT_DOWNLOAD_DIR if DEFAULT_DOWNLOAD_DIR.is_dir() else pathlib.Path.home() / 'Downloads'
        result = self._window.create_file_dialog(webview.FileDialog.SAVE, directory=str(start), save_filename=default_name)
        if not result:
            return None
        path = pathlib.Path(result if isinstance(result, str) else result[0])
        path.write_text(text, encoding='utf-8')
        return str(path)

    def reveal_folder(self, folder: str):
        path = pathlib.Path(folder).expanduser()
        if path.is_dir():
            if sys.platform == 'win32':
                os.startfile(str(path))
            else:
                subprocess.run(['open', str(path)], check=False)


def prepare_user_dirs() -> pathlib.Path:
    """Creates per-user dirs, seeds the config on first run and returns the config path."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / 'database').mkdir(exist_ok=True)  # se_tools_app writes database/se_tools.json relative to cwd

    config_path = DATA_DIR / 'se_tools_config.json'
    if not config_path.exists():
        shutil.copyfile(DEFAULT_CONFIG, config_path)
    return config_path


def configure_logging():
    handler = logging.FileHandler(LOG_DIR / 'se-tools.log')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)-8s %(name)s: %(message)s'))
    for logger in (logging.getLogger(), logging.getLogger('dpa-proxy')):
        logger.addHandler(handler)
    logging.getLogger().setLevel(os.getenv('LOG_LEVEL', 'INFO').upper())


def find_port() -> int:
    """PREFERRED_PORT if available, otherwise any free port."""
    for port in (PREFERRED_PORT, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(('127.0.0.1', port))
            except OSError:
                continue
            return s.getsockname()[1]
    raise RuntimeError('No free port available')


def main():
    if '--smoke-test' in sys.argv:
        # CI starts the frozen backend without opening a GUI or touching real user data.
        import json
        try:
            from sample_collector_app.smoke import run
            run()
            report = {'status': 'ok'}
        except Exception as exc:
            report = {'status': 'error', 'detail': str(exc)}
        report_path = os.environ.get('SAMPLE_COLLECTOR_SMOKE_REPORT')
        if report_path:
            pathlib.Path(report_path).write_text(json.dumps(report), encoding='utf-8')
        if report['status'] != 'ok':
            raise SystemExit(1)
        return
    config_path = prepare_user_dirs()
    os.chdir(DATA_DIR)
    os.environ['SE_TOOLS_CONFIG'] = str(config_path)  # read by SEToolsApp.startup
    configure_logging()

    # imported after the environment is set up, so the app picks up the per-user config and working dir
    import uvicorn
    import webview
    from sample_collector_app.webapps.se_tools_app import app

    port = find_port()
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_config=None))
    server_thread = threading.Thread(target=server.run, name='uvicorn', daemon=True)
    server_thread.start()

    deadline = time.monotonic() + 30
    while not server.started:
        if not server_thread.is_alive() or time.monotonic() > deadline:
            logging.error('Sample Collector server failed to start; see %s', LOG_DIR / 'se-tools.log')
            sys.exit(1)
        time.sleep(0.05)

    api = DesktopApi()
    api._window = webview.create_window(APP_NAME, f'http://127.0.0.1:{port}/', js_api=api,
                                        width=1280, height=860, min_size=(900, 600))
    # private_mode would discard localStorage on every launch
    webview.start(gui='edgechromium' if sys.platform == 'win32' else None,
                  private_mode=False, storage_path=str(DATA_DIR / 'webview'))

    server.should_exit = True
    server_thread.join(timeout=5)


if __name__ == '__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    main()
