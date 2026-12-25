@echo off
rem Chiede e-mail e password di mySES e le mette in Gestione credenziali di Windows. La password non si vede mentre la scrivi.
cd /d "%~dp0"
".venv\Scripts\python.exe" pc\myses.py collega
pause
