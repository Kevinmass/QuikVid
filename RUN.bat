@echo off
title QuikVid Launcher
chcp 65001 >nul

:: ---------------------------------------------------------------
:: QuikVid — Single-Click Launcher
:: ---------------------------------------------------------------
:: This script starts the full QuikVid ecosystem:
::   1. ComfyUI Portable backend (headless, low-VRAM mode)
::   2. Python API bridge (main.py)
::   3. Web UI (default browser)
::
:: VRAM constraints (RTX 4050 6GB):
::   --lowvram       Aggressive memory paging to prevent OOM
::   --fp8_e4m3fn    FP8 weight compression to fit 6GB VRAM
:: ---------------------------------------------------------------

setlocal enabledelayedexpansion

cd /d "%~dp0"

:: -----------------------------------------------------------------
:: Path Configuration — ComfyUI Portable
:: -----------------------------------------------------------------
set "COMFY_DIR=C:\ComfyUI_windows_portable"
set "COMFY_PYTHON=%COMFY_DIR%\python_embeded\python.exe"
set "COMFY_ENGINE=%COMFY_DIR%\ComfyUI\main.py"
set "COMFY_SOURCE=%COMFY_DIR%\ComfyUI"

:: Ports
set "COMFY_PORT=8188"
set "FLASK_PORT=5000"

:: -----------------------------------------------------------------
echo ============================================================
echo  QuikVid — Arranque del Ecosistema
echo ============================================================
echo.

:: Validate paths
if not exist "%COMFY_PYTHON%" (
    echo [ERROR] No se encontro python.exe en:
    echo   %COMFY_PYTHON%
    echo.
    echo  Verifica que la carpeta ComfyUI Portable este en:
    echo    C:\ComfyUI_windows_portable\
    pause
    exit /b 1
)

if not exist "%COMFY_ENGINE%" (
    echo [ERROR] No se encontro main.py de ComfyUI en:
    echo   %COMFY_ENGINE%
    pause
    exit /b 1
)

:: -----------------------------------------------------------------
:: Step 0: Ensure Flask is installed for the API bridge
:: -----------------------------------------------------------------
echo  Verificando dependencias del bridge...
"%COMFY_PYTHON%" -c "import flask" 2>nul
if errorlevel 1 (
    echo  Instalando flask y flask-cors...
    "%COMFY_PYTHON%" -m pip install flask flask-cors requests
)

:: -----------------------------------------------------------------
:: Step 1: Start ComfyUI backend
:: -----------------------------------------------------------------
echo.
echo  Iniciando ComfyUI Portable (headless, 6GB VRAM)...
echo  Python:    %COMFY_PYTHON%
echo  Engine:    %COMFY_ENGINE%
echo.

:: Set PYTHONPATH so ComfyUI can find its own modules (e.g. 'import comfy')
set "PYTHONPATH=%COMFY_SOURCE%"

start "ComfyUI Backend" /min "%COMFY_PYTHON%" "%COMFY_ENGINE%" ^
    --lowvram ^
    --fp8_e4m3fn ^
    --listen 127.0.0.1 ^
    --port %COMFY_PORT%

:: Wait for ComfyUI to initialize
echo  Esperando 10 segundos para que ComfyUI se inicie...
timeout /t 10 /nobreak >nul

:: -----------------------------------------------------------------
:: Step 2: Start Python API bridge
:: -----------------------------------------------------------------
echo.
echo  Iniciando el puente API (main.py)...

start "QuikVid API Bridge" /min "%COMFY_PYTHON%" "main.py"

timeout /t 3 /nobreak >nul

:: -----------------------------------------------------------------
:: Step 3: Open Web UI in default browser
:: -----------------------------------------------------------------
echo.
echo  Abriendo la interfaz web...
start "" "http://127.0.0.1:%FLASK_PORT%"

:: -----------------------------------------------------------------
echo.
echo ============================================================
echo  QuikVid esta en funcionamiento.
echo.
echo  Interfaz web : http://127.0.0.1:%FLASK_PORT%
echo  ComfyUI API  : http://127.0.0.1:%COMFY_PORT%
echo.
echo  Presiona cualquier tecla para cerrar todos los servicios...
echo ============================================================
pause >nul

:: -----------------------------------------------------------------
:: Cleanup
:: -----------------------------------------------------------------
echo.
echo  Deteniendo servicios...
taskkill /f /fi "WINDOWTITLE eq ComfyUI Backend" >nul 2>&1
taskkill /f /fi "WINDOWTITLE eq QuikVid API Bridge" >nul 2>&1
echo  Servicios detenidos.

echo.
echo  Hecho. Presiona una tecla para salir.
pause >nul