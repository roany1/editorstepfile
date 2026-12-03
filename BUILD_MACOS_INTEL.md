# Build — macOS Intel (x86_64)

Requirements: an Intel Mac (or CI runner `macos-15-intel`) with macOS 12+, native
x86_64 Python 3.12 (python.org universal installer run natively, or Homebrew on
Intel), Xcode command-line tools.

```bash
bash scripts/setup_macos.sh
bash scripts/build_macos_intel.sh
```

The script runs the tests, builds `ThermalCADStudio.app` with PyInstaller,
runs the frozen self-test, verifies with `lipo` that **every** Mach-O binary in
the bundle contains `x86_64`, signs (hardened runtime) if
`TCAD_MAC_SIGN_IDENTITY` is set, creates `ThermalCADStudio-<ver>-macos-x86_64.dmg`,
notarises and staples it if `TCAD_NOTARY_PROFILE` (a `notarytool` keychain
profile) is set, and writes the SBOM.

Signing/notarisation credentials (Developer ID certificate, Apple ID/team or
API key) must be provided by the project owner; none are included.
