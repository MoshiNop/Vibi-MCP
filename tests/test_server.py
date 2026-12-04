"""Comprehensive automated tests for Vibi Pro MCP server, client, SRT utils, and configurator."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest

from configure_claude import configure_claude_desktop
from vibi_mcp import server as vibi_server
from vibi_mcp.client import VibiAPIError, VibiClient
from vibi_mcp.server import mcp
from vibi_mcp.srt_utils import (
    concat_audio_with_pauses,
    get_ffmpeg_exe,
    parse_srt,
    split_script_into_scenes,
    srt_to_plain_text,
    stitch_timed_audio,
)


def _make_mock_client(
    handler: Any,
    *,
    api_key: str = "test_xi_key",
    bearer_token: str = "test_bearer_token",
    output_dir: Path | None = None,
) -> VibiClient:
    transport = httpx.MockTransport(handler)
    return VibiClient(
        api_key=api_key,
        base_url="https://api.vibi.pro",
        bearer_token=bearer_token,
        output_dir=output_dir,
        transport=transport,
    )


@pytest.mark.asyncio
async def test_all_35_api_endpoints_request_shapes(tmp_path: Path) -> None:
    recorded: list[tuple[str, str, dict[str, str], list[tuple[str, str]], bytes]] = []
    sample_file = tmp_path / "sample.mp3"
    sample_file.write_bytes(b"FAKE_MP3_BYTES_1234567890")

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content
        recorded.append(
            (
                request.method,
                request.url.path,
                dict(request.headers),
                list(request.url.params.multi_items()),
                body,
            )
        )
        path = request.url.path
        if path == "/v1/aidubbing/upload/init":
            return httpx.Response(200, json={"upload_id": "up_1", "chunk_size": 10})
        if path == "/v1/aidubbing/upload/chunk":
            return httpx.Response(200, json={"index": 0, "received": True})
        if path == "/v1/aidubbing/upload/complete":
            return httpx.Response(202, json={"task_id": "dub_1", "status": "pending"})
        if path == "/v1/minimax/voices/clone":
            return httpx.Response(200, json={"id": "clone_1", "status": "processing"})
        if path == "/v1/speech-to-text" and request.method == "POST":
            return httpx.Response(202, json={"task_id": "stt_1", "status": "pending"})
        if path == "/v1/voice-changer" and request.method == "POST":
            return httpx.Response(202, json={"task_id": "vc_1", "status": "pending"})
        if path.startswith("/v1/text-to-speech/") or path == "/v1/dialogue":
            return httpx.Response(202, json={"id": "tts_1", "status": "pending"})
        if path.endswith("/retry"):
            return httpx.Response(202, json={"id": "retry_1", "status": "pending"})
        return httpx.Response(200, json={"ok": True, "path": path})

    client = _make_mock_client(handler, output_dir=tmp_path)

    # 1-3: Auth & API Keys
    await client.get_me()
    await client.get_api_key()
    await client.regenerate_api_key()

    # 4-5: Models & Languages
    await client.get_models(provider="minimax")
    await client.get_languages(provider="capcut")

    # 6-9: Voices
    await client.list_default_voices(page_size=20, search="aria")
    await client.list_shared_voices(
        page_size=15,
        page=1,
        search="adam",
        sort="cloned_by_count",
        category="high_quality",
        gender="male",
        age="young",
        accent="british",
        required_languages="en",
        use_cases=["narrative_and_story", "entertainment_and_tv"],
    )
    await client.list_minimax_system_voices(
        page=1,
        page_size=10,
        search="narrator",
        gender="Male",
        language="English",
        accent="EN-US (General)",
        age="Young",
        use_cases="Audiobook,Podcast",
    )
    await client.list_capcut_system_voices(
        page=1,
        page_size=10,
        search="narrator",
        language="en",
        gender="Male",
        age="Middle-aged",
        emotion="Excited",
        accent="Deep",
    )

    # 10-13: MiniMax Cloned Voices
    await client.list_minimax_cloned_voices()
    await client.clone_minimax_voice(sample_file, "My Voice")
    await client.delete_minimax_cloned_voice("clone_1")
    await client.retry_minimax_voice_clone("clone_1")

    # 14-19: TTS, Dialogue & History
    await client.create_tts(
        "voice_1",
        "Hello world",
        "en",
        provider="elevenlabs",
        model_id="eleven_v3",
        voice_settings={"stability": 0.5, "speed": 1.0},
        export_transcript=True,
    )
    await client.create_dialogue(
        "Alice: Hi\nBob: Hello",
        speakers={
            "Alice": {
                "provider": "elevenlabs",
                "voice_id": "v1",
                "model_id": "eleven_v3",
                "language_code": "en",
            },
            "Bob": {
                "provider": "minimax",
                "voice_id": "v2",
                "model_id": "speech-2.8-hd",
                "language_code": "English",
            },
        },
        pause_between_turns=0.5,
    )
    await client.get_tts_history(page=0, page_size=25)
    await client.get_tts_history_detail("tts_1")
    await client.retry_tts_task("tts_1")
    await client.delete_tts_task("tts_1")

    # 20-26: AI Dubbing (init + 3 chunks + complete + history + detail + retry + delete)
    await client.dubbing_upload_file_and_start(
        sample_file,
        source_language="en",
        target_language="vi",
        voice_id="Wise_Woman",
        provider="minimax",
    )
    await client.get_dubbing_history(page=0, page_size=10)
    await client.get_dubbing_history_detail("dub_1")
    await client.retry_dubbing_task("dub_1")
    await client.delete_dubbing_task("dub_1")

    # 27-30: Speech-to-Text
    await client.create_speech_to_text(
        sample_file,
        "en",
        diarize=True,
        num_speakers=2,
        keyterms=["Vibi Pro", "MCP"],
        entity_detection=["pii"],
        entity_redaction=["pii"],
        additional_formats=["srt", "txt"],
    )
    await client.get_transcription("stt_1")
    await client.list_transcriptions(page=0, page_size=20)
    await client.delete_transcription("stt_1")

    # 31-35: Voice Changer
    await client.create_voice_changer(
        sample_file,
        "voice_target",
        remove_background_noise=True,
        voice_settings={"stability": 0.5, "similarity_boost": 0.75},
    )
    await client.get_voice_changer_history(page=0, page_size=10)
    await client.get_voice_changer_history_detail("vc_1")
    await client.retry_voice_changer_task("vc_1")
    await client.delete_voice_changer_task("vc_1")

    # Verify all 35 unique (method, path) endpoints were called
    called_endpoints = {(method, path) for method, path, *_ in recorded}
    expected_endpoints = {
        ("GET", "/v1/auth/me"),
        ("GET", "/v1/api-keys"),
        ("POST", "/v1/api-keys/regenerate"),
        ("GET", "/v1/models"),
        ("GET", "/v1/languages"),
        ("GET", "/v1/default-voices"),
        ("GET", "/v1/shared-voices"),
        ("GET", "/v1/minimax/system-voices"),
        ("GET", "/v1/capcut/system-voices"),
        ("GET", "/v1/minimax/voices"),
        ("POST", "/v1/minimax/voices/clone"),
        ("DELETE", "/v1/minimax/voices/clone_1"),
        ("POST", "/v1/minimax/voices/clone_1/retry"),
        ("POST", "/v1/text-to-speech/voice_1"),
        ("POST", "/v1/dialogue"),
        ("GET", "/v1/history"),
        ("GET", "/v1/history/tts_1"),
        ("POST", "/v1/history/tts_1/retry"),
        ("DELETE", "/v1/history/tts_1"),
        ("POST", "/v1/aidubbing/upload/init"),
        ("POST", "/v1/aidubbing/upload/chunk"),
        ("POST", "/v1/aidubbing/upload/complete"),
        ("GET", "/v1/aidubbing/history"),
        ("GET", "/v1/aidubbing/history/dub_1"),
        ("POST", "/v1/aidubbing/history/dub_1/retry"),
        ("DELETE", "/v1/aidubbing/history/dub_1"),
        ("POST", "/v1/speech-to-text"),
        ("GET", "/v1/speech-to-text/stt_1"),
        ("GET", "/v1/speech-to-text"),
        ("DELETE", "/v1/speech-to-text/stt_1"),
        ("POST", "/v1/voice-changer"),
        ("GET", "/v1/voice-changer/history"),
        ("GET", "/v1/voice-changer/history/vc_1"),
        ("POST", "/v1/voice-changer/history/vc_1/retry"),
        ("DELETE", "/v1/voice-changer/history/vc_1"),
    }
    assert len(expected_endpoints) == 35
    assert expected_endpoints.issubset(called_endpoints)

    # Verify auth header differences
    api_key_reqs = [r for r in recorded if r[1] == "/v1/auth/me"]
    assert api_key_reqs[0][2]["xi-api-key"] == "test_xi_key"

    bearer_reqs = [r for r in recorded if r[1] == "/v1/api-keys"]
    assert bearer_reqs[0][2]["authorization"] == "Bearer test_bearer_token"

    # Verify repeated use_cases[] query parameters on shared-voices
    shared_reqs = [r for r in recorded if r[1] == "/v1/shared-voices"]
    assert ("use_cases[]", "narrative_and_story") in shared_reqs[0][3]
    assert ("use_cases[]", "entertainment_and_tv") in shared_reqs[0][3]

    # Verify chunked upload uploaded 3 chunks (24 bytes / chunk_size=10)
    chunk_reqs = [r for r in recorded if r[1] == "/v1/aidubbing/upload/chunk"]
    assert len(chunk_reqs) == 3

    # Verify upload/complete sent multipart/form-data
    complete_reqs = [r for r in recorded if r[1] == "/v1/aidubbing/upload/complete"]
    assert "multipart/form-data" in complete_reqs[0][2]["content-type"]

    # Verify repeated additional_formats & keyterms in STT multipart body
    stt_reqs = [r for r in recorded if r[0] == "POST" and r[1] == "/v1/speech-to-text"]
    stt_body = stt_reqs[0][4]
    assert b'name="additional_formats"' in stt_body
    assert b"srt" in stt_body
    assert b"Vibi Pro" in stt_body


@pytest.mark.asyncio
async def test_client_error_handling_and_polling(tmp_path: Path) -> None:
    poll_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal poll_count
        if request.url.path == "/v1/fail-402":
            return httpx.Response(402, json={"error": "insufficient credits", "required": 500})
        if request.url.path == "/v1/history/task_ok":
            poll_count += 1
            if poll_count == 1:
                return httpx.Response(200, json={"id": "task_ok", "status": "processing"})
            return httpx.Response(
                200,
                json={
                    "id": "task_ok",
                    "status": "completed",
                    "result": {"audio_url": "https://api.vibi.pro/audio/task_ok.mp3"},
                },
            )
        if request.url.path == "/audio/task_ok.mp3":
            return httpx.Response(200, content=b"MP3DATA")
        return httpx.Response(404, json={"error": "not found"})

    client = _make_mock_client(handler, output_dir=tmp_path)
    with pytest.raises(VibiAPIError) as exc_info:
        await client._request("GET", "/v1/fail-402")
    assert exc_info.value.status_code == 402
    assert "500" in exc_info.value.message

    task = await client.poll_task(
        lambda: client.get_tts_history_detail("task_ok"),
        interval=0.01,
        timeout=5.0,
    )
    assert task["status"] == "completed"
    downloaded = await client.download_file(task["result"]["audio_url"], tmp_path / "out.mp3")
    assert downloaded.read_bytes() == b"MP3DATA"


def test_srt_parsing_and_scene_splitting() -> None:
    sample_srt = (
        "\ufeff1\r\n"
        "00:00:00,500 --> 00:00:02,000\r\n"
        "Hello world.\r\n"
        "\r\n"
        "2\r\n"
        "00:00:02.500 --> 00:00:04.250\r\n"
        "Second line\r\n"
        "continues here.\r\n"
    )
    cues = parse_srt(sample_srt)
    assert len(cues) == 2
    assert cues[0].index == 1
    assert cues[0].start_ms == 500
    assert cues[0].end_ms == 2000
    assert cues[0].text == "Hello world."
    assert cues[1].start_ms == 2500
    assert cues[1].text == "Second line continues here."
    assert srt_to_plain_text(cues) == "Hello world. Second line continues here."

    assert split_script_into_scenes("Scene 1\n---\nScene 2\n---\n\nScene 3") == [
        "Scene 1",
        "Scene 2",
        "Scene 3",
    ]
    assert split_script_into_scenes("Para one\n\nPara two") == ["Para one", "Para two"]


def test_ffmpeg_stitch_and_concat(tmp_path: Path) -> None:
    ffmpeg = get_ffmpeg_exe()
    clip1 = tmp_path / "tone1.wav"
    clip2 = tmp_path / "tone2.wav"

    for freq, dest in [(440, clip1), (660, clip2)]:
        res = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={freq}:duration=0.2",
                str(dest),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr

    timed_out = stitch_timed_audio([(0, clip1), (400, clip2)], tmp_path / "timed.mp3")
    assert timed_out.is_file()
    assert timed_out.stat().st_size > 500

    concat_out = concat_audio_with_pauses(
        [(clip1, 0.2), (clip2, 0.0)],
        tmp_path / "concat.mp3",
    )
    assert concat_out.is_file()
    assert concat_out.stat().st_size > 500


@pytest.mark.asyncio
async def test_mcp_server_registers_all_tools() -> None:
    tools = await mcp.list_tools()
    names = {tool.name for tool in tools}
    expected_tools = {
        "get_server_info",
        "get_account_info",
        "get_api_key",
        "regenerate_api_key",
        "list_models",
        "list_languages",
        "list_elevenlabs_default_voices",
        "list_elevenlabs_shared_voices",
        "list_minimax_system_voices",
        "list_capcut_system_voices",
        "list_minimax_cloned_voices",
        "clone_minimax_voice",
        "retry_minimax_voice_clone",
        "delete_minimax_cloned_voice",
        "text_to_speech",
        "split_scenes_to_speech",
        "srt_to_speech",
        "get_tts_history",
        "get_tts_task",
        "retry_tts_task",
        "delete_tts_task",
        "create_dialogue",
        "dub_media",
        "get_dubbing_history",
        "get_dubbing_task",
        "retry_dubbing_task",
        "delete_dubbing_task",
        "speech_to_text",
        "get_transcription",
        "list_transcriptions",
        "delete_transcription",
        "voice_changer",
        "get_voice_changer_history",
        "get_voice_changer_history_detail",
        "retry_voice_changer_task",
        "delete_voice_changer_task",
    }
    assert expected_tools.issubset(names)
    assert len(names) == 36

    for tool in tools:
        assert tool.description and tool.description.strip(), f"Missing description on {tool.name}"
        assert tool.annotations is not None, f"Missing annotations on {tool.name}"
        if tool.name.startswith(("get_", "list_")):
            assert tool.annotations.read_only_hint is True, f"Expected read_only_hint=True on {tool.name}"
            assert tool.annotations.destructive_hint is False
        if tool.name.startswith("delete_") or tool.name == "regenerate_api_key":
            assert tool.annotations.destructive_hint is True, f"Expected destructive_hint=True on {tool.name}"


def test_configure_claude_desktop_merges_safely(tmp_path: Path) -> None:
    cfg = tmp_path / "Claude" / "claude_desktop_config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "other-server": {"command": "node", "args": ["index.js"]},
                },
                "theme": "dark",
            }
        ),
        encoding="utf-8",
    )

    target, backup, entry = configure_claude_desktop(
        config_path=cfg,
        api_key="sk_test_123",
    )
    assert target == cfg.resolve()
    assert backup is not None and backup.is_file()
    assert entry["args"] == ["-m", "vibi_mcp.server"]
    assert entry["env"]["VIBI_API_KEY"] == "sk_test_123"

    updated = json.loads(cfg.read_text(encoding="utf-8"))
    assert updated["theme"] == "dark"
    assert "other-server" in updated["mcpServers"]
    assert "vibi-audio" in updated["mcpServers"]


@pytest.mark.asyncio
async def test_srt_to_speech_native_single_task(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, Any]] = []
    sample_srt = (
        "1\n"
        "00:00:00,000 --> 00:00:02,000\n"
        "First cue.\n\n"
        "2\n"
        "00:00:03,000 --> 00:00:05,000\n"
        "Second cue.\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.path, payload))
        if request.method == "POST" and request.url.path == "/v1/text-to-speech/voice_bn":
            return httpx.Response(202, json={"id": "srt_task_1", "status": "pending"})
        if request.method == "GET" and request.url.path == "/v1/history/srt_task_1":
            return httpx.Response(
                200,
                json={
                    "id": "srt_task_1",
                    "status": "completed",
                    "provider": "elevenlabs",
                    "model_id": "eleven_v4",
                    "voice_id": "voice_bn",
                    "characters_used": 21,
                    "credits_deducted": 21,
                    "result": {"audio_url": "https://api.vibi.pro/audio/srt_task_1.mp3"},
                },
            )
        if request.method == "GET" and request.url.path == "/audio/srt_task_1.mp3":
            return httpx.Response(200, content=b"ID3_FAKE_MP3")
        return httpx.Response(404, json={"error": "not found"})

    mock_client = _make_mock_client(handler, output_dir=tmp_path)
    monkeypatch.setattr(vibi_server, "_get_client", lambda: mock_client)

    out_file = tmp_path / "native_out.mp3"
    result = await vibi_server.srt_to_speech(
        voice_id="voice_bn",
        language_code="bn",
        srt_content=sample_srt,
        model_id="eleven_v4",
        output_path=str(out_file),
    )

    post_calls = [c for c in calls if c[0] == "POST"]
    assert len(post_calls) == 1
    assert post_calls[0][1] == "/v1/text-to-speech/voice_bn"
    assert "00:00:03,000 --> 00:00:05,000" in post_calls[0][2]["text"]

    assert result["mode"] == "native"
    assert result["task_id"] == "srt_task_1"
    assert result["audio_url"] == "https://api.vibi.pro/audio/srt_task_1.mp3"
    assert result["audio_file"] == str(out_file.resolve())
    assert result["credits_deducted"] == 21
    assert "cues" not in result
    assert out_file.is_file()
    assert not list(tmp_path.glob("srt_cues_*"))


@pytest.mark.asyncio
async def test_srt_to_speech_validation_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_client = _make_mock_client(
        lambda req: httpx.Response(200, json={}),
        output_dir=tmp_path,
    )
    monkeypatch.setattr(vibi_server, "_get_client", lambda: mock_client)

    sample_srt = "1\n00:00:00,000 --> 00:00:01,000\nHello\n"

    with pytest.raises(ValueError, match="Unsupported provider"):
        await vibi_server.srt_to_speech(
            voice_id="v1",
            language_code="en",
            srt_content=sample_srt,
            provider="unknown_provider",
        )

    with pytest.raises(ValueError, match="local_stitch"):
        await vibi_server.srt_to_speech(
            voice_id="v1",
            language_code="en",
            srt_content=sample_srt,
            mode="timed",
        )


def test_resolve_output_path_rejects_posix_on_windows(tmp_path: Path) -> None:
    client = VibiClient(api_key="k", output_dir=tmp_path)

    default_path = vibi_server._resolve_output_path(client, None, "test.mp3")
    assert default_path == (tmp_path / "test.mp3").resolve()

    if vibi_server.os.name == "nt":
        with pytest.raises(ValueError, match="POSIX-style absolute path"):
            vibi_server._resolve_output_path(client, "/mnt/user-data/outputs/x.mp3", "test.mp3")


@pytest.mark.asyncio
async def test_fail_fast_posix_output_path_spends_zero_api_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if vibi_server.os.name != "nt":
        pytest.skip("Windows-specific POSIX path check")

    requests_made: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_made.append(str(request.url))
        return httpx.Response(200, json={})

    mock_client = _make_mock_client(handler, output_dir=tmp_path)
    monkeypatch.setattr(vibi_server, "_get_client", lambda: mock_client)

    with pytest.raises(ValueError, match="POSIX-style absolute path"):
        await vibi_server.text_to_speech(
            voice_id="v1",
            language_code="en",
            text="Hello",
            output_path="/mnt/user-data/outputs/out.mp3",
        )

    with pytest.raises(ValueError, match="POSIX-style absolute path"):
        await vibi_server.create_dialogue(
            speakers={
                "A": {"provider": "elevenlabs", "voice_id": "v1", "model_id": "eleven_v3", "language_code": "en"},
                "B": {"provider": "elevenlabs", "voice_id": "v2", "model_id": "eleven_v3", "language_code": "en"},
            },
            text="A: Hi\nB: Hello",
            output_path="/mnt/user-data/outputs/dialogue.mp3",
        )

    assert requests_made == []


@pytest.mark.asyncio
async def test_get_server_info(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = VibiClient(api_key="sk_test", output_dir=tmp_path)
    monkeypatch.setattr(vibi_server, "_get_client", lambda: client)

    info = await vibi_server.get_server_info()
    assert info["server"] == "vibi-audio"
    assert info["output_dir"] == str(tmp_path.resolve())
    assert info["api_key_configured"] is True
    assert info["supported_providers"] == ["elevenlabs", "minimax", "capcut"]
    assert "srt_subtitles" in info["workflows"]

