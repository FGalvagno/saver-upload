@echo off
REM Compila SAVER con Nuitka (carpeta "build\saver_app.dist" con SAVER.exe adentro).
REM Requisitos: Python 3.8 del MISMO tipo (32 o 64 bits) que las PC de destino, con internet la primera vez
REM (Nuitka descarga el compilador MinGW64). Compilar en una PC con Windows 10/11, no en la Windows 7.
cd /d "%~dp0"
python -m pip install --upgrade nuitka ordered-set zstandard
python -m nuitka --standalone --enable-plugin=tk-inter --windows-console-mode=disable ^
  --include-module=licel --include-module=settings_ui --output-filename=SAVER.exe --output-dir=build ^
  --assume-yes-for-downloads --company-name=SAVERNET --product-name="SAVER Nodo PILAR" ^
  --product-version=1.4.0 --file-version=1.4.0 ^
  --windows-icon-from-ico=icons\saver.ico --include-data-dir=icons=icons saver_app.py
if errorlevel 1 (
  echo.
  echo *** La compilacion fallo. Copia el mensaje de arriba.
  pause
  exit /b 1
)
echo.
echo Listo: build\saver_app.dist\SAVER.exe
echo Copiar la carpeta build\saver_app.dist completa a la PC de destino, junto con config_*.json y SAVER.exe --config ...
pause
