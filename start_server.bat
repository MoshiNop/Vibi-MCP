@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ==================================================
echo   Vibi Pro Audio MCP Server - Start HTTP Server
echo ==================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    call "%~dp0install_requirements.bat" --no-pause
    if errorlevel 1 (
        pause
        exit /b 1
    )
) else if not exist ".env" (
    call "%~dp0install_requirements.bat" --no-pause
    if errorlevel 1 (
        pause
        exit /b 1
    )
)

echo Verifying Vibi Pro API connection...
".venv\Scripts\python.exe" -m vibi_mcp.server --check
if errorlevel 1 (
    echo.
    echo WARNING: API check failed. Check VIBI_API_KEY in .env before generating audio.
    echo.
)

echo Starting MCP Server ^(streamable-http^)...
echo.
echo   MCP Endpoint : http://127.0.0.1:8765/mcp
echo   Any MCP-compatible agent can connect to this URL.
echo   Press Ctrl+C to stop the server.
echo.
".venv\Scripts\python.exe" -m vibi_mcp.server --transport streamable-http --host 127.0.0.1 --port 8765
pause
