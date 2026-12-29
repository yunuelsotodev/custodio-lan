@echo off
setlocal EnableExtensions
title custodio-lan uninstaller

rem Program folder to remove. The app passes it when launching a TEMP copy.
if not defined CUSTODIO_UNINSTALL_ROOT set "CUSTODIO_UNINSTALL_ROOT=%~dp0"
if "%CUSTODIO_UNINSTALL_ROOT:~-1%"=="\" set "CUSTODIO_UNINSTALL_ROOT=%CUSTODIO_UNINSTALL_ROOT:~0,-1%"

rem If this script is running from inside the program folder, build a TEMP copy
rem with the program folder written into it and launch that copy elevated.
rem (Elevation does not preserve modified environment variables.)
if defined CUSTODIO_UNINSTALL_TEMP goto :elevation_check
if not exist "%~dp0custodio-lan.pyw" goto :elevation_check
set "TMP_SCRIPT=%TEMP%\custodio-lan-uninstall-%RANDOM%%RANDOM%.cmd"
(
    echo @echo off
    echo setlocal EnableExtensions
    echo set "CUSTODIO_UNINSTALL_ROOT=%~dp0"
    echo set "CUSTODIO_UNINSTALL_TEMP=1"
) > "%TMP_SCRIPT%"
if errorlevel 1 goto :copy_error
type "%~f0" >> "%TMP_SCRIPT%"
if errorlevel 1 goto :copy_error
start "" /min powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%TMP_SCRIPT%' -Verb RunAs"
exit /b 0

:copy_error
echo ERROR: Could not prepare the uninstaller in TEMP.
pause
exit /b 1

:elevation_check
net session >nul 2>&1
if not errorlevel 1 goto :do_uninstall
echo Requesting administrator permissions...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs -Wait"
if not errorlevel 1 goto :after_elevation_ok
echo Uninstall was canceled or could not be elevated.
pause
:after_elevation_ok
if defined CUSTODIO_UNINSTALL_TEMP goto :selfdelete
exit /b 1

:do_uninstall
set "APP_DIR=%CUSTODIO_UNINSTALL_ROOT%"
if not defined APP_DIR goto :bad_root
if not exist "%APP_DIR%\custodio-lan.pyw" goto :bad_root
if not exist "%APP_DIR%\src\custodio_lan\__init__.py" goto :bad_root
goto :valid_root

:bad_root
echo ERROR: Program folder not recognized: "%APP_DIR%"
pause
if defined CUSTODIO_UNINSTALL_TEMP goto :selfdelete
exit /b 1

:valid_root
echo.
echo Removing custodio-lan...
echo   Program folder: %APP_DIR%
echo   Preserved data:  %LOCALAPPDATA%\custodio-lan
echo   NAS backups are never touched.
echo.
if not defined CUSTODIO_UNINSTALL_PID goto :cleanup_integration
echo Waiting for custodio-lan to close...
powershell -NoProfile -Command "try { Wait-Process -Id %CUSTODIO_UNINSTALL_PID% -Timeout 30 -ErrorAction SilentlyContinue } catch {}" >nul 2>&1

:cleanup_integration
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "custodio-lan" /f >nul 2>&1
netsh advfirewall firewall delete rule name="custodio-lan" >nul 2>&1
if exist "%USERPROFILE%\Desktop\custodio-lan.lnk" del /f /q "%USERPROFILE%\Desktop\custodio-lan.lnk" >nul 2>&1
if exist "%PUBLIC%\Desktop\custodio-lan.lnk" del /f /q "%PUBLIC%\Desktop\custodio-lan.lnk" >nul 2>&1
if exist "%APPDATA%\Microsoft\Windows\Start Menu\Programs\custodio-lan.lnk" del /f /q "%APPDATA%\Microsoft\Windows\Start Menu\Programs\custodio-lan.lnk" >nul 2>&1

cd /d "%TEMP%"
ping -n 2 127.0.0.1 >nul
rmdir /s /q "%APP_DIR%" >nul 2>&1
if not exist "%APP_DIR%" goto :removed
ping -n 3 127.0.0.1 >nul
rmdir /s /q "%APP_DIR%" >nul 2>&1
if not exist "%APP_DIR%" goto :removed
echo.
echo WARNING: The program folder could not be removed completely:
echo   %APP_DIR%
echo Close any program using it and remove the folder manually.
pause
if defined CUSTODIO_UNINSTALL_TEMP goto :selfdelete
exit /b 1

:removed
echo.
echo custodio-lan was uninstalled.
echo Preserved:
echo   %LOCALAPPDATA%\custodio-lan   ^(settings, history, logs^)
echo   All backups stored on the NAS
echo.
if defined CUSTODIO_UNINSTALL_TEMP goto :selfdelete
pause
exit /b 0

:selfdelete
(goto) 2>nul & del /f /q "%~f0" >nul 2>&1
