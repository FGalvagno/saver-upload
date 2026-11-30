@echo off
REM Compila SAVER con Nuitka (carpeta "build\saver_app.dist" con SAVER.exe adentro).
REM Requisitos: Python 3.8 del MISMO tipo (32 o 64 bits) que las PC de destino, con internet la primera vez
REM (Nuitka descarga el compilador MinGW64). Compilar en una PC con Windows 10/11, no en la Windows 7.
cd /d "%~dp0"
REM Python que se usa para compilar: tiene que ser 3.8 (el ultimo que corre en Windows 7).
REM Se instala con: py install 3.8   (o py install 3.8-32 si las PC de destino son de 32 bits)
set PY=python3.8
%PY% -c "import sys; sys.exit(0 if sys.version_info[:2]==(3,8) else 1)" 2>nul
if errorlevel 1 (
  echo *** No se encontro Python 3.8 ^(%PY%^). Instalarlo con: py install 3.8
  pause
  exit /b 1
)
%PY% --version
REM Borrar compilaciones anteriores para no mezclar versiones de Python
if exist build rmdir /s /q build
%PY% -m pip install --upgrade nuitka ordered-set zstandard
%PY% -m nuitka --standalone --enable-plugin=tk-inter --windows-console-mode=disable ^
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
