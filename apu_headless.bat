@echo off
python "%~dp0src\apu_headless.py" %*
exit /b %ERRORLEVEL%
