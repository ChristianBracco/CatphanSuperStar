@echo off
title Catphan QC Analyzer
echo ============================================================
echo   Catphan QC Analyzer — Launcher
echo ============================================================
echo.
echo   Backend API:  http://localhost:8700
echo   Frontend:     http://localhost:8701
echo.
echo   Attendi l'avvio del server...
echo ============================================================
echo.

:: Avvia il server Python in background
start /B "" python "%~dp0run_server.py"

:: Attendi che il backend sia pronto (max 10 secondi)
set ATTEMPTS=0
:wait_loop
timeout /t 1 /nobreak >nul
set /a ATTEMPTS+=1
curl -s http://localhost:8701 >nul 2>&1
if %errorlevel%==0 goto :server_ready
if %ATTEMPTS% GEQ 10 goto :server_ready
goto :wait_loop

:server_ready
echo.
echo   Server avviato! Apertura browser...
echo.

:: Apri Edge sul frontend
start msedge http://localhost:8701

echo.
echo   Premi un tasto per terminare il server...
pause >nul

:: Termina i processi Python associati
taskkill /F /FI "WINDOWTITLE eq Catphan QC Analyzer" >nul 2>&1
taskkill /F /IM python.exe /FI "WINDOWTITLE eq Catphan*" >nul 2>&1
