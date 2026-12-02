#!/usr/bin/env bash
# Create the development environment on macOS (Intel or Apple Silicon, native).
#   bash scripts/setup_macos.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${TCAD_PYTHON:-python3.12}"
ARCH="$($PY -c 'import platform; print(platform.machine())')"
echo "Python architecture: $ARCH (host: $(uname -m))"
if [[ "$(uname -m)" == "arm64" && "$ARCH" != "arm64" ]]; then
  echo "ERROR: x86_64 Python on Apple Silicon would run under Rosetta 2. Install a native arm64 Python." >&2
  exit 1
fi
"$PY" -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -r requirements-dev.txt
./.venv/bin/python main.py --self-test
echo "Environment ready. Run: ./.venv/bin/python main.py --demo"
