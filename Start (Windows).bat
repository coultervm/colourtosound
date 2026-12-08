@echo off
setlocal
title Colour to Sound
cd /d "%~dp0"

echo.
echo   Colour to Sound
echo   ----------------
echo   Folder: %CD%
echo.

if not exist colour_to_sound.py (
  echo   colour_to_sound.py is missing from this folder.
  echo   Keep this file next to colour_to_sound.py and run it again.
  echo.
  pause
  exit /b 1
)

REM --- find Python -----------------------------------------------------------
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY ( python --version >nul 2>nul && set "PY=python" )
if not defined PY (
  echo   Python was not found on this computer.
  echo.
  echo   Install it from https://www.python.org/downloads/
  echo   IMPORTANT: tick "Add python.exe to PATH" on the first setup screen.
  echo   Then close this window and run this file again.
  echo.
  pause
  exit /b 1
)
for /f "delims=" %%v in ('%PY% --version 2^>^&1') do echo   Found %%v

REM --- environment, built once ----------------------------------------------
if not exist .venv (
  echo.
  echo   First run: setting up, this takes a minute ...
  %PY% -m venv .venv
  if errorlevel 1 goto setupfail
  echo   Installing packages ...
  .venv\Scripts\python -m pip install --quiet --upgrade pip
  .venv\Scripts\python -m pip install --quiet numpy scipy opencv-python sounddevice
  if errorlevel 1 goto setupfail
  echo   Done.
)

REM --- go ----------------------------------------------------------------
echo.
echo   Starting. Press Ctrl-C here to stop, or close this window.
echo.
.venv\Scripts\python colour_to_sound.py live --preview --flip
echo.
echo   Stopped.
pause
exit /b 0

:setupfail
echo.
echo   Setting up failed. If it mentions "ssl" or "network", check your connection.
echo   If it mentions "Microsoft Visual C++", install the Build Tools from
echo   https://visualstudio.microsoft.com/visual-cpp-build-tools/ and try again.
echo.
pause
exit /b 1
