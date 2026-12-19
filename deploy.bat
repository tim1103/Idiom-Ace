@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 goto nopython
python -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3,10) else 1)"
if errorlevel 1 goto badpython
python -m pip install --user -r requirements-windows.txt
if errorlevel 1 goto piperror
if not exist "data" mkdir data
if not exist "logs" mkdir logs
echo.
echo Dependencies installed. Run start.bat to start the server.
echo Default URL: http://127.0.0.1:8792/battle/
echo.
pause
exit /b 0
:nopython
echo.
echo Python 3.10+ was not found. Install Python from python.org and tick "Add to PATH".
echo Then run deploy.bat again.
echo.
pause
exit /b 1
:badpython
echo.
echo Python 3.10+ is required. Current version:
python --version
echo.
pause
exit /b 1
:piperror
echo.
echo pip install failed. Check your network or pip permissions.
echo.
pause
exit /b 1
