@echo off
setlocal
cd /d "%~dp0"
set "PY=python"
where python >nul 2>nul || set "PY=py"
where %PY% >nul 2>nul
if errorlevel 1 (
  echo No encuentro Python. Instala Python desde python.org y vuelve a abrir este archivo.
  pause
  exit /b 1
)
%PY% -c "import flask, flask_login" >nul 2>nul
if errorlevel 1 (
  echo Preparando el programa por primera vez...
  %PY% -m pip install -r requirements.txt
  if errorlevel 1 (
    echo No se pudo preparar. Revisa tu conexion a internet y vuelve a intentarlo.
    pause
    exit /b 1
  )
)
%PY% app.py --abrir
if errorlevel 1 echo El programa se cerro con un error. Lee el mensaje de arriba.
pause
