#!/usr/bin/env bash
# Runs inside the GameLearner Linux environment. Installs everything the engine needs.
# Usage: setup_engine.sh gpu|cpu
set -euo pipefail
MODE="${1:-cpu}"
APP=/opt/game-learner
export DEBIAN_FRONTEND=noninteractive

echo "  - Installing system packages (Python, ffmpeg, build tools)..."
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip python3-dev ffmpeg libgl1 libglib2.0-0 \
    zlib1g-dev build-essential cmake pkg-config git >/dev/null

echo "  - Creating the Python environment..."
[ -x "$APP/.venv/bin/python" ] || python3 -m venv "$APP/.venv"
PIP="$APP/.venv/bin/pip"
"$PIP" install -q --upgrade pip wheel setuptools

if ! "$APP/.venv/bin/python" -c "import torch" 2>/dev/null; then
  if [ "$MODE" = "gpu" ]; then
    echo "  - Installing the AI library with NVIDIA GPU support (about 2.5 GB, be patient)..."
    "$PIP" install -q torch
  else
    echo "  - Installing the AI library (CPU version, about 200 MB)..."
    "$PIP" install -q torch --index-url https://download.pytorch.org/whl/cpu
  fi
fi

echo "  - Installing the emulator engine and app libraries..."
"$PIP" install -q -r "$APP/requirements.txt"

echo "  - Checking everything works..."
"$APP/.venv/bin/python" - <<'PY'
import importlib, sys
ok = True
for mod in ("stable_retro", "stable_baselines3", "torch", "cv2", "flask", "imageio_ffmpeg"):
    try:
        importlib.import_module(mod)
        print(f"      ok  {mod}")
    except Exception as e:
        print(f"      !!  {mod}: {e}")
        ok = False
import torch
print("      GPU:", torch.cuda.get_device_name(0) if torch.cuda.is_available() else "none (CPU training)")
sys.exit(0 if ok else 1)
PY
mkdir -p "$APP/runs" "$APP/games" "$APP/states"
echo "  - Done."
