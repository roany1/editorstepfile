#!/usr/bin/env bash
# Shared macOS build logic. Usage: _build_macos_common.sh x86_64|arm64
# Optional signing / notarisation (credentials supplied by the project owner):
#   TCAD_MAC_SIGN_IDENTITY="Developer ID Application: Name (TEAMID)"
#   TCAD_NOTARY_PROFILE=<keychain profile created with: xcrun notarytool store-credentials>
set -euo pipefail
ARCH="$1"
cd "$(dirname "$0")/.."
PY=./.venv/bin/python
[[ -x "$PY" ]] || { echo "Run scripts/setup_macos.sh first" >&2; exit 1; }
PYARCH="$($PY -c 'import platform; print(platform.machine())')"
if [[ "$PYARCH" != "$ARCH" ]]; then
  echo "ERROR: this build needs a native $ARCH Python (found $PYARCH). OCP wheels are single-architecture;" >&2
  echo "       build each architecture on (or with a Python of) that architecture." >&2
  exit 1
fi
VERSION="$($PY -c 'import tcad_bootstrap;tcad_bootstrap.ensure_tcad();import tcad;print(tcad.__version__)')"
$PY scripts/run_tests.py --quick
$PY -m pip install --no-deps --force-reinstall .
export TCAD_TARGET_ARCH="$ARCH"
$PY -m PyInstaller installer/thermalcad.spec --noconfirm --distpath "dist/macos-$ARCH" --workpath "build/pyi-$ARCH"
APP="dist/macos-$ARCH/ThermalCADStudio.app"
"$APP/Contents/MacOS/ThermalCADStudio" --self-test
# real GUI start: main window + 3D view + demo assembly (exit 0 ok, 1 error, 2 no usable OpenGL)
set +e
"$APP/Contents/MacOS/ThermalCADStudio" --gui-self-test "dist/gui-self-test-macos-$ARCH.png"
GUI_RC=$?
set -e
[[ -f "dist/gui-self-test-macos-$ARCH.png.txt" ]] && cat "dist/gui-self-test-macos-$ARCH.png.txt"
if [[ $GUI_RC -eq 1 ]]; then echo "GUI self-test failed" >&2; exit 1; fi
if [[ $GUI_RC -eq 2 ]]; then echo "WARNING: GUI started but OpenGL is not usable on this machine"; fi

# architecture check of every Mach-O in the bundle
BAD=0
while IFS= read -r -d '' f; do
  if file "$f" | grep -q "Mach-O"; then
    if ! lipo -archs "$f" 2>/dev/null | tr ' ' '\n' | grep -qx "$ARCH"; then
      echo "WRONG ARCH: $f -> $(lipo -archs "$f" 2>/dev/null)"; BAD=1
    fi
  fi
done < <(find "$APP" -type f \( -perm -111 -o -name '*.so' -o -name '*.dylib' \) -print0)
[[ $BAD -eq 0 ]] || { echo "Architecture check failed" >&2; exit 1; }
echo "Architecture check: all Mach-O binaries contain $ARCH"

if [[ -n "${TCAD_MAC_SIGN_IDENTITY:-}" ]]; then
  codesign --deep --force --options runtime --timestamp \
    --entitlements installer/macos/entitlements.plist --sign "$TCAD_MAC_SIGN_IDENTITY" "$APP"
  codesign --verify --deep --strict --verbose=2 "$APP"
else
  echo "WARNING: not signed (TCAD_MAC_SIGN_IDENTITY not set)"
fi

DMG="dist/ThermalCADStudio-$VERSION-macos-$ARCH.dmg"
rm -f "$DMG"
STAGE="$(mktemp -d)"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "Thermal CAD Studio Professional" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
rm -rf "$STAGE"

if [[ -n "${TCAD_MAC_SIGN_IDENTITY:-}" ]]; then
  codesign --force --timestamp --sign "$TCAD_MAC_SIGN_IDENTITY" "$DMG"
fi
if [[ -n "${TCAD_NOTARY_PROFILE:-}" ]]; then
  xcrun notarytool submit "$DMG" --keychain-profile "$TCAD_NOTARY_PROFILE" --wait
  xcrun stapler staple "$DMG"
else
  echo "WARNING: not notarised (TCAD_NOTARY_PROFILE not set)"
fi
$PY scripts/generate_sbom.py --out "dist/ThermalCADStudio-$VERSION-macos-$ARCH.sbom.json"
echo "Done: $DMG"
