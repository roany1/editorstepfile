# Build — macOS Apple Silicon (arm64: M1, M2, M3, M4 and later)

Requirements: an Apple Silicon Mac (or CI runner `macos-latest`), macOS 12+,
**native arm64** Python 3.12 (python.org universal installer or Homebrew in
`/opt/homebrew`). An x86_64 Python would run under Rosetta 2: the setup and
build scripts detect this and stop.

```bash
bash scripts/setup_macos.sh
bash scripts/build_macos_arm64.sh
```

Same steps as the Intel build, with the architecture check requiring `arm64`
in every Mach-O file. Output: `ThermalCADStudio-<ver>-macos-arm64.dmg`.

Universal 2: `scripts/build_macos_universal.sh` checks whether all OCCT
binaries are universal; with the current cadquery-ocp wheels they are not, so
the script exits with an explanation. Distribute the two native DMGs.
