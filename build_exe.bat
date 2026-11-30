@echo off
REM Compila SAVER con Nuitka (carpeta "build\saver_app.dist" con SAVER.exe adentro) y, si Inno Setup 6 esta instalado,
REM genera el instalador "installer\SAVER_setup_<version>.exe".
REM Requisitos: Python 3.8 del MISMO tipo (32 o 64 bits) que las PC de destino, con internet la primera vez
REM (Nuitka descarga el compilador MinGW64). Compilar en una PC con Windows 10/11, no en la Windows 7.
REM Para el instalador: Inno Setup 6 (gratis) https://jrsoftware.org/isdl.php
cd /d "%~dp0"
REM Python que se usa para compilar: tiene que ser 3.8 (el ultimo que corre en Windows 7) CON tkinter.
REM Usar el instalador clasico de python.org (python-3.8.10-amd64.exe, o el de 32 bits si las PC de destino lo son):
REM el Python 3.8 que instala "py install 3.8" no trae tkinter y no sirve.
set "PY="
if exist "%LOCALAPPDATA%\Programs\Python\Python38\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python38\python.exe"
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python38-32\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python38-32\python.exe"
if not defined PY if exist "%ProgramFiles%\Python38\python.exe" set "PY=%ProgramFiles%\Python38\python.exe"
if not defined PY if exist "%ProgramFiles(x86)%\Python38-32\python.exe" set "PY=%ProgramFiles(x86)%\Python38-32\python.exe"
if not defined PY set "PY=python3.8"
"%PY%" -c "import sys; sys.exit(0 if sys.version_info[:2]==(3,8) else 1)" 2>nul
if errorlevel 1 (
  echo *** No se encontro Python 3.8. Instalar python-3.8.10-amd64.exe desde
  echo     https://www.python.org/downloads/release/python-3810/
  pause
  exit /b 1
)
"%PY%" -c "import tkinter" 2>nul
if errorlevel 1 goto :error_tk
"%PY%" --version
REM Borrar compilaciones anteriores para no mezclar versiones de Python
if exist build rmdir /s /q build
REM Dependencias de Python: pip, las del programa (requirements.txt) y las de compilacion (Nuitka)
echo.
echo Instalando dependencias de Python...
"%PY%" -m ensurepip --upgrade >nul 2>&1
"%PY%" -m pip install --upgrade pip
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 goto :error_deps
"%PY%" -m pip install --upgrade nuitka ordered-set zstandard
if errorlevel 1 goto :error_deps
echo.
echo Compilando...
"%PY%" -m nuitka --standalone --enable-plugin=tk-inter --windows-console-mode=disable ^
  --include-module=licel --include-module=ups_monitor --include-module=settings_ui --output-filename=SAVER.exe --output-dir=build ^
  --assume-yes-for-downloads --company-name=SAVERNET --product-name="SAVER Nodo PILAR" ^
  --product-version=1.5.0 --file-version=1.5.0 ^
  --windows-icon-from-ico=icons\saver.ico --include-data-dir=icons=icons saver_app.py
if errorlevel 1 (
  echo.
  echo *** La compilacion fallo. Copia el mensaje de arriba.
  pause
  exit /b 1
)
echo.
echo Listo: build\saver_app.dist\SAVER.exe

"%PY%" make_pcs_inc.py
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if "%ISCC%"=="" (
  echo.
  echo No se encontro Inno Setup 6: no se genero el instalador.
  echo Instalarlo desde https://jrsoftware.org/isdl.php y volver a ejecutar este archivo.
  pause
  exit /b 0
)
"%ISCC%" installer.iss
if errorlevel 1 (
  echo.
  echo *** Fallo la generacion del instalador. Copia el mensaje de arriba.
  pause
  exit /b 1
)
echo.
echo Instalador listo: installer\SAVER_setup_1.5.0.exe
pause
exit /b 0

:error_deps
echo.
echo *** No se pudieron instalar las dependencias de Python. Revisar la conexion a internet y el mensaje de arriba.
pause
exit /b 1

:error_tk
echo.
echo *** El Python 3.8 encontrado no tiene tkinter:
echo     "%PY%"
echo     Instalar python-3.8.10-amd64.exe desde https://www.python.org/downloads/release/python-3810/
echo     ^(dejar marcada la opcion "tcl/tk and IDLE"^).
pause
exit /b 1
