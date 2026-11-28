@echo off
setlocal
cd /d "%~dp0"
title CDR / IPDR Analysis Tool
echo ==========================================================
echo   CDR / IPDR Analysis Tool - Windows starter
echo ==========================================================
echo.

rem ---- 1. Check that Python and Node.js are installed --------------------
python --version >nul 2>nul
if errorlevel 1 goto :nopython
call npm --version >nul 2>nul
if errorlevel 1 goto :nonode

rem ---- 2. Python packages (only slow the first time) ---------------------
cd backend
if exist .venv\Scripts\python.exe goto :venvok
echo [1/4] Creating Python environment...
python -m venv .venv
if errorlevel 1 goto :fail
:venvok
echo [2/4] Installing Python packages - first run can take 3-5 minutes...
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto :fail

rem ---- 3. Build the web interface ----------------------------------------
cd ..\frontend
if exist node_modules goto :nodeok
echo [3/4] Installing web packages - first run can take 2-3 minutes...
call npm install
if errorlevel 1 goto :fail
:nodeok
echo [3/4] Building the web interface...
call npm run build
if errorlevel 1 goto :fail

rem ---- 4. Start the server and open the browser --------------------------
cd ..\backend
echo.
echo ==========================================================
echo   [4/4] Starting... the browser will open automatically.
echo   If it does not, open:  http://localhost:8000
echo   Keep this window open while using the app.
echo   To stop the app: press Ctrl+C in this window.
echo ==========================================================
echo.
start "" cmd /c "timeout /t 5 /nobreak >nul & start http://localhost:8000"
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
echo.
echo The server has stopped.
pause
exit /b 0

:nopython
echo [ERROR] Python was not found.
echo Install Python 3.12 from https://www.python.org/downloads/
echo IMPORTANT: on the first installer screen tick "Add python.exe to PATH".
echo Then close this window and double-click start.bat again.
pause
exit /b 1

:nonode
echo [ERROR] Node.js was not found.
echo Install the LTS version from https://nodejs.org/
echo Then close this window and double-click start.bat again.
pause
exit /b 1

:fail
echo.
echo [ERROR] A step failed - see the messages above.
echo Check your internet connection and run start.bat again.
pause
exit /b 1
