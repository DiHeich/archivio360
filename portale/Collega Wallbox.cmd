@echo off
rem Chiede e-mail e password della Wallbox e le mette in Gestione credenziali di Windows. La password non si vede mentre la scrivi.
cd /d "%~dp0"
".venv\Scripts\python.exe" pc\wallbox.py collega
pause
