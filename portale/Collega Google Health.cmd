@echo off
rem Collega Fitbit e orologi Google, in sola lettura. I codici vanno in Gestione credenziali di Windows.
cd /d "%~dp0"
".venv\Scripts\python.exe" pc\google_salute.py collega
pause
