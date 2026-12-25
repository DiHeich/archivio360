@echo off
rem Chiede l'indirizzo e la chiave del cloud Shelly e li mette in Gestione credenziali di Windows. La chiave non si vede mentre la incolli.
cd /d "%~dp0"
".venv\Scripts\python.exe" pc\shelly.py cloud
pause
