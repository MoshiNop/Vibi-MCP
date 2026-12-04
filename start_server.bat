@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ==================================================
echo   Vibi Pro Audio MCP Server - One-Click Launcher
echo ==================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Creating Python virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo ERROR: Python was not found or failed to create .venv.
        pause
        exit /b 1
    )
    echo [2/4] Installing dependencies...
    ".venv\Scripts\pip.exe" install -r requirements.txt
    if errorlevel 1 (
        echo ERROR: Failed to install requirements.
        pause
        exit /b 1
    )
) else (
    echo [1/4] Virtual environment ready.
)

if not exist ".env" (
    echo [2/4] First-time setup: .env not found.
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
    echo [2/4] Configuration ^(.env^) found.
)

echo [3/4] Verifying Vibi Pro API connection...
".venv\Scripts\python.exe" -m vibi_mcp.server --check
if errorlevel 1 (
    echo.
    echo WARNING: API check failed. Check VIBI_API_KEY in .env before generating audio.
    echo.
)

echo [4/4] Starting MCP Server ^(streamable-http^)...
echo.
echo   MCP Endpoint : http://127.0.0.1:8765/mcp
echo   Press Ctrl+C to stop the server.
echo.
".venv\Scripts\python.exe" -m vibi_mcp.server --transport streamable-http --host 127.0.0.1 --port 8765
pause
