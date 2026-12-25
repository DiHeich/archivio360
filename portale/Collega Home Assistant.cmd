@echo off
rem Chiede il token di Home Assistant e lo conserva cifrato su questo PC. Il token non si vede mentre lo incolli.
cd /d "%~dp0"
".venv\Scripts\python.exe" pc\energia.py collega
pause
