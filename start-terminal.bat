@echo off
rem Windows terminal version: double-click
cd /d "%~dp0"
where py >nul 2>nul || (echo Python is missing. Install it with: winget install Python.Python.3.12 & pause & exit /b 1)
if not exist .venv py -3 -m venv .venv
.venv\Scripts\pip install -q -U -r requirements.txt
.venv\Scripts\python -m platypod %*
pause
