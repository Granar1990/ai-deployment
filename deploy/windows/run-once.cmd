@echo off
rem Runs a single analysis cycle right now (does not wait for idle) and exits.
cd /d "%~dp0\..\.."
.venv\Scripts\python.exe -m alto_portfolio.service --config config\settings.json --once --ignore-idle
pause
