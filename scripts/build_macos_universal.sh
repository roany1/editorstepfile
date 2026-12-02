#!/usr/bin/env bash
# Universal 2 build feasibility check.
#
# A Universal Binary requires EVERY native library to contain both x86_64 and
# arm64 slices. PySide6 ships universal2 wheels, but cadquery-ocp (Open
# CASCADE bindings) ships separate x86_64 and arm64 wheels, and the OCCT
# dylibs inside them are single-architecture. Merging two independently built
# Python bundles with lipo is not supported by PyInstaller and is not
# attempted here. This script therefore verifies the situation and, unless a
# universal OCP build is provided, exits with an explanation instead of
# producing a broken bundle. Ship the two native DMGs instead.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=./.venv/bin/python
OCPDIR="$($PY -c 'import OCP, os; print(os.path.dirname(OCP.__file__))')"
NONUNIVERSAL=0
while IFS= read -r -d '' f; do
  archs="$(lipo -archs "$f" 2>/dev/null || true)"
  if [[ "$archs" != *x86_64* || "$archs" != *arm64* ]]; then NONUNIVERSAL=$((NONUNIVERSAL+1)); fi
done < <(find "$OCPDIR" "$OCPDIR/.." -maxdepth 2 \( -name '*.so' -o -name '*.dylib' \) -print0 2>/dev/null)
if [[ $NONUNIVERSAL -gt 0 ]]; then
  echo "Universal build NOT possible: $NONUNIVERSAL OCP/OCCT binaries are single-architecture."
  echo "Use scripts/build_macos_intel.sh and scripts/build_macos_arm64.sh."
  exit 2
fi
$PY -m pip install --no-deps --force-reinstall .
export TCAD_TARGET_ARCH=universal2
$PY -m PyInstaller installer/thermalcad.spec --noconfirm --distpath dist/macos-universal2 --workpath build/pyi-u2
echo "Universal2 bundle: dist/macos-universal2/ThermalCADStudio.app"
