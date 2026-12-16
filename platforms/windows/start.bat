@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  set "FISH_PY=.venv\Scripts\python.exe"
) else if exist "runtime\python\python.exe" (
  set "FISH_PY=runtime\python\python.exe"
) else (
  set "FISH_PY=py -3.12"
)
if exist "data\cloud-update\transaction.json" (
  %FISH_PY% -B data\cloud-update\cloud_install.py recover "%CD%"
  if errorlevel 1 exit /b 1
)
%FISH_PY% -X utf8 -m app.run
