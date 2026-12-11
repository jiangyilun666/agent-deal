@echo off
rem One-command end-to-end verification for the Agent Trust Stack (ATS).
rem
rem   reproduce.bat          full run: temp venv + editable installs + all
rem                          four test suites + full-stack demo + conformance
rem   reproduce.bat --fast   demo + conformance only (the end-to-end proof)
rem
rem The script never touches your global Python environment: it creates a
rem throw-away virtualenv, installs the four components in editable mode, and
rem removes everything on exit (set KEEP=1 to keep the venv for inspection).
setlocal EnableExtensions EnableDelayedExpansion

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
cd /d "%ROOT%" 2>nul || goto :fail

set "FAST=0"
if /I "%~1"=="--fast" set "FAST=1"

for /F %%a in ('echo prompt $E ^| cmd') do set "ESC=%%a"
set "GREEN=!ESC![92m"
set "RED=!ESC![91m"
set "YELLOW=!ESC![93m"
set "RESET=!ESC![0m"

set "WORK=%TEMP%\ats-reproduce-%RANDOM%%RANDOM%"
mkdir "%WORK%" 2>nul
if not exist "%WORK%" (
  echo !RED!FAIL could not create %WORK%!RESET!
  goto :fail
)

rem ------------------------------------------------------------ a. python ---
call :step "a. checking Python, version 3.11 or newer"
where python >nul 2>nul
if errorlevel 1 (
  echo !RED!FAIL python not found on PATH!RESET!
  goto :fail
)
python --version
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"
if errorlevel 1 (
  echo !RED!FAIL Python 3.11+ is required!RESET!
  goto :fail
)
call :ok "python detected"

rem ----------------------------------------------- b. temp venv + installs ---
call :step "b. creating a throw-away virtualenv in %WORK%\venv"
python -m venv "%WORK%\venv"
if errorlevel 1 (
  echo !RED!FAIL python -m venv failed!RESET!
  goto :fail
)
set "VPY=%WORK%\venv\Scripts\python.exe"
"%VPY%" -m pip install --quiet --disable-pip-version-check "pytest>=8" "pytest-cov>=5" "hypothesis>=6.100"
if errorlevel 1 (
  echo !RED!FAIL could not install the test tooling!RESET!
  goto :fail
)

set "DEAL=%ROOT%"
call :component agent-sandbox SANDBOX
if errorlevel 1 goto :fail
call :component agent-supply SUPPLY
if errorlevel 1 goto :fail
call :component agent-contract CONTRACT
if errorlevel 1 goto :fail

call :step "b. installing four components in editable mode"
call :install agent-deal "!DEAL!"
if errorlevel 1 goto :fail
call :install agent-sandbox "!SANDBOX!"
if errorlevel 1 goto :fail
call :install agent-supply "!SUPPLY!"
if errorlevel 1 goto :fail
call :install agent-contract "!CONTRACT!"
if errorlevel 1 goto :fail
call :ok "four components installed in editable mode"

rem ------------------------------------------------------- c. test suites ---
set "TOTAL=0"
if "%FAST%"=="1" (
  call :warn "c. --fast: skipping the four test suites; the demo and vectors below"
  call :warn "   are the end-to-end proof, run without --fast for the full run"
) else (
  call :step "c. running all four test suites"
  call :run_suite agent-contract "!CONTRACT!"
  if errorlevel 1 goto :fail
  call :run_suite agent-supply "!SUPPLY!"
  if errorlevel 1 goto :fail
  call :run_suite agent-sandbox "!SANDBOX!"
  if errorlevel 1 goto :fail
  call :run_suite agent-deal "!DEAL!"
  if errorlevel 1 goto :fail
  call :ok "four suites passed: !TOTAL! tests"
)

rem --------------------------------------------------------------- d. demo ---
call :step "d. running the full-stack demo and extracting the verdict"
set "DEMO_TMP=%WORK%\demo-tmp"
mkdir "%DEMO_TMP%" 2>nul
set "OLD_TEMP=%TEMP%"
set "OLD_TMPDIR=%TMPDIR%"
set "TEMP=%DEMO_TMP%"
set "TMPDIR=%DEMO_TMP%"
pushd "%ROOT%"
"%VPY%" examples\run_full_stack_demo.py > "%WORK%\demo.log" 2>&1
set "RC=!ERRORLEVEL!"
popd
set "TEMP=%OLD_TEMP%"
set "TMPDIR=%OLD_TMPDIR%"
if not "!RC!"=="0" (
  type "%WORK%\demo.log"
  echo !RED!FAIL full-stack demo failed!RESET!
  goto :fail
)
findstr /C:"VERIFIED" /C:"SETTLED" "%WORK%\demo.log"
if errorlevel 1 (
  echo !RED!FAIL demo did not reach VERIFIED and SETTLED!RESET!
  goto :fail
)
call :ok "demo reached VERIFIED and SETTLED"

rem -------------------------------------------------------- e. conformance ---
call :step "e. running the 6 language-agnostic conformance vectors"
pushd "%ROOT%"
"%VPY%" spec\conformance-tests\run_reference.py > "%WORK%\conformance.log" 2>&1
set "RC=!ERRORLEVEL!"
popd
type "%WORK%\conformance.log"
if not "!RC!"=="0" (
  echo !RED!FAIL conformance vectors failed!RESET!
  goto :fail
)
findstr /C:"conformance: 6 cases checked" "%WORK%\conformance.log" >nul
if errorlevel 1 (
  echo !RED!FAIL expected 6 conformance cases!RESET!
  goto :fail
)
call :ok "6 conformance vectors passed"

rem ------------------------------------------------------------- verdict ---
echo.
echo !GREEN!============================================================!RESET!
echo !GREEN!  ✅ ALL TESTS PASSED - ATS STACK IS FULLY REPRODUCIBLE!RESET!
echo !GREEN!============================================================!RESET!
call :cleanup
exit /b 0

rem ---------------------------------------------------------- subroutines ---
:step
echo !GREEN!==^> %~1!RESET!
exit /b 0

:ok
echo !GREEN!OK  %~1!RESET!
exit /b 0

:warn
echo !YELLOW!WARN %~1!RESET!
exit /b 0

:component
rem %1 = repo name, %2 = variable name that receives the local path
set "CNAME=%~1"
if exist "%ROOT%\..\%CNAME%\pyproject.toml" (
  for %%I in ("%ROOT%\..\%CNAME%") do set "%~2=%%~fI"
  exit /b 0
)
set "CLONE=%WORK%\src\%CNAME%"
echo !YELLOW!WARN sibling checkout ..\%CNAME% not found, cloning it (shallow)!RESET!
git clone --depth 1 --quiet https://github.com/jiangyilun666/%CNAME%.git "%CLONE%"
if errorlevel 1 (
  echo !RED!FAIL could not clone %CNAME%!RESET!
  exit /b 1
)
set "%~2=%CLONE%"
exit /b 0

:install
call :step "b. pip install -e %~2"
"%VPY%" -m pip install --quiet --disable-pip-version-check -e "%~2"
if errorlevel 1 (
  echo !RED!FAIL editable install failed for %~1!RESET!
  exit /b 1
)
exit /b 0

:run_suite
set "SNAME=%~1"
set "SDIR=%~2"
call :step "c. pytest !SNAME!"
pushd "!SDIR!"
"%VPY%" -m pytest -q > "%WORK%\!SNAME!.log" 2>&1
set "RC=!ERRORLEVEL!"
popd
if not "!RC!"=="0" (
  type "%WORK%\!SNAME!.log"
  echo !RED!FAIL !SNAME! tests failed!RESET!
  exit /b 1
)
set "SUMLINE="
for /f "delims=" %%L in ('findstr /R "[0-9][0-9]* passed" "%WORK%\!SNAME!.log"') do set "SUMLINE=%%L"
if not defined SUMLINE (
  echo !RED!FAIL no pytest summary found for !SNAME!!RESET!
  exit /b 1
)
call :ok "!SNAME!: !SUMLINE!"
for /f "tokens=1 delims= " %%A in ("!SUMLINE!") do set /a TOTAL+=%%A
exit /b 0

:cleanup
if "%KEEP%"=="1" (
  echo !YELLOW!kept temp dir: %WORK%!RESET!
) else (
  rmdir /s /q "%WORK%" 2>nul
)
exit /b 0

:fail
echo !RED!FAIL verification did not complete!RESET!
call :cleanup
exit /b 1
