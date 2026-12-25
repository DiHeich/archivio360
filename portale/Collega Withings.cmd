@echo off
rem Collega bilancia, termometro e sensore del sonno Withings, in sola lettura. I codici vanno in Gestione credenziali di Windows.
cd /d "%~dp0"
".venv\Scripts\python.exe" pc\withings.py collega
pause
