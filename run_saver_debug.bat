@echo off
REM Igual que run_saver.bat pero con consola, para ver errores de arranque.
cd /d "%~dp0"
if "%~1"=="" (
  python saver_app.py --show
) else (
  python saver_app.py --pc %1 --show
)
pause
