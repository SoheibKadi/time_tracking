@echo off
setlocal enabledelayedexpansion
:: Install the desktop agent dependencies into a local virtual environment.
cd /d "%~dp0"

echo Installing Time Tracker Agent...
echo.

:: ── Find a Python 3.11+ interpreter ──────────────────────────────────────────
set PYTHON_EXE=
set PYVER=

:: 1. Try system python
where python >nul 2>&1
if !errorlevel! equ 0 call :try_python python

:: 2. Fall back to common Anaconda / Miniconda locations
if not defined PYTHON_EXE call :try_python "%USERPROFILE%\anaconda3\python.exe"
if not defined PYTHON_EXE call :try_python "%USERPROFILE%\miniconda3\python.exe"
if not defined PYTHON_EXE call :try_python "C:\ProgramData\anaconda3\python.exe"
if not defined PYTHON_EXE call :try_python "C:\ProgramData\miniconda3\python.exe"
if not defined PYTHON_EXE call :try_python "%LOCALAPPDATA%\anaconda3\python.exe"
if not defined PYTHON_EXE call :try_python "%LOCALAPPDATA%\miniconda3\python.exe"

if not defined PYTHON_EXE (
    echo ERROR: Python 3.11+ is required but was not found.
    echo.
    echo Checked: system PATH, Anaconda, and Miniconda in common locations.
    echo Install Python 3.11+ from https://www.python.org/downloads/ and try again.
    pause & exit /b 1
)

echo Using Python %PYVER% from %PYTHON_EXE%
echo.

:: ── Remove stale venv created by an incompatible Python ───────────────────────
if exist .venv\Scripts\python.exe (
    set STALE=0
    call :try_venv_check
    if !STALE! equ 1 (
        echo Removing stale venv...
        rmdir /s /q .venv
    )
)

:: ── Create venv and install ───────────────────────────────────────────────────
%PYTHON_EXE% -m venv .venv
if %errorlevel% neq 0 (
    echo ERROR: Failed to create virtual environment.
    pause & exit /b 1
)

call .venv\Scripts\activate.bat
python -m pip install --upgrade pip -q
pip install -r requirements.txt -q

echo.
echo Done! Agent installed in .venv\
echo.
echo Next steps:
echo   1. Copy agent.env.example to agent.env
echo   2. Edit agent.env  --  set SERVER_URL and CONTRACT_ID
echo   3. Run run.bat
echo.
pause
exit /b 0

:: ── Subroutine: set PYTHON_EXE if %1 is Python 3.11+ ─────────────────────────
:try_python
set _PY=%~1
if /i not "%_PY%"=="python" if not exist "%_PY%" exit /b
for /f "tokens=2" %%v in ('%_PY% --version 2^>^&1') do set _VER=%%v
for /f "tokens=1,2 delims=." %%a in ("%_VER%") do (set _MAJ=%%a & set _MIN=%%b)
if %_MAJ% geq 3 if %_MIN% geq 11 (
    set PYTHON_EXE=%_PY%
    set PYVER=%_VER%
)
exit /b

:: ── Subroutine: mark STALE=1 if .venv python is below 3.11 ───────────────────
:try_venv_check
for /f "tokens=2" %%v in ('.venv\Scripts\python.exe --version 2^>^&1') do set _VVER=%%v
for /f "tokens=1,2 delims=." %%a in ("%_VVER%") do (set _VMAJ=%%a & set _VMIN=%%b)
if %_VMAJ% lss 3 set STALE=1
if %_VMAJ% equ 3 if %_VMIN% lss 11 set STALE=1
exit /b
