@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title custodio-lan installer

echo ============================================
echo   custodio-lan installer
echo ============================================
echo.

set "IS_ADMIN=0"
net session >nul 2>&1
if not errorlevel 1 set "IS_ADMIN=1"
if "%IS_ADMIN%"=="0" (
    echo NOTE: This window is not elevated.
    echo       The Windows Firewall rule will be skipped.
    echo       For the complete setup, right-click this file and choose "Run as administrator".
    echo.
)

set "VENV_PY=.venv\Scripts\python.exe"
set "VENV_PYW=.venv\Scripts\pythonw.exe"
set "PY_RUNTIME=%CD%\.python-runtime"
set "PY_RUNTIME_EXE=%PY_RUNTIME%\python.exe"
set "PY_CHECK=import sys, tkinter; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"

rem 1) Existing working virtual environment: use it directly.
if not exist "%VENV_PY%" goto :no_venv
"%VENV_PY%" -c "%PY_CHECK%" >nul 2>&1
if not errorlevel 1 goto :install_dependencies
echo ERROR: The existing .venv folder is not working with Python 3.11 or newer.
echo Remove the .venv folder and run this installer again.
pause
exit /b 1

:no_venv
rem 2) Private Python runtime previously installed by this installer.
if not exist "%PY_RUNTIME_EXE%" goto :find_system_python
"%PY_RUNTIME_EXE%" -c "%PY_CHECK%" >nul 2>&1
if errorlevel 1 goto :find_system_python
set "PYTHON_EXE=%PY_RUNTIME_EXE%"
goto :create_venv

:find_system_python
rem 3) Python 3.11+ with Tkinter already installed on this PC.
set "PY_EXE="
where py >nul 2>&1
if errorlevel 1 goto :try_python_on_path
for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do set "PY_EXE=%%P"
if not defined PY_EXE goto :try_python_on_path
"%PY_EXE%" -c "%PY_CHECK%" >nul 2>&1
if not errorlevel 1 goto :use_system_python
set "PY_EXE="

:try_python_on_path
where python >nul 2>&1
if errorlevel 1 goto :install_python
for /f "delims=" %%P in ('python -c "import sys; print(sys.executable)" 2^>nul') do set "PY_EXE=%%P"
if not defined PY_EXE goto :install_python
"%PY_EXE%" -c "%PY_CHECK%" >nul 2>&1
if not errorlevel 1 goto :use_system_python
set "PY_EXE="
goto :install_python

:use_system_python
if not exist "%PY_EXE%" goto :install_python
set "PYTHON_EXE=%PY_EXE%"
echo Using existing Python: %PYTHON_EXE%
goto :create_venv

:install_python
rem 4) No usable Python: download and install an official runtime inside the project.
echo Python 3.11 or newer was not found on this PC.
echo Downloading Python 3.14.11 automatically from python.org...
set "PY_URL=https://www.python.org/ftp/python/3.14.11/python-3.14.11-amd64.exe"
set "PY_SHA256=6151191bc5710e215e92edd214056313415330105e563c8028b78054539dabae"
set "PY_SETUP=%TEMP%\custodio-lan-python-3.14.11-amd64.exe"
powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; $ProgressPreference = 'SilentlyContinue'; try { Invoke-WebRequest -Uri '%PY_URL%' -OutFile '%PY_SETUP%' -UseBasicParsing } catch { exit 2 }; if ((Get-FileHash -Algorithm SHA256 -LiteralPath '%PY_SETUP%').Hash.ToLowerInvariant() -ne '%PY_SHA256%') { exit 3 }"
if errorlevel 3 goto :python_hash_error
if errorlevel 1 goto :python_download_error
echo Installing Python 3.14.11 into .python-runtime ...
"%PY_SETUP%" /quiet InstallAllUsers=0 TargetDir="%PY_RUNTIME%" Include_launcher=0 Include_pip=1 Include_tcltk=1 Include_test=0 Include_doc=0 Include_dev=0 Shortcuts=0 AssociateFiles=0 PrependPath=0
if errorlevel 1 goto :python_install_error
if not exist "%PY_RUNTIME_EXE%" goto :python_install_error
set "PYTHON_EXE=%PY_RUNTIME_EXE%"

:create_venv
echo Creating virtual environment in .venv ...
"%PYTHON_EXE%" -m venv .venv
if errorlevel 1 goto :venv_error
if not exist "%VENV_PY%" goto :venv_error

:install_dependencies
echo Installing dependencies ^(pystray, Pillow, six^) ...
"%VENV_PY%" -m pip install --disable-pip-version-check pystray==0.19.5 Pillow==13.0.0 six==1.17.0
if errorlevel 1 goto :dependencies_error

if "%IS_ADMIN%"=="1" goto :firewall
goto :done_setup

:firewall
netsh advfirewall firewall show rule name="custodio-lan" >nul 2>&1
if not errorlevel 1 (
    echo Windows Firewall rule "custodio-lan" already exists.
    goto :done_setup
)
netsh advfirewall firewall add rule name="custodio-lan" dir=in action=allow program="%~dp0.venv\Scripts\pythonw.exe" profile=private enable=yes >nul
if errorlevel 1 (
    echo WARNING: The Windows Firewall rule could not be added.
    echo          Allow Python/pythonw when Windows asks on first launch.
) else (
    echo Windows Firewall rule "custodio-lan" added for private networks.
)

:done_setup
echo.
echo Installation finished.
if /I "%~1"=="/nolaunch" (
    echo Skipping application launch ^(/nolaunch^).
    exit /b 0
)
echo Starting custodio-lan in the system tray...
start "" "%VENV_PYW%" "%~dp0custodio-lan.pyw"
exit /b 0

:python_download_error
echo.
echo ERROR: Could not download Python automatically. Check your Internet connection
echo        and run this installer again as administrator.
pause
exit /b 1

:python_hash_error
echo.
echo ERROR: The downloaded Python installer failed the SHA-256 verification.
echo        For security, installation was stopped. Run the installer again.
pause
exit /b 1

:python_install_error
echo.
echo ERROR: Python could not be installed automatically.
echo        Try running this installer as administrator again.
pause
exit /b 1

:venv_error
echo.
echo ERROR: Could not create the virtual environment .venv.
pause
exit /b 1

:dependencies_error
echo.
echo ERROR: Dependency installation failed. Check your Internet connection and try again.
pause
exit /b 1
