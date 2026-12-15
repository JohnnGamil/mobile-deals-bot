@echo off
rem Starts the price bot with the environment in .\venv (created on first run)
cd /d "%~dp0"
if not exist venv\Scripts\python.exe (
  python -m venv venv
  venv\Scripts\pip install -r requirements.txt
)
venv\Scripts\python -m pricebot
pause
