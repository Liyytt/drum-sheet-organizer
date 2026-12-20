@echo off
setlocal
cd /d "%~dp0"
title Drum Sheet Organizer

set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY (
  where py >nul 2>nul && set "PY=py -3"
)
if not defined PY (
  echo [ERROR] Python 3.10+ was not found.
  echo Please install Python from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH", then run this file again.
  pause
  exit /b 1
)

%PY% -c "import sys; sys.path.insert(0,'vendor'); import yt_dlp, imageio_ffmpeg" >nul 2>nul
if errorlevel 1 (
  echo [INFO] First run: installing local dependencies into vendor\ ...
  %PY% -m pip install --disable-pip-version-check --target vendor yt-dlp imageio-ffmpeg
  if errorlevel 1 (
    echo [ERROR] Dependency install failed. Check your network and run this file again.
    pause
    exit /b 1
  )
)

%PY% server.py
if errorlevel 1 pause
