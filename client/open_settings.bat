@echo off
setlocal EnableDelayedExpansion
set "PYTHONUTF8=1"

REM Auto-select the first Python environment with PyQt5 installed
set "PY_CAND="
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command ^
  "$root = Split-Path -Parent (Split-Path -Parent '%~f0');" ^
  "$cands = New-Object System.Collections.Generic.List[string];" ^
  "if ($env:QWENDIVE_PYTHON) { $cands.Add($env:QWENDIVE_PYTHON) };" ^
  "$cands.Add((Join-Path $root '.venv\Scripts\python.exe'));" ^
  "foreach ($cmd in (Get-Command python -All -ErrorAction SilentlyContinue)) { if ($cmd.Source -and $cmd.Source -notlike '*WindowsApps*') { $cands.Add($cmd.Source) } };" ^
  "foreach ($base in @($env:CONDA_PREFIX, 'C:\ProgramData\anaconda3', 'C:\ProgramData\miniconda3', (Join-Path $env:USERPROFILE 'anaconda3'), (Join-Path $env:USERPROFILE 'miniconda3'), (Join-Path $env:LOCALAPPDATA 'anaconda3'), (Join-Path $env:LOCALAPPDATA 'miniconda3'))) { if ($base) { $cands.Add((Join-Path $base 'python.exe')) } };" ^
  "$seen = @{};" ^
  "foreach ($p in $cands) {" ^
  "  if (-not $p -or -not (Test-Path -LiteralPath $p) -or $seen.ContainsKey($p.ToLower())) { continue };" ^
  "  $seen[$p.ToLower()] = $true;" ^
  "  & $p -c 'import PyQt5' 2>$null;" ^
  "  if ($LASTEXITCODE -eq 0) { Write-Output $p; break }" ^
  "}"`) do set "PY_CAND=%%P"

if not defined PY_CAND (
    echo [QwenDive] ERROR: No Python environment with PyQt5 was found.
    echo [QwenDive] Run: pip install -r requirements-client.txt
    echo [QwenDive] Or set QWENDIVE_PYTHON=C:\path\to\python.exe
    pause
    exit /b 1
)

for %%I in ("%PY_CAND%") do set "PY_DIR=%%~dpI"
if exist "%PY_DIR%pythonw.exe" (
    start "" "%PY_DIR%pythonw.exe" "%~dp0settings_ui.py" %*
) else (
    start "" "%PY_CAND%" "%~dp0settings_ui.py" %*
)
