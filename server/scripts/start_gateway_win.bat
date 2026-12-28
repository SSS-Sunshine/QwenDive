@echo off
setlocal EnableDelayedExpansion
set "PYTHONUTF8=1"

REM Start QwenDive CPU Gateway locally on Windows (ws://127.0.0.1:8151, 0 GPU required!)
REM Ideal for Alibaba Cloud Bailian (DashScope) / OpenAI-compatible API users without a GPU server.
REM Configure QWENDIVE_VLLM_URL, QWENDIVE_API_KEY, QWENDIVE_VLLM_MODEL in ..\.env first!

set "REPO_ROOT=%~dp0..\.."
for %%I in ("%REPO_ROOT%") do set "REPO_ROOT=%%~fI"

set "PY_CAND="
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command ^
  "$root = '%REPO_ROOT%';" ^
  "$cands = New-Object System.Collections.Generic.List[string];" ^
  "if ($env:QWENDIVE_PYTHON) { $cands.Add($env:QWENDIVE_PYTHON) };" ^
  "$cands.Add((Join-Path $root '.venv\Scripts\python.exe'));" ^
  "foreach ($cmd in (Get-Command python -All -ErrorAction SilentlyContinue)) { if ($cmd.Source -and $cmd.Source -notlike '*WindowsApps*') { $cands.Add($cmd.Source) } };" ^
  "foreach ($base in @($env:CONDA_PREFIX, 'C:\ProgramData\anaconda3', 'C:\ProgramData\miniconda3', (Join-Path $env:USERPROFILE 'anaconda3'), (Join-Path $env:USERPROFILE 'miniconda3'))) { if ($base) { $cands.Add((Join-Path $base 'python.exe')) } };" ^
  "$seen = @{};" ^
  "foreach ($p in $cands) {" ^
  "  if (-not $p -or -not (Test-Path -LiteralPath $p) -or $seen.ContainsKey($p.ToLower())) { continue };" ^
  "  $seen[$p.ToLower()] = $true;" ^
  "  & $p -c 'import fastapi, uvicorn, httpx, av' 2>$null;" ^
  "  if ($LASTEXITCODE -eq 0) { Write-Output $p; break }" ^
  "}"`) do set "PY_CAND=%%P"

if not defined PY_CAND (
    echo [QwenDive-Gateway] ERROR: No Python with fastapi/uvicorn/httpx/av found.
    echo [QwenDive-Gateway] Run: pip install -r requirements-server.txt
    pause
    exit /b 1
)

REM Load .env into current environment (ignores comments and blank lines)
if exist "%REPO_ROOT%\.env" (
    for /f "usebackq eol=# tokens=1,* delims==" %%A in ("%REPO_ROOT%\.env") do (
        if not "%%A"=="" set "%%A=%%B"
    )
)

set "PYTHONPATH=%REPO_ROOT%;%PYTHONPATH%"
set "CUDA_VISIBLE_DEVICES="
if not defined QWENDIVE_CPU_GATEWAY set "QWENDIVE_CPU_GATEWAY=1"

echo [QwenDive-Gateway] Starting local 0-GPU gateway on http://127.0.0.1:8151 ^(ws://127.0.0.1:8151/ws/skydive-native^)
echo [QwenDive-Gateway] Backend: %QWENDIVE_VLLM_URL% ^| Model: %QWENDIVE_VLLM_MODEL%
"%PY_CAND%" -m uvicorn server.gateway:app --host 127.0.0.1 --port 8151 --ws-max-size 16777216 --ws-per-message-deflate false
pause
