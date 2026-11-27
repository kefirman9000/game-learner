@echo off
title Game Learner setup
rem Double-click this file to install (or update / repair) Game Learner.
rem It uses the bundled uv.exe to fetch a private copy of Python, then runs windows\install.py with it.
setlocal
set "GL_HOME=%LOCALAPPDATA%\GameLearner"
set "UV_PYTHON_INSTALL_DIR=%GL_HOME%\python"
set "UV_CACHE_DIR=%GL_HOME%\cache"
set "UV_PYTHON_PREFERENCE=only-managed"
set "UV_PYTHON_INSTALL_BIN=0"
set "UV_LINK_MODE=copy"
set "PYTHONUTF8=1"
if not exist "%~dp0windows\uv.exe" (
  echo.
  echo   uv.exe is missing from the windows folder.
  echo   Download the latest release zip from github.com/kefirman9000/game-learner/releases
  echo   and run Install Game Learner.bat from it.
  echo.
  pause
  exit /b 1
)
echo.
echo   Getting ready (the first time this downloads a private copy of Python, about 25 MB)...
"%~dp0windows\uv.exe" run --no-project --quiet --python 3.12 --with psutil "%~dp0windows\install.py" %*
if errorlevel 1 (
  if /i not "%~1"=="--unattended" pause
  exit /b 1
)
endlocal
