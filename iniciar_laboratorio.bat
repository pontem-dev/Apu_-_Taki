@echo off
title PONTEM - Laboratorio de Costos
cd /d "%~dp0"
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
echo Iniciando PONTEM Laboratorio (Apu / Tako / Lain)...
echo.
"%PY%" -m streamlit run apps\laboratorio_app.py
if errorlevel 1 (
    echo.
    echo No se pudo iniciar la aplicacion. Ejecuta crear_venv.bat si falta el entorno.
    pause
)
