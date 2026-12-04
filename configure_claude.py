"""Configure Claude Desktop (and print Claude Code CLI setup) for Vibi Pro MCP."""

from __future__ import annotations

import argparse
import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parent


def default_claude_config_path() -> Path:
    appdata = os.getenv("APPDATA")
    if appdata:
        return Path(appdata) / "Claude" / "claude_desktop_config.json"
    return Path.home() / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json"


def discover_claude_config_paths() -> list[Path]:
    """Return all Claude Desktop config paths (MSIX Claude-Data, MSIX LocalCache, and classic AppData)."""
    candidates: list[Path] = []
    local_appdata = Path(os.getenv("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))

    # MSIX Claude Desktop v18+ active userData path
    claude_data_dir = local_appdata / "Claude-Data"
    if claude_data_dir.is_dir():
        for subdir in sorted(claude_data_dir.glob("claude_*")):
            if subdir.is_dir():
                candidates.append(subdir / "claude_desktop_config.json")

    # MSIX virtualized LocalCache path (only if already present)
    packages_dir = local_appdata / "Packages"
    if packages_dir.is_dir():
        for pkg in sorted(packages_dir.glob("Claude_*")):
            cfg = pkg / "LocalCache" / "Roaming" / "Claude" / "claude_desktop_config.json"
            if cfg.is_file():
                candidates.append(cfg)

    # Classic installer path
    candidates.append(default_claude_config_path())

    seen: set[Path] = set()
    unique: list[Path] = []
    for path in candidates:
        resolved = path.expanduser().resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return unique


def resolve_python_executable(project_root: Path = PROJECT_ROOT) -> Path:
    venv_python = project_root / ".venv" / "Scripts" / "python.exe"
    if venv_python.is_file():
        return venv_python
    return Path(os.sys.executable).resolve()


def resolve_api_key(explicit_key: str | None = None, project_root: Path = PROJECT_ROOT) -> str:
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()
    env_file = project_root / ".env"
    if env_file.is_file():
        values = dotenv_values(env_file)
        if values.get("VIBI_API_KEY"):
            return str(values["VIBI_API_KEY"]).strip()
    return os.getenv("VIBI_API_KEY", "").strip()


def resolve_output_dir(project_root: Path = PROJECT_ROOT) -> Path:
    raw = ""
    env_file = project_root / ".env"
    if env_file.is_file():
        values = dotenv_values(env_file)
        if values.get("VIBI_OUTPUT_DIR"):
            raw = str(values["VIBI_OUTPUT_DIR"]).strip()
    if not raw:
        raw = os.getenv("VIBI_OUTPUT_DIR", "").strip()
    if not raw:
        return (project_root / "output").resolve()
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = project_root / candidate
    return candidate.resolve()


def configure_claude_desktop(
    *,
    config_path: Path | None = None,
    api_key: str | None = None,
    project_root: Path = PROJECT_ROOT,
    server_name: str = "vibi-audio",
) -> tuple[Path, Path | None, dict[str, Any]]:
    """Merge vibi-audio into Claude Desktop's claude_desktop_config.json safely."""
    target = (config_path or default_claude_config_path()).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    backup_path: Path | None = None
    data: dict[str, Any] = {}
    if target.is_file():
        raw = target.read_text(encoding="utf-8").strip()
        if raw:
            data = json.loads(raw)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = target.with_name(f"{target.name}.bak.{timestamp}")
        shutil.copy2(target, backup_path)

    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {target}")

    mcp_servers = data.setdefault("mcpServers", {})
    if not isinstance(mcp_servers, dict):
        raise ValueError(f"Expected 'mcpServers' object in {target}")

    python_exe = resolve_python_executable(project_root)
    resolved_key = resolve_api_key(api_key, project_root)
    output_dir = resolve_output_dir(project_root)
    env_block: dict[str, str] = {
        "VIBI_API_KEY": resolved_key or "YOUR_VIBI_API_KEY",
        "VIBI_OUTPUT_DIR": str(output_dir),
        "PYTHONPATH": str(project_root.resolve()),
    }

    mcp_servers[server_name] = {
        "command": str(python_exe),
        "args": ["-m", "vibi_mcp.server"],
        "cwd": str(project_root.resolve()),
        "env": env_block,
    }

    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return target, backup_path, mcp_servers[server_name]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Register Vibi Pro MCP server in Claude Desktop")
    parser.add_argument("--config-path", type=Path, default=None, help="Override config JSON path")
    parser.add_argument("--api-key", default=None, help="Explicit Vibi Pro API key")
    args = parser.parse_args(argv)

    targets = [args.config_path] if args.config_path else discover_claude_config_paths()
    last_entry: dict[str, Any] | None = None
    for cfg_path in targets:
        target, backup, entry = configure_claude_desktop(
            config_path=cfg_path,
            api_key=args.api_key,
        )
        last_entry = entry
        print(f"Updated Claude Desktop config: {target}")
        if backup:
            print(f"Backup created: {backup}")

    if last_entry and last_entry["env"]["VIBI_API_KEY"] == "YOUR_VIBI_API_KEY":
        print("WARNING: VIBI_API_KEY was not found in .env; update it before using Claude.")

    if last_entry:
        python_exe = last_entry["command"]
        api_key_val = last_entry["env"]["VIBI_API_KEY"]
        output_val = last_entry["env"]["VIBI_OUTPUT_DIR"]
        pythonpath_val = last_entry["env"]["PYTHONPATH"]
        print("\nFor Claude Code CLI, you can also run:")
        print(
            f'claude mcp add -s user vibi-audio -e VIBI_API_KEY={api_key_val} '
            f'-e VIBI_OUTPUT_DIR={output_val} -e PYTHONPATH={pythonpath_val} '
            f'-- "{python_exe}" -m vibi_mcp.server'
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
