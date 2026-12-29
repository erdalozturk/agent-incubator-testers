@echo off
setlocal EnableExtensions DisableDelayedExpansion
echo Incubator 1.0.0 RC5 r2
if not defined LOCALAPPDATA goto failed
set "action="
if "%~1"=="open" set "action=open"
if "%~1"=="stop" set "action=stop"
if not defined action goto failed
if "%action%"=="open" if "%INCUBATOR_TEST_NO_BROWSER%"=="1" set "action=start"
set "app=%~dp0..\app"
set "INCUBATOR_DATA_DIR=%LOCALAPPDATA%\AgentIncubator-RC4"
set "INCUBATOR_NO_UPDATE_CHECK=1"
set "INCUBATOR_NO_PRICE_CHECK=1"
set "NoDefaultCurrentDirectoryInExePath=1"
set "sys=%SystemRoot%\System32"

rem Use installed tools first. Ignore the Microsoft Store placeholder aliases.
set "pyarg="
for %%P in (python.exe) do set "exe=%%~$PATH:P"
if /i "%exe%"=="%LOCALAPPDATA%\Microsoft\WindowsApps\python.exe" set "exe="
call :usable
if not errorlevel 1 goto launch
for %%P in (python3.exe) do set "exe=%%~$PATH:P"
if /i "%exe%"=="%LOCALAPPDATA%\Microsoft\WindowsApps\python3.exe" set "exe="
call :usable
if not errorlevel 1 goto launch
for %%P in (py.exe) do set "exe=%%~$PATH:P"
if /i "%exe%"=="%LOCALAPPDATA%\Microsoft\WindowsApps\py.exe" set "exe="
set "pyarg=-3"
call :usable
if not errorlevel 1 goto launch
set "pyarg="

rem Share the exact private runtime cache and download pins used by RC4.
set "arch=%PROCESSOR_ARCHITECTURE%"
if defined PROCESSOR_ARCHITEW6432 set "arch=%PROCESSOR_ARCHITEW6432%"
set "target="
if /i "%arch%"=="AMD64" set "target=win-x64"
if /i "%arch%"=="ARM64" set "target=win-arm64"
if not defined target goto failed
set "digest="
set "url="
for /f "usebackq tokens=1-4" %%A in ("%app%\runtimes.lock") do (
  if "%%A"=="python" if "%%B"=="%target%" (
    set "digest=%%C"
    set "url=%%D"
  )
)
if not defined digest goto failed
if not defined url goto failed
if not "%url:~0,71%"=="https://github.com/astral-sh/python-build-standalone/releases/download/" goto failed
if "%digest:~63,1%"=="" goto failed
if not "%digest:~64%"=="" goto failed
set digest | "%sys%\findstr.exe" /i /r /x "digest=[0-9a-f][0-9a-f]*" >nul
if errorlevel 1 goto failed
if not defined INCUBATOR_TOOLS_DIR set "INCUBATOR_TOOLS_DIR=%LOCALAPPDATA%\AgentIncubatorTools"
set "tools=%INCUBATOR_TOOLS_DIR%"
if not "%tools:~1,2%"==":\" goto failed
set "name=python-%digest:~0,16%"
set "exe=%tools%\%name%\python\python.exe"
call :usable
if not errorlevel 1 goto launch
if "%action%"=="stop" (
  echo No Python runtime found. Start Incubator first.
  goto failed
)
if exist "%tools%\%name%" (
  echo The cached Python runtime is incomplete. Please report this problem.
  goto failed
)
echo Preparing Python for first use...
set "work=%tools%\.setup-%RANDOM%-%RANDOM%-%RANDOM%"
mkdir "%work%" || goto failed
"%sys%\curl.exe" -q --proto "=https" --proto-redir "=https" --fail --silent --show-error --location --connect-timeout 20 --max-time 360 --retry 2 --output "%work%\python.tar.gz" "%url%"
if errorlevel 1 goto failed
"%sys%\certutil.exe" -hashfile "%work%\python.tar.gz" SHA256 > "%work%\sha256.txt"
if errorlevel 1 goto failed
"%sys%\findstr.exe" /i /l /x /c:"%digest%" "%work%\sha256.txt" >nul
if errorlevel 1 (
  echo Python checksum mismatch. Discarding the download.
  del /q "%work%\sha256.txt" "%work%\python.tar.gz"
  goto failed
)
"%sys%\tar.exe" -xzf "%work%\python.tar.gz" -C "%work%"
if errorlevel 1 goto failed
del /q "%work%\sha256.txt" "%work%\python.tar.gz"
set "exe=%work%\python\python.exe"
call :usable
if errorlevel 1 goto failed
ren "%work%" "%name%"
set "exe=%tools%\%name%\python\python.exe"
call :usable
if errorlevel 1 goto failed

:launch
"%exe%" %pyarg% -B "%app%\launch.py" %action% --port 8774
if errorlevel 1 goto failed
exit /b 0

:usable
if not defined exe exit /b 1
if not exist "%exe%" exit /b 1
"%exe%" %pyarg% -I -B -c "import sqlite3, ssl, sys; sys.exit(sys.version_info < (3,11))" >nul 2>&1
exit /b %errorlevel%

:failed
echo Please include the error above in your report and hide any private details.
if not "%INCUBATOR_TEST_NO_BROWSER%"=="1" pause
exit /b 1
