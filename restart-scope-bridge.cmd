@echo off
setlocal
cd /d "%~dp0"
set "ASC_BRIDGE_RESTART_CHECK_ONLY="
if /i "%~1"=="--check" set "ASC_BRIDGE_RESTART_CHECK_ONLY=1"
echo Checking and restarting the local scope bridge...
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $listeners=@(Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue); if($listeners.Count -eq 0){Write-Output 'No existing bridge. Ready to start.'; exit 0}; $owners=@($listeners.OwningProcess | Select-Object -Unique); if($owners.Count -ne 1){throw 'Port 8765 has multiple owners. No process was stopped.'}; $bridgeProcessId=$owners[0]; $process=Get-CimInstance Win32_Process -Filter ('ProcessId = '+$bridgeProcessId); $expected=Join-Path (Get-Location).Path 'scope_bridge.py'; if($process.Name -notin @('python.exe','pythonw.exe') -or $process.CommandLine -notlike ('*'+$expected+'*')){throw 'Port 8765 belongs to another program. No process was stopped.'}; $health=Invoke-RestMethod 'http://127.0.0.1:8765/health' -TimeoutSec 4 -DisableKeepAlive; if($health.status -ne 'ok'){throw 'Bridge health could not be confirmed. No process was stopped.'}; foreach($field in @('scopeBusy','generatorBusy','supplyBusy')){if($null -eq $health.$field -or $health.$field -isnot [bool]){throw ('Bridge activity state is unavailable: '+$field)}; if($health.$field){throw 'An instrument operation is running. Pause the test and retry.'}}; Write-Output ('Bridge '+$bridgeProcessId+' is idle. Browser connections will reconnect after restart.'); if($env:ASC_BRIDGE_RESTART_CHECK_ONLY -eq '1'){Write-Output 'Check only. No process was stopped.'; exit 0}; Stop-Process -Id $bridgeProcessId -ErrorAction Stop; Wait-Process -Id $bridgeProcessId -Timeout 10 -ErrorAction SilentlyContinue; if(Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue){throw 'Port 8765 is still occupied. Restart cancelled.'}"
if errorlevel 1 (
  echo Restart cancelled. See the error above.
  if not defined ASC_BRIDGE_RESTART_CHECK_ONLY pause
  exit /b 1
)
if defined ASC_BRIDGE_RESTART_CHECK_ONLY exit /b 0
call "%~dp0start-scope-bridge.cmd"
