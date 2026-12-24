@echo off
cd /d "%~dp0"
echo Creando/actualizando entorno virtual de PU_LAB (.venv)...
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 (
        echo No se pudo crear el venv. Verifica que Python 3.12 este instalado y en PATH.
        pause
        exit /b 1
    )
)
echo Instalando dependencias desde requirements.txt...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo No se pudieron instalar las dependencias. Revisa la conexion o requirements.txt.
    pause
    exit /b 1
)
echo.
echo [OK] Venv listo: %~dp0.venv
echo Usa iniciar_laboratorio.bat, apu_headless.bat o lain_headless.bat
pause
