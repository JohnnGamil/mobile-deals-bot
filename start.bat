@echo off
rem Starts the price bot with the ready-made environment in C:\venvs\pricebot
cd /d "%~dp0"
if not exist C:\venvs\pricebot\Scripts\python.exe (
  python -m venv C:\venvs\pricebot
  C:\venvs\pricebot\Scripts\pip install -r requirements.txt
)
C:\venvs\pricebot\Scripts\python -m pricebot
pause
