# Build the Windows x64 portable package and installer.
#   powershell -ExecutionPolicy Bypass -File scripts\build_windows_x64.ps1
# Optional code signing (credentials supplied by the project owner, never stored in the repo):
#   $env:TCAD_WIN_CERT_PFX = "C:\path\cert.pfx"; $env:TCAD_WIN_CERT_PASSWORD = "..."
#   $env:TCAD_WIN_TIMESTAMP_URL = "http://timestamp.digicert.com"   (or your CA's RFC 3161 server)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "Run scripts\setup_windows.ps1 first" }
$version = (& $py -c "import tcad_bootstrap;tcad_bootstrap.ensure_tcad();import tcad;print(tcad.__version__)")

& $py scripts/run_tests.py --quick
if ($LASTEXITCODE -ne 0) { throw "Tests failed - build aborted" }

& $py -m pip install --no-deps --force-reinstall .
& $py -m PyInstaller installer/thermalcad.spec --noconfirm --distpath dist --workpath build/pyi
$exe = "dist\ThermalCADStudio\ThermalCADStudio.exe"
& $exe --self-test
if ($LASTEXITCODE -ne 0) { throw "Frozen self-test failed" }

# real GUI start: main window + 3D view + demo assembly (exit 0 ok, 1 error, 2 no usable OpenGL)
$img = Join-Path (Resolve-Path dist) "gui-self-test-win-x64.png"
$p = Start-Process -FilePath $exe -ArgumentList "--gui-self-test", "`"$img`"" -Wait -PassThru
if (Test-Path "$img.txt") { Get-Content "$img.txt" }
if ($p.ExitCode -eq 1) { throw "GUI self-test failed" }
if ($p.ExitCode -eq 2) { Write-Warning "GUI started but OpenGL is not usable on this machine (expected on GPU-less CI)" }

# architecture check of the main executable (PE machine field 0x8664 = x64)
$bytes = [System.IO.File]::ReadAllBytes((Resolve-Path $exe))
$pe = [BitConverter]::ToInt32($bytes, 0x3C)
$machine = [BitConverter]::ToUInt16($bytes, $pe + 4)
if ($machine -ne 0x8664) { throw ("Unexpected PE machine 0x{0:X}" -f $machine) }
Write-Host "Architecture check: x64 OK"

function Sign-File($path) {
  if (-not $env:TCAD_WIN_CERT_PFX) { Write-Warning "Not signed: TCAD_WIN_CERT_PFX not set"; return }
  $ts = if ($env:TCAD_WIN_TIMESTAMP_URL) { $env:TCAD_WIN_TIMESTAMP_URL } else { throw "TCAD_WIN_TIMESTAMP_URL required" }
  & signtool sign /fd SHA256 /f $env:TCAD_WIN_CERT_PFX /p $env:TCAD_WIN_CERT_PASSWORD /tr $ts /td SHA256 $path
  if ($LASTEXITCODE -ne 0) { throw "signtool failed for $path" }
}
Sign-File $exe

# portable zip
$portable = "dist\ThermalCADStudio-$version-win-x64-portable.zip"
if (Test-Path $portable) { Remove-Item $portable }
Compress-Archive -Path dist\ThermalCADStudio\* -DestinationPath $portable

# installer (Inno Setup 6 must be installed: iscc on PATH)
& iscc /DAppVersion=$version /DSourceDir=..\..\dist\ThermalCADStudio installer\windows\thermalcad.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
Sign-File "dist\ThermalCADStudio-$version-win-x64-setup.exe"

& $py scripts/generate_sbom.py --out "dist\ThermalCADStudio-$version-win-x64.sbom.json"
Write-Host "Done: $portable and dist\ThermalCADStudio-$version-win-x64-setup.exe"
