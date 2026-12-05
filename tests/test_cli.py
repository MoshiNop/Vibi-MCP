"""Tests for the command-line runner (python -m vibi_mcp.cli)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from vibi_mcp import cli
from vibi_mcp import server as vibi_server
from vibi_mcp.client import VibiClient

SAMPLE_SRT = (
    "1\n"
    "00:00:00,000 --> 00:00:02,000\n"
    "প্রথম লাইন।\n\n"
    "2\n"
    "00:00:03,000 --> 00:00:05,000\n"
    "দ্বিতীয় লাইন।\n"
)


def _mock_client(handler: Any, output_dir: Path) -> VibiClient:
    return VibiClient(
        api_key="test_xi_key",
        base_url="https://api.vibi.pro",
        output_dir=output_dir,
        transport=httpx.MockTransport(handler),
    )


def _run_cli(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = cli.main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def test_cli_list_and_describe(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = _run_cli(["list"], capsys)
    assert code == 0
    names = {item["name"] for item in json.loads(out)}
    assert {"srt_to_speech", "text_to_speech", "create_dialogue", "dub_media"} <= names
    assert len(names) == 36

    code, out, _ = _run_cli(["describe", "srt_to_speech"], capsys)
    assert code == 0
    described = json.loads(out)
    assert described["name"] == "srt_to_speech"
    assert "voice_id" in described["input_schema"]["properties"]


def test_cli_srt_to_speech_native_downloads_audio(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    posts: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/text-to-speech/226905123659939":
            posts.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(202, json={"id": "cli_task", "status": "pending"})
        if request.method == "GET" and request.url.path == "/v1/history/cli_task":
            return httpx.Response(
                200,
                json={
                    "id": "cli_task",
                    "status": "completed",
                    "result": {"audio_url": "https://api.vibi.pro/audio/cli_task.mp3"},
                    "credits_deducted": 30,
                },
            )
        if request.method == "GET" and request.url.path == "/audio/cli_task.mp3":
            assert request.headers.get("xi-api-key") == "test_xi_key"
            return httpx.Response(200, content=b"ID3_FAKE_MP3")
        return httpx.Response(404, json={"error": "not found"})

    monkeypatch.setattr(vibi_server, "_get_client", lambda: _mock_client(handler, tmp_path))
    srt_file = tmp_path / "lesson.srt"
    srt_file.write_text(SAMPLE_SRT, encoding="utf-8")
    out_file = tmp_path / "lesson.mp3"

    code, out, err = _run_cli(
        [
            "srt_to_speech",
            "--set", "voice_id=226905123659939",  # numeric-looking id must stay a string
            "--set", "language_code=Bengali",
            "--set", "provider=minimax",
            "--set", f"srt_file_path={srt_file}",
            "--set", f"output_path={out_file}",
            "--json", '{"voice_settings": {"speed": 1.0}}',
        ],
        capsys,
    )

    assert code == 0, err
    result = json.loads(out)
    assert result["mode"] == "native"
    assert result["audio_file"] == str(out_file.resolve())
    assert out_file.read_bytes() == b"ID3_FAKE_MP3"
    assert len(posts) == 1
    assert "00:00:03,000 --> 00:00:05,000" in posts[0]["text"]
    assert posts[0]["voice_settings"] == {"speed": 1.0}


def test_cli_usage_and_api_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, _, err = _run_cli(["srt_to_speech", "--set", "bogus=1"], capsys)
    assert code == 2
    assert "Unknown parameter" in err

    code, _, err = _run_cli(["text_to_speech", "--set", "text=hi"], capsys)
    assert code == 2
    assert "Missing required" in err

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(402, json={"message": "insufficient credits", "required": 99})

    monkeypatch.setattr(vibi_server, "_get_client", lambda: _mock_client(handler, tmp_path))
    code, _, err = _run_cli(["list_models"], capsys)
    assert code == 1
    payload = json.loads(err)
    assert payload["status_code"] == 402
    assert "insufficient credits" in payload["error"]
