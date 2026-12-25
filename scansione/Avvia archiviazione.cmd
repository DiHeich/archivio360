@echo off
chcp 65001 >nul
title Archiviazione documenti
cd /d "%~dp0"
".venv\Scripts\python.exe" archivia.py sorveglia
pause
