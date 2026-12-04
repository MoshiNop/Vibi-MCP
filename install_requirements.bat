@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

set "NO_PAUSE=0"
if /i "%~1"=="--no-pause" set "NO_PAUSE=1"

echo ========================================================
echo   Vibi Pro Audio MCP - Install ^& Verify Requirements
echo ========================================================
echo.

echo [1/6] Checking Python installation...
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python was not found on PATH.
    echo Please install Python 3.10+ and check "Add Python to PATH".
    if "!NO_PAUSE!"=="0" pause
    exit /b 1
)
for /f "delims=" %%V in ('python --version') do echo       Found %%V

echo [2/6] Checking virtual environment ^(.venv^)...
if not exist ".venv\Scripts\python.exe" (
    echo       Creating .venv...
    python -m venv .venv
    if errorlevel 1 (
        echo ERROR: Failed to create virtual environment.
        if "!NO_PAUSE!"=="0" pause
        exit /b 1
    )
) else (
    echo       .venv already exists.
)

echo [3/6] Installing / verifying Python packages...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo ERROR: Failed to install dependencies from requirements.txt.
    if "!NO_PAUSE!"=="0" pause
    exit /b 1
)

echo [4/6] Checking .env configuration and output directory...
if not exist ".env" (
    echo       .env not found. Starting first-time setup:
    set /p VIBI_KEY="       Enter your Vibi Pro API key (xi-api-key): "
    if "!VIBI_KEY!"=="" (
        echo ERROR: API key cannot be empty.
        if "!NO_PAUSE!"=="0" pause
        exit /b 1
    )
    set "DEFAULT_OUT=%CD%\Vibi-audio"
    set /p USER_OUT="       Output folder [!DEFAULT_OUT!]: "
    if "!USER_OUT!"=="" set "USER_OUT=!DEFAULT_OUT!"
    (
        echo VIBI_API_KEY=!VIBI_KEY!
        echo VIBI_BASE_URL=https://api.vibi.pro
        echo VIBI_OUTPUT_DIR=!USER_OUT!
        echo VIBI_BEARER_TOKEN=
        echo VIBI_MCP_HOST=127.0.0.1
        echo VIBI_MCP_PORT=8765
    ) > .env
    echo       Saved .env file.
) else (
    echo       .env already exists.
)

".venv\Scripts\python.exe" -c "from configure_claude import resolve_output_dir; d = resolve_output_dir(); d.mkdir(parents=True, exist_ok=True); print('      Output directory ready:', d)"
if errorlevel 1 (
    echo ERROR: Failed to prepare output directory.
    if "!NO_PAUSE!"=="0" pause
    exit /b 1
)

echo [5/6] Verifying ffmpeg and Vibi Pro API connection...
".venv\Scripts\python.exe" -c "from vibi_mcp.srt_utils import get_ffmpeg_exe; print('      ffmpeg ready:', get_ffmpeg_exe())"
if errorlevel 1 (
    echo ERROR: ffmpeg binary check failed.
    if "!NO_PAUSE!"=="0" pause
    exit /b 1
)

".venv\Scripts\python.exe" -m vibi_mcp.server --check
if errorlevel 1 (
    echo.
    echo WARNING: Vibi API check failed. Verify VIBI_API_KEY in .env.
    echo.
)

echo [6/6] Running MCP server self-tests...
".venv\Scripts\pytest.exe" -q
if errorlevel 1 (
    echo ERROR: One or more tests failed.
    if "!NO_PAUSE!"=="0" pause
    exit /b 1
)

echo.
echo ========================================================
echo   All requirements verified and ready!
echo   Next:
echo     - Run connect_claude_desktop.bat for Claude Desktop
echo     - Run start_server.bat for HTTP MCP ^(other agents^)
echo ========================================================
echo.
if "!NO_PAUSE!"=="0" pause
exit /b 0
