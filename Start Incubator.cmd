@echo off
setlocal
if not defined LOCALAPPDATA exit /b 1
set "INCUBATOR_DATA_DIR=%LOCALAPPDATA%\AgentIncubator-RC4"
set "INCUBATOR_NO_UPDATE_CHECK=1"
set "INCUBATOR_NO_PRICE_CHECK=1"
set "action=open"
if "%action%"=="open" if "%INCUBATOR_TEST_NO_BROWSER%"=="1" set "action=start"
echo Incubator 1.0.0 RC4
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -File "%~dp0app\office.ps1" %action% -Port 8774
if errorlevel 1 (
  echo See READ ME FIRST.txt for help. Please send a redacted error message.
  if not "%INCUBATOR_TEST_NO_BROWSER%"=="1" pause
  exit /b 1
)
