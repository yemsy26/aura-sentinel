@echo off
setlocal EnableExtensions
chcp 65001 >nul
color 0B
title Aura Sentinel
echo =======================================================
echo          AURA SENTINEL - INICIO
echo =======================================================
cd /d "%~dp0"
set "PATH=%USERPROFILE%\.cargo\bin;%PATH%"

echo.
echo Comprobando el cerebro (Basalt :8088, Bionic :1235, LM Studio :1234) ...
set "CEREBRO="
curl -s -o nul http://127.0.0.1:8088/v1/models && set "CEREBRO=Basalt"
if not defined CEREBRO curl -s -o nul http://127.0.0.1:1235/api/v1/models && set "CEREBRO=Bionic"
if not defined CEREBRO curl -s -o nul http://127.0.0.1:1234/api/v1/models && set "CEREBRO=LM Studio"
if defined CEREBRO (
    echo [OK] %CEREBRO% disponible.
) else (
    echo [INFO] Ningun cerebro encendido todavia. Con Basalt, Aura lo enciende sola al abrirse y la primera vez te lleva
    echo        a Configuracion - Cerebro para instalarlo. Con Bionic o LM Studio, abrelo y activa su servidor local.
)

echo.
echo Comprobando las dependencias de la interfaz...
rem Siempre: si package.json cambio (p. ej. al actualizar desde GitHub) faltarian paquetes. Sin cambios tarda 1-2 s.
call npm install --no-audit --no-fund --loglevel=error
if errorlevel 1 goto :error

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\preparar-inicio.ps1"
if errorlevel 1 goto :fin

echo.
echo Compilando e iniciando la interfaz de Tauri (la primera vez tarda unos minutos)...
call npm run tauri dev
goto :fin

:error
echo.
echo [ERROR] No se pudieron instalar las dependencias (npm install).

:fin
pause
