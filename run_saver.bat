@echo off
REM Inicia SAVER con icono en la bandeja (sin ventana de consola).
REM Uso:  run_saver.bat [pasivos1|pasivos2|lidar]     (la PC se pregunta una vez y se recuerda)
REM Si algo falla, usar run_saver_debug.bat para ver los errores en la consola.
cd /d "%~dp0"
if "%~1"=="" (
  start "" pythonw saver_app.py
) else (
  start "" pythonw saver_app.py --pc %1
)
