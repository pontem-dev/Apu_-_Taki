@echo off
title PONTEM - Laboratorio de Costos
cd /d "%~dp0"
echo Iniciando PONTEM Laboratorio (Apu / Tako / Lain)...
echo.
python -m streamlit run apps\laboratorio_app.py
if errorlevel 1 (
    echo.
    echo No se pudo iniciar la aplicacion. Verifica que Python y Streamlit esten instalados.
    pause
)
