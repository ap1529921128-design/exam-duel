@echo off
setlocal EnableExtensions
rem NOTE 1: %0 is shifted by the argument loop, so capture the script directory first.
rem NOTE 2: the server is started through "server.py --detach" instead of "start",
rem because "start" lets the background server inherit the caller handles and any
rem caller that captures output (tests, CI, "| tee") then blocks until the server exits.
set "SELF_DIR=%~dp0"
pushd "%SELF_DIR%"

set "OPEN_ARG=--open"
set "ARGS="

:parse
if "%~1"=="" goto run
if /i "%~1"=="--no-open" (
  set "OPEN_ARG="
) else (
  set "ARGS=%ARGS% "%~1""
)
shift
goto parse

:run
set "PY="
for /f "usebackq delims=" %%i in (`py -3.12 -c "import sys;sys.stdout.write(sys.executable if sys.version_info>=(3,12) else '')" 2^>nul`) do if not "%%i"=="" set "PY=%%i"
if not exist "%PY%" (
  set "PY="
  for /f "usebackq delims=" %%i in (`py -3 -c "import sys;sys.stdout.write(sys.executable if sys.version_info>=(3,12) else '')" 2^>nul`) do if not "%%i"=="" set "PY=%%i"
)
if not exist "%PY%" (
  set "PY="
  for /f "usebackq delims=" %%i in (`python -c "import sys;sys.stdout.write(sys.executable if sys.version_info>=(3,12) else '')" 2^>nul`) do if not "%%i"=="" set "PY=%%i"
)
if not exist "%PY%" (
  echo [ERROR] Python 3.12+ was not found. Install Python 3.12 or run: py -3.12 server.py --open
  popd
  pause
  exit /b 1
)

"%PY%" -B -X utf8 "%SELF_DIR%server.py" --detach %OPEN_ARG% %ARGS%
if errorlevel 1 (
  echo [ERROR] The game server failed to start. See the message above.
  popd
  pause
  exit /b 1
)
popd
exit /b 0
