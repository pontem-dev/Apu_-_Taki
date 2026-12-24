@echo off
title PONTEM - Laboratorio de Costos
cd /d "%~dp0"
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"

rem Si el laboratorio ya esta respondiendo en 8501, solo abrir el navegador
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -Uri 'http://localhost:8501/_stcore/health' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }"
if not errorlevel 1 (
    echo El laboratorio ya esta en ejecucion en http://localhost:8501
    start "" "http://localhost:8501"
    exit /b 0
)

echo Iniciando PONTEM Laboratorio (Apu / Tako / Lain)...
echo.
echo Se abrira el navegador automaticamente. Si no abre, entra a http://localhost:8501
"%PY%" -m streamlit run apps\laboratorio_app.py --server.headless false
if errorlevel 1 (
    echo.
    echo No se pudo iniciar la aplicacion. Ejecuta crear_venv.bat si falta el entorno.
    pause
)
