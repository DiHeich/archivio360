@echo off
rem Accende il portale e il programma che gli sta accanto, poi apre la pagina. Si puo' lanciare quante volte si vuole.
cd /d "%~dp0"
docker info >nul 2>&1 || (start "" "C:\Program Files\Docker\Docker\Docker Desktop.exe" & echo Aspetto Docker...)
:attesa
docker info >nul 2>&1 || (timeout /t 3 /nobreak >nul & goto attesa)
docker compose -f deploy\compose.yml up -d
start "" ".venv\Scripts\pythonw.exe" pc\servizio.py
if not "%1"=="silenzioso" start "" http://portale.localhost:8411
