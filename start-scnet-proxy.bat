@echo off
cd /d "%~dp0"
if exist scnet-proxy.pid (
  echo Already running.
  exit /b 0
)
start "" /B python scnet_proxy.py >> scnet-proxy.log 2>&1
timeout /t 1 /nobreak >nul
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*scnet_proxy.py*' } | ForEach-Object { $_.ProcessId } | Set-Content -Path 'scnet-proxy.pid'"
echo SCNet2API Hub started: http://127.0.0.1:8791/v1
