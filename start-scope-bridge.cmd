@echo off
setlocal
cd /d "%~dp0"
echo Starting the local RIGOL MHO 5054 scope bridge...
echo Scope IP: 192.168.110.10
echo Video: H.264 on port 9001 through the local bridge
echo Generator: DG4102 at 192.168.110.11 via SCPI port 5555
echo Source captures: E:\runs (one folder per automation)
echo Lossless archives: %~dp0runs (tar.zst, Zstandard level 9)
echo Compression starts after all groups finish; pauses keep RAW for resume.
echo Existing folders stay unchanged; existing archive requests are not resumed on startup.
echo Keep this window open while using the live scope display.
echo.

py -3.12 -c "import sys" >nul 2>&1
if not errorlevel 1 (
  echo Using Python 3.12 via the Python launcher.
  py -3.12 "%~dp0scope_bridge.py" --scope-ip 192.168.110.10 --scope-port 5025 --runs-dir "E:\runs" --archive-dir "%~dp0runs" --skip-archive-recovery
  goto finished
)

py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 (
  echo Using the default Python 3 installation.
  py -3 "%~dp0scope_bridge.py" --scope-ip 192.168.110.10 --scope-port 5025 --runs-dir "E:\runs" --archive-dir "%~dp0runs" --skip-archive-recovery
  goto finished
)

python -c "import sys" >nul 2>&1
if not errorlevel 1 (
  echo Using the python command from PATH.
  python "%~dp0scope_bridge.py" --scope-ip 192.168.110.10 --scope-port 5025 --runs-dir "E:\runs" --archive-dir "%~dp0runs" --skip-archive-recovery
  goto finished
)

echo Python was not found.
echo Install Python 3.12 or run this script with Python available in PATH.

:finished
echo.
echo The scope bridge has stopped.
pause
