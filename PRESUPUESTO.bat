@echo off
title Presupuesto contra real
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo No se encontro Python. Instale Python 3.13 y vuelva a intentarlo.
) else (
  python comparar_presupuesto.py %*
)
echo.
pause
