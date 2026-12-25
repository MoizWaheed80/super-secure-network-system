@echo off
cd /d "%~dp0"
where node >nul 2>nul
if errorlevel 1 (
  echo Node.js is needed. Install the LTS version from https://nodejs.org and start this again.
  start https://nodejs.org
  pause
  exit /b 1
)
if not exist node_modules\playwright-core call npm install --no-audit --no-fund
node src\main.js
pause
