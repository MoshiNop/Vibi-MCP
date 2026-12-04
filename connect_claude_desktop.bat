@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ========================================================
echo   Vibi Pro Audio MCP - Connect to Claude Desktop
echo ========================================================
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

echo Registering vibi-audio in Claude Desktop config...
".venv\Scripts\python.exe" configure_claude.py
if errorlevel 1 (
    echo ERROR: Failed to update Claude Desktop configuration.
    pause
    exit /b 1
)

echo.
echo ========================================================
echo   Claude Desktop connected!
echo   1. Fully quit Claude Desktop ^(system tray -^> Quit^) and reopen it.
echo   2. Other agents ^(Claude Code CLI, Cursor, Windsurf, etc.^):
echo      - Use the stdio command printed above, OR
echo      - Run start_server.bat and connect to http://127.0.0.1:8765/mcp
echo ========================================================
echo.
pause
