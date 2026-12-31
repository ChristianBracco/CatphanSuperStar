@echo off
setlocal
title Catphan QC Analyzer
cd /d "%~dp0"
set "PYTHONUTF8=1"
python "%~dp0run_server.py" %*
if errorlevel 1 pause
