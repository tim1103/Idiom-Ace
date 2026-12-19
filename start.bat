@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 goto nopython
if exist "%~dp0.packages" set "PYTHONPATH=%~dp0.packages;%PYTHONPATH%"
if not defined HOST set "HOST=0.0.0.0"
if not defined PORT set "PORT=8792"
if not defined BASE_PATH set "BASE_PATH=/battle/"
echo Starting Hanzi Battle ...
echo Open http://127.0.0.1:%PORT%%BASE_PATH% on this PC.
echo Students on LAN: http://YOUR-PC-IP:%PORT%%BASE_PATH%
echo Windows uses threading mode; use Linux for 1000 users.
echo Press Ctrl+C to stop.
python run.py
echo.
echo Server stopped.
pause
exit /b 0
:nopython
echo.
echo Python 3.10+ was not found. Run deploy.bat or install Python.
echo.
pause
exit /b 1
