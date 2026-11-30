@echo off
REM Ejecuta una pasada del recolector (sin interfaz). Normalmente no hace falta: usar SAVER.exe / run_saver.bat.
REM Uso:  run_collector.bat pasivos1     (o pasivos2 / lidar)
REM Configurar antes el token: setx INFLUX_TOKEN "tu_token" (luego reiniciar la sesión)
cd /d "%~dp0"
if "%~1"=="" (
  echo Falta el nombre de la PC. Ejemplo: run_collector.bat pasivos1
  exit /b 2
)
python collector.py --config config.json --pc %1 --once
