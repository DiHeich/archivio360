@echo off
rem Cerca i contatori Shelly, chiede la password e la mette in Gestione credenziali di Windows. La password non si vede mentre la scrivi.
cd /d "%~dp0"
".venv\Scripts\python.exe" pc\shelly.py collega
pause
