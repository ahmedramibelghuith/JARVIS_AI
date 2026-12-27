@echo off
rem pushd also works when this folder is inside WSL, unlike cd.
pushd "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%LOCALAPPDATA%\Jarvis\venv\Scripts\python.exe"
"%PY%" -m jarvis %*
popd
pause
