"""Command-line runner for every Vibi MCP tool, without an MCP client.

The MCP server (``vibi_mcp.server``) stays the main way to use Vibi from the
Claude desktop app. This module calls the *same* tool functions directly, so any
environment that can run Python (for example Claude's cloud workspace, a CI job
or another PC) gets identical behaviour with no MCP connection and no laptop
left running.

Usage::

    python -m vibi_mcp.cli list
    python -m vibi_mcp.cli describe srt_to_speech
    python -m vibi_mcp.cli check
    python -m vibi_mcp.cli srt_to_speech --set voice_id=VOICE --set language_code=bn \\
        --set srt_file_path=lesson.srt --output-dir ./out
    python -m vibi_mcp.cli text_to_speech --json '{"voice_id": "VOICE", "text": "Hello", "language_code": "en"}'
    python -m vibi_mcp.cli create_dialogue --json-file dialogue_args.json

The API key is read from the ``VIBI_API_KEY`` environment variable (or ``.env``).
It is never accepted on the command line, so it does not end up in shell history.
Results are printed to stdout as JSON; errors go to stderr as JSON with exit code 1.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2


def _load_server() -> Any:
    """Import the MCP server module lazily so --output-dir can set env vars first."""
    from vibi_mcp import server

    return server


async def _tool_schemas(server: Any) -> dict[str, Any]:
    tools = await server.mcp.list_tools()
    return {tool.name: tool for tool in tools}


def _coerce_value(raw: str, prop_schema: dict[str, Any] | None) -> Any:
    """Turn a ``--set key=value`` string into the type the tool expects.

    String parameters keep the raw text (so numeric voice IDs such as
    ``226905123659939`` stay strings). Everything else is parsed as JSON when
    possible (numbers, booleans, objects, lists, null).
    """
    types: set[str] = set()
    if prop_schema:
        if "type" in prop_schema:
            t = prop_schema["type"]
            types.update(t if isinstance(t, list) else [t])
        for option in prop_schema.get("anyOf", []) or []:
            if "type" in option:
                types.add(option["type"])

    if types and types <= {"string", "null"}:
        return None if raw == "null" and "null" in types else raw
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def _build_arguments(
    tool: Any,
    json_text: str | None,
    json_file: str | None,
    pairs: list[str],
) -> dict[str, Any]:
    args: dict[str, Any] = {}
    if json_file:
        args.update(json.loads(Path(json_file).read_text(encoding="utf-8-sig")))
    if json_text:
        parsed = json.loads(json_text)
        if not isinstance(parsed, dict):
            raise ValueError("--json must be a JSON object")
        args.update(parsed)

    properties: dict[str, Any] = (tool.input_schema or {}).get("properties", {})
    for pair in pairs:
        if "=" not in pair:
            raise ValueError(f"--set expects key=value, got {pair!r}")
        key, raw = pair.split("=", 1)
        key = key.strip()
        args[key] = _coerce_value(raw, properties.get(key))

    unknown = sorted(set(args) - set(properties))
    if unknown:
        raise ValueError(
            f"Unknown parameter(s) for {tool.name}: {', '.join(unknown)}. "
            f"Valid parameters: {', '.join(sorted(properties)) or '(none)'}"
        )
    missing = sorted(set((tool.input_schema or {}).get("required", [])) - set(args))
    if missing:
        raise ValueError(f"Missing required parameter(s) for {tool.name}: {', '.join(missing)}")
    return args


def _print_json(payload: Any, stream: Any = None) -> None:
    print(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        file=stream or sys.stdout,
    )


def _error(message: str, **extra: Any) -> int:
    _print_json({"error": message, **extra}, sys.stderr)
    return EXIT_ERROR


async def _run(args: argparse.Namespace) -> int:
    if args.output_dir:
        os.environ["VIBI_OUTPUT_DIR"] = str(Path(args.output_dir).expanduser().resolve())

    server = _load_server()
    from vibi_mcp.client import VibiAPIError

    if args.command == "check":
        return await server._run_check()

    tools = await _tool_schemas(server)

    if args.command == "list":
        _print_json(
            [
                {
                    "name": name,
                    "summary": (tool.description or "").strip().splitlines()[0]
                    if tool.description
                    else "",
                }
                for name, tool in sorted(tools.items())
            ]
        )
        return EXIT_OK

    if args.command == "describe":
        tool = tools.get(args.tool)
        if tool is None:
            return _error(f"Unknown tool {args.tool!r}", available=sorted(tools))
        _print_json(
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.input_schema,
            }
        )
        return EXIT_OK

    tool = tools.get(args.command)
    func = getattr(server, args.command, None)
    if tool is None or not callable(func):
        return _error(f"Unknown tool {args.command!r}", available=sorted(tools))

    try:
        call_args = _build_arguments(tool, args.json, args.json_file, args.set or [])
    except (ValueError, json.JSONDecodeError, OSError) as exc:
        print(f"Usage error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    try:
        result = await func(**call_args)
    except VibiAPIError as exc:
        return _error(exc.message, status_code=exc.status_code, payload=exc.payload)
    except Exception as exc:  # noqa: BLE001 - surface any tool failure as JSON
        return _error(f"{type(exc).__name__}: {exc}")

    _print_json(result)
    return EXIT_OK


def build_parser(tool_names: list[str] | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m vibi_mcp.cli",
        description=(
            "Run any Vibi MCP tool from the command line (no MCP client needed). "
            "Use 'list' to see tools and 'describe <tool>' to see their parameters."
        ),
    )
    parser.add_argument(
        "--output-dir",
        help="Folder for downloaded audio/subtitles (overrides VIBI_OUTPUT_DIR).",
    )
    parser.add_argument(
        "command",
        help="'list', 'describe', 'check', or a tool name such as srt_to_speech.",
    )
    parser.add_argument("tool", nargs="?", help="Tool name (only for 'describe').")
    parser.add_argument("--json", help="Tool arguments as a JSON object.")
    parser.add_argument("--json-file", help="Path to a JSON file with tool arguments.")
    parser.add_argument(
        "--set",
        action="append",
        metavar="KEY=VALUE",
        help="Set one tool argument (repeatable). Values are parsed as JSON unless the parameter is a string.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "describe" and not args.tool:
        parser.error("describe needs a tool name, e.g. 'describe srt_to_speech'")
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
