# Deploying Vibi Pro Audio MCP Server on Another PC

This guide explains everything you need to copy, configure, modify, and run to set up the **Vibi Pro Audio MCP Server** (`vibi-audio`) on a new computer.

---

## 1. Prerequisites on the New PC

1. **Python 3.10+** (tested on Python 3.13)
   - During Windows installation, check **"Add Python to PATH"**.
   - Verify in PowerShell or Command Prompt:
     ```powershell
     python --version
     ```
2. **Claude Desktop** and/or **Claude Code CLI** installed.
3. **Internet access** (needed on first run to install Python packages and download bundled `ffmpeg` via `imageio-ffmpeg`, plus call `https://api.vibi.pro`).
4. Your **Vibi Pro API Key** (`xi-api-key`).

---

## 2. What Files to Copy (and What to Skip)

Copy the project folder (for example, to `D:\Tools\Vibi-MCP` or `C:\Users\<Name>\MCP`) with these files:

### Copy these:
- `vibi_mcp/` (`__init__.py`, `client.py`, `server.py`, `srt_utils.py`)
- `tests/` (`test_server.py`)
- `configure_claude.py`
- `install_requirements.bat`
- `connect_claude_desktop.bat`
- `start_server.bat`
- `requirements.txt`
- `pyproject.toml`
- `.env.example`
- `.gitignore`
- `README.md`
- `SETUP_ANOTHER_PC.md`
- *(Optional)* `api-docs/` (reference only; not required at runtime)

### Do NOT copy these:
- `.venv/` — Python virtual environments contain hard-coded paths to the old PC. Let the `.bat` script create a fresh `.venv` on the new PC.
- `Vibi-audio/` or `output/` — generated audio/video files.
- `__pycache__/` and `.pytest_cache/` — local cache folders.
- `.env` — avoid sharing your API key in archives/Git; create a fresh `.env` on the new PC (see Step 3).

---

## 3. Which Files Need to Be Created or Modified

**Good news:** You do **not** need to edit any `.py` or `.bat` files. Both `.bat` scripts (`%~dp0`) and `configure_claude.py` (`PROJECT_ROOT`) automatically detect whatever folder you put them in on the new PC.

The **only file you create/edit** on the new PC is **`.env`** in the project root:

1. Copy `.env.example` and rename the copy to `.env`.
2. Edit `.env` with your API key and the new PC's output folder:
   ```env
   VIBI_API_KEY=sk_your_vibi_api_key_here
   VIBI_BASE_URL=https://api.vibi.pro
   VIBI_OUTPUT_DIR=C:\Path\On\NewPC\Vibi-audio
   VIBI_BEARER_TOKEN=
   VIBI_MCP_HOST=127.0.0.1
   VIBI_MCP_PORT=8765
   ```
   - `VIBI_API_KEY`: Your Vibi Pro API key (`xi-api-key`).
   - `VIBI_OUTPUT_DIR`: Where generated `.mp3`, `.mp4`, and `.srt` files are saved by default (can be relative like `./Vibi-audio` or an absolute Windows path).
   - `VIBI_BEARER_TOKEN`: Optional; leave blank unless you want Claude to call `/v1/api-keys` or `/v1/api-keys/regenerate`.

*(Tip: If you skip creating `.env` manually, `install_requirements.bat` will prompt you for your API key and output folder on first run and create `.env` automatically.)*

---

## 4. How to Install & Start on the New PC (3 `.bat` Files)

### Step 1: Install & Verify Everything
1. Double-click **`install_requirements.bat`**.
   - Checks Python, creates `.venv`, and installs `requirements.txt`.
   - Prompts for your API key & output folder if `.env` is missing, and creates the output directory.
   - Verifies bundled `ffmpeg`, tests `VIBI_API_KEY` against Vibi Pro, and runs `pytest` self-tests.

### Step 2: Connect Claude Desktop (or Other Agents)
1. Double-click **`connect_claude_desktop.bat`**.
   - Reads `VIBI_API_KEY` and `VIBI_OUTPUT_DIR` from `.env`.
   - Automatically detects and updates Claude Desktop's `claude_desktop_config.json` (backing up the existing file first).
   - Prints the exact `stdio` command for connecting other MCP agents (Claude Code CLI, Cursor, Windsurf, etc.).
2. **Fully quit Claude Desktop** (right-click the Claude icon in the Windows system tray → **Quit**, or end `Claude.exe` in Task Manager) and reopen it.
3. Open a new chat and ask:
   > *"Check my Vibi credits and list 5 English voices."*

> **Note:** Claude Desktop automatically starts and stops the `vibi-audio` server in the background via `stdio`. You do **not** need to leave `start_server.bat` open when using Claude Desktop.

### Step 3: Start Standalone HTTP Server (Optional / Other HTTP Agents)
If you want to connect any HTTP MCP client or run the server manually:
1. Double-click **`start_server.bat`**.
2. It verifies `VIBI_API_KEY` against `https://api.vibi.pro/v1/auth/me` and starts the server at:
   ```text
   http://127.0.0.1:8765/mcp
   ```
   Press `Ctrl+C` in that terminal window to stop it.

---

### B. Connect to Claude Code CLI (Optional)
After running `connect_claude_desktop.bat`, it prints the exact command for your new PC's paths. Run it once in PowerShell:

```powershell
claude mcp add -s user vibi-audio `
  -e VIBI_API_KEY=sk_your_vibi_api_key_here `
  -e VIBI_OUTPUT_DIR=C:\Path\On\NewPC\Vibi-audio `
  -e PYTHONPATH=C:\Path\On\NewPC\MCP `
  -- "C:\Path\On\NewPC\MCP\.venv\Scripts\python.exe" -m vibi_mcp.server
```

Verify connection:
```powershell
claude mcp list
```
You should see `vibi-audio: ... - √ Connected`.

---

### C. Run as a Standalone HTTP Server (Optional)
If you want to run the MCP server manually over HTTP (for example, for HTTP MCP clients or testing):
1. Double-click **`start_server.bat`**.
2. It verifies `VIBI_API_KEY` against `https://api.vibi.pro/v1/auth/me` and prints your account name and credit balance.
3. It starts the server at:
   ```text
   http://127.0.0.1:8765/mcp
   ```
   Press `Ctrl+C` in that terminal window to stop it.

---

## 5. Where Claude Desktop Stores Its Config (Manual Reference)

`configure_claude.py` handles this automatically, but if you ever need to inspect or edit it by hand:

- **Windows (Microsoft Store / MSIX build v18+):**
  ```text
  %LOCALAPPDATA%\Claude-Data\claude_<package_id>\claude_desktop_config.json
  ```
  *(For example: `C:\Users\<Name>\AppData\Local\Claude-Data\claude_pzs8sxrjxfjjc\claude_desktop_config.json`)*
- **Windows (Classic `.exe` installer):**
  ```text
  %APPDATA%\Claude\claude_desktop_config.json
  ```
- **macOS (if deploying on Mac):**
  ```text
  ~/Library/Application Support/Claude/claude_desktop_config.json
  ```
  *(On macOS/Linux, run `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/python configure_claude.py` or add the JSON entry below with forward slashes and `.venv/bin/python`.)*

### Example `mcpServers` Entry
```json
{
  "mcpServers": {
    "vibi-audio": {
      "command": "C:\\Path\\On\\NewPC\\MCP\\.venv\\Scripts\\python.exe",
      "args": [
        "-m",
        "vibi_mcp.server"
      ],
      "cwd": "C:\\Path\\On\\NewPC\\MCP",
      "env": {
        "VIBI_API_KEY": "sk_your_vibi_api_key_here",
        "VIBI_OUTPUT_DIR": "C:\\Path\\On\\NewPC\\Vibi-audio",
        "PYTHONPATH": "C:\\Path\\On\\NewPC\\MCP"
      }
    }
  }
}
```

---

## 6. Verification & Troubleshooting

Run these commands from the project folder on the new PC:

1. **Test live Vibi Pro API key & credit balance:**
   ```powershell
   .\.venv\Scripts\python.exe -m vibi_mcp.server --check
   ```
   Expected output: `Connected to Vibi Pro as <Name> (credits: <Number>)`.

2. **Run the automated test suite (checks all 35 endpoints, SRT parser, bundled `ffmpeg`, MCP tool registration, and config merger):**
   ```powershell
   .\.venv\Scripts\pytest.exe -v
   ```
   Expected output: `6 passed`.

### Common Issues
- **Claude says "no Vibi connector" and searches the online directory:**
  - Make sure you **fully quit** Claude Desktop (system tray → Quit) after running `connect_claude_desktop.bat`.
  - Check `%LOCALAPPDATA%\Claude\logs\main.log` to confirm which config directory Claude Desktop is using (`Claude-Data\claude_*` vs `%APPDATA%\Claude`), and verify `vibi-audio` is inside `mcpServers` in that file.
- **`ModuleNotFoundError: No module named 'vibi_mcp'`:**
  - Ensure `"PYTHONPATH"` in `claude_desktop_config.json` (and in `claude mcp add`) points to the root folder containing `vibi_mcp\`. Re-running `connect_claude_desktop.bat` sets this automatically.
- **`python` is not recognized:**
  - Reinstall Python and check **"Add Python to PATH"**, or install Python from python.org.
