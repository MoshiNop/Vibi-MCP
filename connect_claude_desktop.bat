@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ========================================================
echo   Vibi Pro Audio MCP - Connect to Claude Desktop
echo ========================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating Python virtual environment and installing dependencies...
    python -m venv .venv
    if errorlevel 1 (
        echo ERROR: Python was not found or failed to create .venv.
        pause
        exit /b 1
    )
    ".venv\Scripts\pip.exe" install -r requirements.txt
    if errorlevel 1 (
        echo ERROR: Failed to install requirements.
        pause
        exit /b 1
    )
) else (
    echo [1/3] Virtual environment ready.
)

if not exist ".env" (
    echo [2/3] First-time setup: .env not found.
    set /p VIBI_KEY="Enter your Vibi Pro API key (xi-api-key): "
    if "!VIBI_KEY!"=="" (
        echo ERROR: API key cannot be empty.
        pause
        exit /b 1
    )
    (
        echo VIBI_API_KEY=!VIBI_KEY!
        echo VIBI_BASE_URL=https://api.vibi.pro
        echo VIBI_OUTPUT_DIR=./output
        echo VIBI_BEARER_TOKEN=
        echo VIBI_MCP_HOST=127.0.0.1
        echo VIBI_MCP_PORT=8765
    ) > .env
    echo Saved .env file.
) else (
    echo [2/3] Configuration ^(.env^) found.
)

echo [3/3] Registering vibi-audio in Claude Desktop config...
".venv\Scripts\python.exe" configure_claude.py
if errorlevel 1 (
    echo ERROR: Failed to update Claude Desktop configuration.
    pause
    exit /b 1
)

echo.
echo Done! Please restart Claude Desktop to load the Vibi Audio tools.
echo.
pause
