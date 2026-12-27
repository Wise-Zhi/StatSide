@echo off
setlocal
rem Short path: Windows cannot load libraries from paths over 260 characters. Not in TEMP: Windows cleans it up.
if not defined UV_PROJECT_ENVIRONMENT set "UV_PROJECT_ENVIRONMENT=%USERPROFILE%\.statside\venv"
cd /d "%~dp0"
where uv >nul 2>nul || (echo uv not found. Install it from https://docs.astral.sh/uv/ & pause & exit /b 1)
if "%STATSIDE_SIDEBAR%"=="1" goto sidebar
for %%F in (--browser --no-open --port --target --env-key) do if /i "%~1"=="%%F" goto sidebar
uv run --locked --python 3.12 statside %*
goto done
:sidebar
uv run --locked --python 3.12 --extra sidebar python -m statside.app %*
:done
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
