@echo off
setlocal
cd /d "%~dp0"
if errorlevel 1 (
    echo Error: Cannot enter the Multi-Run Apps directory. 1>&2
    exit /b 1
)

rem Prefer the existing project environment. Passing multi.py directly to
rem "uv run" treats it as a standalone script, which can lack psutil/PyQt6.
set "PROJECT_PYTHON=%~dp0.venv\Scripts\python.exe"
if exist "%PROJECT_PYTHON%" goto run_venv

where uv >nul 2>nul
if errorlevel 1 (
    echo Error: .venv is missing and uv is not installed or is not in PATH. 1>&2
    exit /b 1
)
rem On a fresh checkout, resolve and create the project environment first.
uv run python multi.py %*
exit /b %ERRORLEVEL%

:run_venv
"%PROJECT_PYTHON%" "%~dp0multi.py" %*
exit /b %ERRORLEVEL%
