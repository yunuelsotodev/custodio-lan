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

set "PY_CMD="
where py >nul 2>&1
if not errorlevel 1 set "PY_CMD=py -3"
if not defined PY_CMD (
    where python >nul 2>&1
    if not errorlevel 1 set "PY_CMD=python"
)
if not defined PY_CMD (
    echo ERROR: Python 3.11 or newer was not found.
    echo Install Python from https://www.python.org/downloads/ and run this installer again.
    pause
    exit /b 1
)
%PY_CMD% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python 3.11 or newer is required.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment in .venv ...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo ERROR: Could not create the virtual environment.
        pause
        exit /b 1
    )
)

set "VENV_PY=.venv\Scripts\python.exe"
set "VENV_PYW=.venv\Scripts\pythonw.exe"

echo Installing dependencies ^(pystray, Pillow, six^) ...
"%VENV_PY%" -m pip install --disable-pip-version-check pystray==0.19.5 Pillow==13.0.0 six==1.17.0
if errorlevel 1 (
    echo ERROR: Dependency installation failed. Check your Internet connection and try again.
    pause
    exit /b 1
)

if "%IS_ADMIN%"=="1" (
    netsh advfirewall firewall show rule name="custodio-lan" >nul 2>&1
    if errorlevel 1 (
        netsh advfirewall firewall add rule name="custodio-lan" dir=in action=allow program="%~dp0.venv\Scripts\pythonw.exe" profile=private enable=yes >nul
        if errorlevel 1 (
            echo WARNING: The Windows Firewall rule could not be added.
            echo          Allow Python/pythonw when Windows asks on first launch.
        ) else (
            echo Windows Firewall rule "custodio-lan" added for private networks.
        )
    ) else (
        echo Windows Firewall rule "custodio-lan" already exists.
    )
)

echo.
echo Installation finished.
if /I "%~1"=="/nolaunch" (
    echo Skipping application launch ^(/nolaunch^).
    exit /b 0
)
echo Starting custodio-lan in the system tray...
start "" "%VENV_PYW%" "%~dp0custodio-lan.pyw"
exit /b 0
