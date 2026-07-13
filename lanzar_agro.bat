@echo off
rem ============================================================
rem  lanzar_agro.bat - abre la GUI del ms-agro-toolkit
rem
rem  GOTCHAS conocidos (aprendidos en la GUI del pipeline LiDAR):
rem   1) conda.bat es un BATCH: hay que invocarlo con CALL. Sin CALL, el
rem      control NO vuelve a este script y la GUI nunca se lanza.
rem   2) NO poner comillas alrededor del comando completo:
rem         call "%CONDA_BAT%" activate %ENVNAME%     <-- BIEN
rem         call "%CONDA_BAT% activate %ENVNAME%"     <-- ROMPE
rem      Las comillas van solo en la RUTA del .bat (puede tener espacios).
rem   3) 2>nul silencia el ruido de where/findstr cuando no encuentran nada;
rem      dentro de un FOR hay que escapar el redirector: 2^>nul
rem   4) Si el env NO existe, conda "activa" base sin fallar y la GUI arranca
rem      sin rasterio, muriendo con un ImportError incomprensible. Por eso
rem      aqui se VERIFICA que el env exista y, si no, se aborta con mensaje.
rem      NUNCA caer a base.
rem ============================================================
setlocal enabledelayedexpansion
cd /d "%~dp0"

rem -- nombre del env: unica fuente = environment.yml (linea "name: xxx")
set "ENVNAME="
for /f "tokens=2 delims=: " %%a in ('findstr /b /c:"name:" environment.yml 2^>nul') do (
    if not defined ENVNAME set "ENVNAME=%%a"
)
if not defined ENVNAME (
    echo [ERROR] No pude leer el nombre del env desde environment.yml
    echo         Se esperaba una linea:  name: ms-agro-toolkit
    pause
    exit /b 1
)

rem -- localizar conda.bat (condabin) en las rutas habituales, luego en el PATH
set "CONDA_BAT="
for %%p in (
    "%USERPROFILE%\miniconda3\condabin\conda.bat"
    "%USERPROFILE%\anaconda3\condabin\conda.bat"
    "%LOCALAPPDATA%\miniconda3\condabin\conda.bat"
    "%LOCALAPPDATA%\Continuum\miniconda3\condabin\conda.bat"
    "%ProgramData%\miniconda3\condabin\conda.bat"
    "%ProgramData%\Anaconda3\condabin\conda.bat"
) do (
    if not defined CONDA_BAT if exist %%p set "CONDA_BAT=%%~p"
)
if not defined CONDA_BAT (
    for /f "delims=" %%c in ('where conda.bat 2^>nul') do (
        if not defined CONDA_BAT set "CONDA_BAT=%%c"
    )
)
if not defined CONDA_BAT (
    echo [ERROR] No encontre conda en este equipo.
    echo         Instala Miniconda o agrega conda al PATH.
    pause
    exit /b 1
)

rem -- el env DEBE existir: si no, abortar (ver gotcha 4)
call "%CONDA_BAT%" env list | findstr /b /c:"%ENVNAME% " >nul 2>nul
if errorlevel 1 (
    echo.
    echo [ERROR] El entorno conda "%ENVNAME%" no existe.
    echo.
    echo   Crealo una sola vez con:
    echo       conda env create -f environment.yml
    echo.
    echo   Luego vuelve a ejecutar este lanzador.
    echo   ^(No se usa el entorno "base" a proposito: no tiene rasterio.^)
    echo.
    pause
    exit /b 1
)

call "%CONDA_BAT%" activate %ENVNAME%
if errorlevel 1 (
    echo [ERROR] Fallo al activar el entorno "%ENVNAME%".
    pause
    exit /b 1
)

python agro_gui.py
if errorlevel 1 (
    echo.
    echo [ERROR] La GUI termino con error ^(ver mensajes arriba^).
    pause
    exit /b 1
)
