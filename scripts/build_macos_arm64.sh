#!/usr/bin/env bash
# macOS Apple Silicon (arm64) .app + .dmg — native arm64, no Rosetta 2.
exec bash "$(dirname "$0")/_build_macos_common.sh" arm64
