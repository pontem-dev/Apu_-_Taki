@echo off
python "%~dp0src\lain_headless.py" %*
exit /b %ERRORLEVEL%
