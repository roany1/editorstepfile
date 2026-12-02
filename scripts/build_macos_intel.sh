#!/usr/bin/env bash
# macOS Intel (x86_64) .app + .dmg — run with a native x86_64 Python (Intel Mac or CI macos-13 runner).
exec bash "$(dirname "$0")/_build_macos_common.sh" x86_64
