# Create the development environment on Windows 10/11 x64.
#   powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = if ($env:TCAD_PYTHON) { $env:TCAD_PYTHON } else { "py -3.12" }
$arch = (& cmd /c "$py -c ""import platform;print(platform.machine())""")
if ($arch -notmatch "AMD64|x86_64") { throw "A 64-bit x86-64 Python is required (found $arch)" }
& cmd /c "$py -m venv .venv"
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
& .\.venv\Scripts\python.exe main.py --self-test
Write-Host "Environment ready. Run:  .\.venv\Scripts\python.exe main.py --demo"
