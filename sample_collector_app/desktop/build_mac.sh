#!/usr/bin/env bash
set -euo pipefail
DESKTOP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="$(cd "$DESKTOP_DIR/.." && pwd)"
PYTHON="${PYTHON:-python3}"
VENV="$APP_ROOT/.venv"
if [ ! -x "$VENV/bin/python" ]; then "$PYTHON" -m venv "$VENV"; fi
cd "$APP_ROOT"
"$VENV/bin/python" -m pip install -r requirements.txt
"$VENV/bin/python" -m PyInstaller --noconfirm --clean --workpath "$APP_ROOT/build" --distpath "$APP_ROOT/dist" "$DESKTOP_DIR/se_tools.spec"
echo "Built: $APP_ROOT/dist/Sample Collector.app"
