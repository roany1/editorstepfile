# Build — Windows 11 / 10 x64

Requirements: 64-bit Python 3.12 (python.org installer), Git, Inno Setup 6
(`iscc` on PATH) for the installer, optionally `signtool` (Windows SDK).

```powershell
git clone <repo> ; cd thermal-cad-studio
powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1
powershell -ExecutionPolicy Bypass -File scripts\build_windows_x64.ps1
```

`build_windows_x64.ps1`:
1. runs the test suite (aborts on failure);
2. builds `dist\ThermalCADStudio\` with PyInstaller (onedir, LGPL-friendly);
3. runs the frozen `ThermalCADStudio.exe --self-test`;
4. checks the PE machine type is x64;
5. signs the exe if `TCAD_WIN_CERT_PFX`, `TCAD_WIN_CERT_PASSWORD`,
   `TCAD_WIN_TIMESTAMP_URL` are set (your certificate; nothing is stored in the repo);
6. creates `ThermalCADStudio-<ver>-win-x64-portable.zip` and the Inno Setup
   installer `ThermalCADStudio-<ver>-win-x64-setup.exe` (signed if configured);
7. writes a CycloneDX SBOM.

Windows 10: supported from build 17763 (1809) as declared in the installer;
not tested in development.
