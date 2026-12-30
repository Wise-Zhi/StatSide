@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Only pass a known desktop option. Never forward arbitrary module or server arguments.
set "option=--choose"
if not "%~2"=="" goto usage
if "%~1"=="" goto run
for %%F in (--choose --editor --terminal --register --unregister --self-test --version --ready --style-editor --undo) do if "%~1"=="%%F" (
    set "option=%%F"
    goto run
)
:usage
echo Open SPSS and run STATSIDE. Choose 1 for the Syntax Editor or 2 for the terminal. >&2
exit /b 2

:run
rem Short path: Windows cannot load libraries from paths over 260 characters. Not in TEMP: Windows cleans it up.
if not defined UV_PROJECT_ENVIRONMENT set "UV_PROJECT_ENVIRONMENT=%USERPROFILE%\.statside\venv"
cd /d "%~dp0" || exit /b 1
where uv >nul 2>nul || (echo uv not found. Install it from https://docs.astral.sh/uv/ & pause & exit /b 1)
uv run --locked --python 3.12 statside %option%
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
