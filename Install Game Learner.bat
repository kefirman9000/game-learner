@echo off
title Game Learner setup
rem Double-click this file to install (or update / repair) Game Learner.
rem It fetches the official, signed Python from python.org's NuGet package into Game Learner's
rem own folder, then runs windows\install.py with it (using the bundled uv.exe for packages).
setlocal
set "GL_HOME=%LOCALAPPDATA%\GameLearner"
set "GL_PY_VERSION=3.12.10"
set "GL_PYDIR=%GL_HOME%\python312"
set "GL_PY=%GL_PYDIR%\python.exe"
set "UV=%~dp0windows\uv.exe"
set "UV_CACHE_DIR=%GL_HOME%\cache"
set "UV_PYTHON_DOWNLOADS=never"
set "UV_LINK_MODE=copy"
set "PYTHONUTF8=1"
if not exist "%UV%" (
  echo.
  echo   uv.exe is missing from the windows folder.
  echo   Download the latest release zip from github.com/kefirman9000/game-learner/releases
  echo   and run Install Game Learner.bat from it.
  goto failed
)
if not exist "%GL_HOME%" mkdir "%GL_HOME%"

rem ---- Python: reuse it if it works, otherwise (re)download it
if exist "%GL_PY%" "%GL_PY%" -c "import sys, venv, ensurepip" >nul 2>&1 && goto havepython
echo.
echo   Getting ready: downloading Python %GL_PY_VERSION% from python.org (about 15 MB)...
if exist "%GL_PYDIR%" rmdir /s /q "%GL_PYDIR%"
if exist "%GL_HOME%\python-tmp" rmdir /s /q "%GL_HOME%\python-tmp"
mkdir "%GL_HOME%\python-tmp"
curl.exe -L --fail --silent --show-error -o "%GL_HOME%\python-tmp\python.zip" "https://www.nuget.org/api/v2/package/python/%GL_PY_VERSION%"
if errorlevel 1 (
  echo.
  echo   Couldn't download Python. Check your internet connection and run setup again.
  goto failed
)
tar.exe -xf "%GL_HOME%\python-tmp\python.zip" -C "%GL_HOME%\python-tmp" tools
if errorlevel 1 (
  echo.
  echo   Couldn't unpack Python.
  goto failed
)
move "%GL_HOME%\python-tmp\tools" "%GL_PYDIR%" >nul
rmdir /s /q "%GL_HOME%\python-tmp"
"%GL_PY%" -c "import sys, venv, ensurepip" >nul 2>&1
if errorlevel 1 (
  echo.
  echo   Python was downloaded but won't run: %GL_PY%
  echo   If your antivirus just quarantined python.exe, restore it there ^(it's the official,
  echo   signed python.org build^), then run setup again.
  goto failed
)
:havepython
rem the uv-managed Python used by setup 1.2.0/1.2.1 isn't needed any more
if exist "%GL_HOME%\python" rmdir /s /q "%GL_HOME%\python"

"%UV%" run --no-project --quiet --python "%GL_PY%" --with psutil "%~dp0windows\install.py" %*
if errorlevel 1 goto failed
endlocal
exit /b 0

:failed
echo.
if /i not "%~1"=="--unattended" pause
exit /b 1
