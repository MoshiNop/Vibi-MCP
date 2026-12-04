"""Vibi Pro Audio MCP Server exposing all documented API endpoints and UI workflows."""

from __future__ import annotations

import argparse
import asyncio
import base64
import logging
import os
import sys
import uuid
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from vibi_mcp.client import VibiAPIError, VibiClient
from vibi_mcp.srt_utils import (
    concat_audio_with_pauses,
    parse_srt,
    split_script_into_scenes,
    srt_to_plain_text,
    stitch_timed_audio,
)

# Never log to stdout because stdio MCP transport uses stdout for JSON-RPC frames.
logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("vibi_mcp.server")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env", override=False)

_READ_ONLY_LOCAL = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
_READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)
_GENERATION = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=True,
)
_DESTRUCTIVE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=False,
    open_world_hint=True,
)

mcp = MCPServer(
    name="vibi-audio",
    instructions=(
        "Vibi Pro Audio MCP server. Choose tools by workflow:\n"
        "- Inspect config/output dir without spending credits: get_server_info, get_account_info.\n"
        "- Discover voices/models/languages: list_elevenlabs_default_voices, "
        "list_elevenlabs_shared_voices, list_minimax_system_voices, list_minimax_cloned_voices, "
        "list_capcut_system_voices, list_models, list_languages. Note: ElevenLabs/CapCut use ISO "
        "language codes ('en', 'bn', 'vi'); MiniMax uses full language names ('English', 'Bengali').\n"
        "- Plain text or .txt/.md -> speech: text_to_speech.\n"
        "- .srt subtitles or timestamped speech: ALWAYS use srt_to_speech with mode='native' (the default, "
        "creates ONE Vibi task and ONE timestamp-aligned MP3). Never split SRTs into multiple TTS calls.\n"
        "- Long scripts divided into scenes: split_scenes_to_speech.\n"
        "- Multi-speaker scripts ('Speaker: text'): create_dialogue.\n"
        "- Video/audio dubbing: dub_media. Audio/video transcription: speech_to_text. "
        "Speech-to-speech: voice_changer. Voice cloning: clone_minimax_voice.\n"
        "- Windows paths: omit output_path to save into VIBI_OUTPUT_DIR, or pass a full Windows path. "
        "Never pass POSIX paths such as /mnt/... on Windows."
    ),
)


def _get_client() -> VibiClient:
    return VibiClient()


def _validate_local_output_path(path_str: str, default_dir: Path) -> Path:
    stripped = path_str.strip()
    if os.name == "nt" and stripped.startswith("/") and not stripped.startswith("//"):
        raise ValueError(
            f"POSIX-style absolute path {path_str!r} is not valid on Windows. "
            f"Pass a full Windows path (e.g. 'E:\\\\Projects\\\\MCP\\\\Vibi-audio\\\\out.mp3') "
            f"or omit output_path to save in VIBI_OUTPUT_DIR ({default_dir.expanduser().resolve()})."
        )
    return Path(stripped).expanduser().resolve()


def _validate_input_file_path(path_str: str, *, label: str = "file_path") -> Path:
    stripped = path_str.strip()
    if os.name == "nt" and stripped.startswith("/") and not stripped.startswith("//"):
        raise ValueError(
            f"POSIX-style {label} {path_str!r} is not valid on Windows. "
            "Pass a full Windows file path."
        )
    path = Path(stripped).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Input file not found ({label}): {path}")
    return path


def _resolve_output_path(
    client: VibiClient,
    output_path: str | None,
    default_filename: str,
) -> Path:
    if output_path:
        return _validate_local_output_path(output_path, client.output_dir)
    return (client.output_dir / default_filename).expanduser().resolve()


async def _download_tts_result(
    client: VibiClient,
    task: dict[str, Any],
    dest_audio_path: Path,
) -> dict[str, str]:
    result = task.get("result") or {}
    saved: dict[str, str] = {}

    audio_url = result.get("audio_url") or task.get("audio_url")
    if audio_url:
        saved_audio = await client.download_file(audio_url, dest_audio_path)
        saved["audio_file"] = str(saved_audio)

    srt_url = result.get("srt_url") or task.get("srt_url")
    if srt_url:
        srt_dest = dest_audio_path.with_suffix(".srt")
        saved_srt = await client.download_file(srt_url, srt_dest)
        saved["srt_file"] = str(saved_srt)

    return saved


def _read_text_input(
    text: str | None,
    input_file_path: str | None,
    *,
    label: str = "text",
) -> tuple[str, Path | None]:
    if input_file_path:
        path = _validate_input_file_path(input_file_path, label="input_file_path")
        raw = path.read_text(encoding="utf-8-sig")
        if path.suffix.lower() == ".srt":
            normalized_srt = raw.lstrip("\ufeff").strip()
            cues = parse_srt(normalized_srt)
            if not cues:
                raise ValueError(f"No readable subtitle cues found in SRT file: {path}")
            return normalized_srt, path
        if not raw.strip():
            raise ValueError(f"Input file is empty: {path}")
        return raw, path

    if text and text.strip():
        return text, None

    raise ValueError(f"Provide either '{label}' or 'input_file_path'.")


# ── Account, Config & API Keys ───────────────────────────────────────────────


@mcp.tool(annotations=_READ_ONLY_LOCAL)
async def get_server_info() -> dict[str, Any]:
    """Inspect local Vibi MCP configuration, default output directory, and workflow guide (free, no API call)."""
    client = _get_client()
    return {
        "server": "vibi-audio",
        "base_url": client.base_url,
        "output_dir": str(client.output_dir.expanduser().resolve()),
        "api_key_configured": bool(client.api_key),
        "bearer_token_configured": bool(client.bearer_token),
        "supported_providers": ["elevenlabs", "minimax", "capcut"],
        "workflows": {
            "text_or_txt": "text_to_speech",
            "srt_subtitles": "srt_to_speech (default mode='native' creates 1 task and 1 timestamped MP3)",
            "split_scenes": "split_scenes_to_speech",
            "multi_speaker_dialogue": "create_dialogue",
            "video_or_audio_dubbing": "dub_media",
            "transcription": "speech_to_text",
            "speech_to_speech": "voice_changer",
            "voice_cloning": "clone_minimax_voice",
        },
    }


@mcp.tool(annotations=_READ_ONLY)
async def get_account_info() -> dict[str, Any]:
    """Get the authenticated Vibi user's profile and remaining credit balance."""
    return await _get_client().get_me()


@mcp.tool(annotations=_READ_ONLY)
async def get_api_key() -> dict[str, Any]:
    """Get the current user's API key (requires VIBI_BEARER_TOKEN to be configured)."""
    return await _get_client().get_api_key()


@mcp.tool(annotations=_DESTRUCTIVE)
async def regenerate_api_key() -> dict[str, Any]:
    """Regenerate the user's API key (requires VIBI_BEARER_TOKEN to be configured)."""
    return await _get_client().regenerate_api_key()


# ── Models, Languages & Voice Libraries ──────────────────────────────────────


@mcp.tool(annotations=_READ_ONLY)
async def list_models(provider: str | None = None) -> Any:
    """List available TTS models.

    Args:
        provider: Optional provider filter: 'elevenlabs' (default), 'minimax', or 'capcut'.
    """
    return await _get_client().get_models(provider=provider)


@mcp.tool(annotations=_READ_ONLY)
async def list_languages(provider: str | None = None) -> Any:
    """List supported language codes/names for a TTS provider.

    ElevenLabs and CapCut use ISO codes (e.g. 'en', 'vi'); MiniMax uses full names (e.g. 'English').
    """
    return await _get_client().get_languages(provider=provider)


@mcp.tool(annotations=_READ_ONLY)
async def list_elevenlabs_default_voices(
    page_size: int = 30,
    search: str | None = None,
) -> dict[str, Any]:
    """List built-in ElevenLabs default/premade voices."""
    return await _get_client().list_default_voices(page_size=page_size, search=search)


@mcp.tool(annotations=_READ_ONLY)
async def list_elevenlabs_shared_voices(
    page_size: int = 30,
    page: int = 0,
    search: str | None = None,
    sort: str = "trending",
    category: str | None = None,
    gender: str | None = None,
    age: str | None = None,
    accent: str | None = None,
    required_languages: str | None = None,
    use_cases: list[str] | None = None,
) -> dict[str, Any]:
    """Browse the ElevenLabs shared voice library with filters and sorting."""
    return await _get_client().list_shared_voices(
        page_size=page_size,
        page=page,
        search=search,
        sort=sort,
        category=category,
        gender=gender,
        age=age,
        accent=accent,
        required_languages=required_languages,
        use_cases=use_cases,
    )


@mcp.tool(annotations=_READ_ONLY)
async def list_minimax_system_voices(
    page: int = 1,
    page_size: int = 30,
    search: str | None = None,
    gender: str | None = None,
    language: str | None = None,
    accent: str | None = None,
    age: str | None = None,
    use_cases: str | None = None,
) -> dict[str, Any]:
    """Browse the MiniMax system voice library.

    Args:
        use_cases: Comma-separated use cases, e.g. 'Audiobook,Podcast'.
    """
    return await _get_client().list_minimax_system_voices(
        page=page,
        page_size=page_size,
        search=search,
        gender=gender,
        language=language,
        accent=accent,
        age=age,
        use_cases=use_cases,
    )


@mcp.tool(annotations=_READ_ONLY)
async def list_capcut_system_voices(
    page: int = 1,
    page_size: int = 30,
    search: str | None = None,
    language: str | None = None,
    gender: str | None = None,
    age: str | None = None,
    emotion: str | None = None,
    accent: str | None = None,
) -> dict[str, Any]:
    """Browse the CapCut system voice library (returns voice_id values usable with provider='capcut')."""
    return await _get_client().list_capcut_system_voices(
        page=page,
        page_size=page_size,
        search=search,
        language=language,
        gender=gender,
        age=age,
        emotion=emotion,
        accent=accent,
    )


# ── MiniMax Voice Cloning ────────────────────────────────────────────────────


@mcp.tool(annotations=_READ_ONLY)
async def list_minimax_cloned_voices() -> dict[str, Any]:
    """List all custom MiniMax cloned voices for the authenticated user."""
    return await _get_client().list_minimax_cloned_voices()


@mcp.tool(annotations=_GENERATION)
async def clone_minimax_voice(
    file_path: str,
    voice_name: str,
    language_tag: str = "English",
    gender: str = "Male",
    need_noise_reduction: bool = True,
    preview_text: str = "Hello, this is a voice clone preview.",
    wait: bool = True,
    output_preview_path: str | None = None,
    timeout_seconds: float = 300.0,
) -> dict[str, Any]:
    """Clone a voice from a local audio or video file (10s-5min, max 80MB) using MiniMax.

    When wait=True, polls until the clone status becomes 'done' and downloads the sample preview if available.
    """
    client = _get_client()
    source = _validate_input_file_path(file_path, label="file_path")
    preview_dest = (
        _validate_local_output_path(output_preview_path, client.output_dir)
        if output_preview_path
        else None
    )
    created = await client.clone_minimax_voice(
        file_path=source,
        voice_name=voice_name,
        language_tag=language_tag,
        gender=gender,
        need_noise_reduction=need_noise_reduction,
        preview_text=preview_text,
    )
    voice_id = str(created["id"])

    if not wait:
        return created

    async def _fetch_clone() -> dict[str, Any]:
        listing = await client.list_minimax_cloned_voices()
        for item in listing.get("voices", []):
            if str(item.get("id")) == voice_id:
                return item
        return {"id": voice_id, "status": "processing"}

    final_voice = await client.poll_task(
        _fetch_clone,
        interval=3.0,
        timeout=timeout_seconds,
        done_statuses=("done", "completed"),
    )
    sample_url = final_voice.get("sample_audio_url")
    if sample_url:
        dest = preview_dest or _resolve_output_path(client, None, f"clone_{voice_id}_sample.mp3")
        saved = await client.download_file(sample_url, dest)
        final_voice["local_sample_file"] = str(saved)
    return final_voice


@mcp.tool(annotations=_GENERATION)
async def retry_minimax_voice_clone(voice_id: str) -> dict[str, Any]:
    """Retry a failed or completed MiniMax voice clone using its stored sample."""
    return await _get_client().retry_minimax_voice_clone(voice_id)


@mcp.tool(annotations=_DESTRUCTIVE)
async def delete_minimax_cloned_voice(voice_id: str) -> dict[str, Any]:
    """Delete a MiniMax cloned voice by ID."""
    return await _get_client().delete_minimax_cloned_voice(voice_id)


# ── Text-to-Speech, Split Scenes, SRT-to-Speech & History ────────────────────


@mcp.tool(annotations=_GENERATION)
async def text_to_speech(
    voice_id: str,
    language_code: str,
    text: str | None = None,
    input_file_path: str | None = None,
    provider: str = "elevenlabs",
    model_id: str | None = None,
    voice_settings: dict[str, Any] | None = None,
    export_transcript: bool = False,
    output_path: str | None = None,
    wait: bool = True,
    timeout_seconds: float = 600.0,
    name: str | None = None,
) -> dict[str, Any]:
    """Generate speech audio from text or a local .txt/.md file (prefer srt_to_speech for .srt inputs).

    Args:
        voice_id: Target voice ID for the chosen provider.
        language_code: ISO code ('en', 'bn', 'vi', ...) for ElevenLabs/CapCut, or full name ('English', ...) for MiniMax.
        text: Direct text prompt/script to speak (omit if passing input_file_path).
        input_file_path: Path to a local .txt, .md, or .srt file to convert to speech.
        provider: 'elevenlabs' (default), 'minimax', or 'capcut'.
        model_id: Optional model ID (e.g. 'eleven_v4', 'eleven_v3', 'eleven_multilingual_v2', 'speech-2.8-hd', 'speech-2.8-turbo', 'capcut').
        voice_settings: Optional dict (stability, similarity_boost, style, use_speaker_boost, speed, pitch, vol).
        export_transcript: If True, also generates an SRT subtitle file (~15% extra credits).
        output_path: Optional destination .mp3 file path; omit to save in VIBI_OUTPUT_DIR.
        wait: If True (default), polls until complete and downloads the generated audio (and SRT if requested).
        name: Optional task display name in Vibi history.
    """
    client = _get_client()
    script_text, source_path = _read_text_input(text, input_file_path)
    preview_dest = (
        _validate_local_output_path(output_path, client.output_dir) if output_path else None
    )

    accepted = await client.create_tts(
        voice_id=voice_id,
        text=script_text,
        language_code=language_code,
        provider=provider,
        model_id=model_id,
        voice_settings=voice_settings,
        export_transcript=export_transcript,
        name=name,
    )
    task_id = client.extract_task_id(accepted)

    if not wait:
        return accepted

    task = await client.poll_task(
        lambda: client.get_tts_history_detail(task_id),
        timeout=timeout_seconds,
    )
    default_name = f"{source_path.stem}_{task_id}.mp3" if source_path else f"tts_{task_id}.mp3"
    dest = preview_dest or _resolve_output_path(client, None, default_name)
    downloaded = await _download_tts_result(client, task, dest)
    return {**task, "downloaded_files": downloaded}


@mcp.tool(annotations=_GENERATION)
async def split_scenes_to_speech(
    voice_id: str,
    language_code: str,
    text: str | None = None,
    input_file_path: str | None = None,
    scenes: list[str] | None = None,
    delimiter: str = "---",
    provider: str = "elevenlabs",
    model_id: str | None = None,
    voice_settings: dict[str, Any] | None = None,
    pause_between_scenes: float = 0.5,
    merge_audio: bool = True,
    output_dir: str | None = None,
    merged_output_path: str | None = None,
    timeout_seconds: float = 600.0,
) -> dict[str, Any]:
    """Split a long script into scenes, generate TTS per scene, and optionally merge into one MP3.

    Mirrors the Vibi UI 'Split Scenes' workflow. Pass either `scenes` (list of strings),
    `text`, or `input_file_path` (split by `delimiter` or blank lines if delimiter is absent).
    """
    client = _get_client()
    if scenes is not None:
        scene_list = [s.strip() for s in scenes if s and s.strip()]
    else:
        raw_text, _ = _read_text_input(text, input_file_path)
        scene_list = split_script_into_scenes(raw_text, delimiter=delimiter)

    if not scene_list:
        raise ValueError("No non-empty scenes found to generate.")

    job_id = uuid.uuid4().hex[:8]
    target_dir = (
        _validate_local_output_path(output_dir, client.output_dir)
        if output_dir
        else (client.output_dir / f"scenes_{job_id}").resolve()
    )
    prevalidated_merged_dest = (
        _validate_local_output_path(merged_output_path, client.output_dir)
        if merge_audio and merged_output_path
        else None
    )
    target_dir.mkdir(parents=True, exist_ok=True)

    scene_results: list[dict[str, Any]] = []
    clips_to_merge: list[tuple[Path, float]] = []

    for idx, scene_text in enumerate(scene_list, start=1):
        accepted = await client.create_tts(
            voice_id=voice_id,
            text=scene_text,
            language_code=language_code,
            provider=provider,
            model_id=model_id,
            voice_settings=voice_settings,
            export_transcript=False,
        )
        task_id = client.extract_task_id(accepted)
        task = await client.poll_task(
            lambda tid=task_id: client.get_tts_history_detail(tid),
            timeout=timeout_seconds,
        )
        scene_path = target_dir / f"scene_{idx:03d}_{task_id}.mp3"
        downloaded = await _download_tts_result(client, task, scene_path)
        if "audio_file" in downloaded:
            clips_to_merge.append((Path(downloaded["audio_file"]), pause_between_scenes))
        scene_results.append(
            {
                "scene_index": idx,
                "task_id": task_id,
                "text": scene_text,
                "credits_deducted": task.get("credits_deducted"),
                "downloaded_files": downloaded,
            }
        )

    merged_file: str | None = None
    if merge_audio and clips_to_merge:
        merged_dest = prevalidated_merged_dest or (target_dir / f"scenes_merged_{job_id}.mp3").resolve()
        merged_file = str(concat_audio_with_pauses(clips_to_merge, merged_dest))

    return {
        "scene_count": len(scene_results),
        "output_dir": str(target_dir),
        "merged_audio_file": merged_file,
        "scenes": scene_results,
    }


_SUPPORTED_SRT_PROVIDERS = {"elevenlabs", "minimax", "capcut"}


@mcp.tool(annotations=_GENERATION)
async def srt_to_speech(
    voice_id: str,
    language_code: str,
    srt_file_path: str | None = None,
    srt_content: str | None = None,
    mode: str = "native",
    provider: str = "elevenlabs",
    model_id: str | None = None,
    voice_settings: dict[str, Any] | None = None,
    export_transcript: bool = False,
    output_path: str | None = None,
    keep_cue_files: bool = False,
    timeout_seconds: float = 600.0,
    name: str | None = None,
) -> dict[str, Any]:
    """Generate speech audio from an .srt subtitle file or SRT content.

    By default (`mode="native"`), sends the raw SRT directly to Vibi's native SRT-to-Speech
    endpoint (`POST /v1/text-to-speech/{voice_id}`), creating ONE task in Vibi history and
    downloading ONE timestamp-aligned MP3 with no temporary cue files.

    Args:
        voice_id: Target voice ID for the chosen provider.
        language_code: ISO code ('en', 'bn', 'vi', ...) for ElevenLabs/CapCut, or full name for MiniMax.
        srt_file_path: Path to a local .srt file (omit if passing srt_content).
        srt_content: Raw SRT subtitle text (omit if passing srt_file_path).
        mode:
            - 'native' (default): ONE Vibi task, ONE timestamp-aligned MP3 via Vibi's native SRT support.
            - 'continuous': strips SRT timestamps and submits ONE plain-text TTS task.
            - 'local_stitch': explicit opt-in fallback that submits ONE separate Vibi task per cue
              (billed per task) and stitches clips locally with ffmpeg.
        provider: 'elevenlabs' (default), 'minimax', or 'capcut'.
        model_id: Optional model ID (e.g. 'eleven_v4', 'eleven_v3', 'speech-2.8-hd', 'capcut').
        voice_settings: Optional provider-specific voice settings dict.
        export_transcript: Request SRT transcript export alongside audio when supported.
        output_path: Optional Windows destination .mp3 path; omit to save in VIBI_OUTPUT_DIR.
        keep_cue_files: Only used in 'local_stitch' mode to retain per-cue MP3 clips.
        name: Optional task display name in Vibi history.
    """
    client = _get_client()
    normalized_provider = provider.strip().lower()
    if normalized_provider not in _SUPPORTED_SRT_PROVIDERS:
        raise ValueError(
            f"Unsupported provider {provider!r} for srt_to_speech. "
            f"Supported providers: {', '.join(sorted(_SUPPORTED_SRT_PROVIDERS))}."
        )

    source_stem = "srt"
    if srt_file_path:
        path = _validate_input_file_path(srt_file_path, label="srt_file_path")
        raw_srt = path.read_text(encoding="utf-8-sig")
        source_stem = path.stem
    elif srt_content and srt_content.strip():
        raw_srt = srt_content
    else:
        raise ValueError("Provide either 'srt_file_path' or 'srt_content'.")

    normalized_srt = raw_srt.lstrip("\ufeff").strip()
    cues = parse_srt(normalized_srt)
    if not cues:
        raise ValueError("No valid subtitle cues found in SRT input.")

    normalized_mode = mode.strip().lower()

    if normalized_mode == "native":
        # Validate destination before submitting so bad paths fail before spending credits.
        preview_dest = _resolve_output_path(client, output_path, f"{source_stem}_srt.mp3")
        accepted = await client.create_tts(
            voice_id=voice_id,
            text=normalized_srt,
            language_code=language_code,
            provider=normalized_provider,
            model_id=model_id,
            voice_settings=voice_settings,
            export_transcript=export_transcript,
            name=name,
        )
        task_id = client.extract_task_id(accepted)
        task = await client.poll_task(
            lambda: client.get_tts_history_detail(task_id),
            timeout=timeout_seconds,
        )
        dest = (
            preview_dest
            if output_path
            else _resolve_output_path(client, None, f"{source_stem}_{task_id}.mp3")
        )
        downloaded = await _download_tts_result(client, task, dest)
        result_obj = task.get("result") or {}
        audio_url = result_obj.get("audio_url") or task.get("audio_url")
        response: dict[str, Any] = {
            "mode": "native",
            "task_id": task_id,
            "status": task.get("status"),
            "provider": task.get("provider", normalized_provider),
            "model_id": task.get("model_id", model_id),
            "voice_id": task.get("voice_id", voice_id),
            "cue_count": len(cues),
            "audio_url": audio_url,
            "audio_file": downloaded.get("audio_file"),
            "characters_used": task.get("characters_used"),
            "credits_deducted": task.get("credits_deducted"),
        }
        if "srt_file" in downloaded:
            response["srt_file"] = downloaded["srt_file"]
        return response

    if normalized_mode == "continuous":
        preview_dest = _resolve_output_path(client, output_path, f"{source_stem}_continuous.mp3")
        joined_text = srt_to_plain_text(cues)
        accepted = await client.create_tts(
            voice_id=voice_id,
            text=joined_text,
            language_code=language_code,
            provider=normalized_provider,
            model_id=model_id,
            voice_settings=voice_settings,
            export_transcript=export_transcript,
            name=name,
        )
        task_id = client.extract_task_id(accepted)
        task = await client.poll_task(
            lambda: client.get_tts_history_detail(task_id),
            timeout=timeout_seconds,
        )
        dest = (
            preview_dest
            if output_path
            else _resolve_output_path(client, None, f"{source_stem}_{task_id}.mp3")
        )
        downloaded = await _download_tts_result(client, task, dest)
        result_obj = task.get("result") or {}
        audio_url = result_obj.get("audio_url") or task.get("audio_url")
        return {
            "mode": "continuous",
            "task_id": task_id,
            "status": task.get("status"),
            "provider": task.get("provider", normalized_provider),
            "model_id": task.get("model_id", model_id),
            "voice_id": task.get("voice_id", voice_id),
            "cue_count": len(cues),
            "audio_url": audio_url,
            "audio_file": downloaded.get("audio_file"),
            "characters_used": task.get("characters_used"),
            "credits_deducted": task.get("credits_deducted"),
        }

    if normalized_mode != "local_stitch":
        raise ValueError(
            "mode must be 'native' (default, single Vibi task), 'continuous', "
            "or 'local_stitch' (opt-in multi-task fallback)."
        )

    dest = _resolve_output_path(client, output_path, f"{source_stem}_local_stitch.mp3")
    job_id = uuid.uuid4().hex[:8]
    cue_dir = (client.output_dir / f"srt_cues_{job_id}").resolve()
    cue_dir.mkdir(parents=True, exist_ok=True)
    timed_clips: list[tuple[int, Path]] = []
    cue_records: list[dict[str, Any]] = []

    try:
        for cue in cues:
            accepted = await client.create_tts(
                voice_id=voice_id,
                text=cue.text,
                language_code=language_code,
                provider=normalized_provider,
                model_id=model_id,
                voice_settings=voice_settings,
                export_transcript=False,
            )
            task_id = client.extract_task_id(accepted)
            task = await client.poll_task(
                lambda tid=task_id: client.get_tts_history_detail(tid),
                timeout=timeout_seconds,
            )
            clip_path = cue_dir / f"cue_{cue.index:04d}_{task_id}.mp3"
            downloaded = await _download_tts_result(client, task, clip_path)
            if "audio_file" not in downloaded:
                raise VibiAPIError(500, f"Cue {cue.index} completed without audio_url", task)
            saved_clip = Path(downloaded["audio_file"])
            timed_clips.append((cue.start_ms, saved_clip))
            cue_records.append(
                {
                    "index": cue.index,
                    "start_ms": cue.start_ms,
                    "end_ms": cue.end_ms,
                    "text": cue.text,
                    "task_id": task_id,
                    "audio_file": str(saved_clip) if keep_cue_files else None,
                }
            )

        final_dest = (
            dest
            if output_path
            else _resolve_output_path(client, None, f"{source_stem}_local_stitch_{job_id}.mp3")
        )
        stitched = stitch_timed_audio(timed_clips, final_dest)
    finally:
        if not keep_cue_files and cue_dir.exists():
            for child in cue_dir.iterdir():
                child.unlink(missing_ok=True)
            cue_dir.rmdir()

    return {
        "mode": "local_stitch",
        "cue_count": len(cues),
        "audio_file": str(stitched),
        "cues": cue_records,
    }


@mcp.tool(annotations=_READ_ONLY)
async def get_tts_history(page: int = 0, page_size: int = 30) -> dict[str, Any]:
    """List text-to-speech and dialogue tasks across all providers."""
    return await _get_client().get_tts_history(page=page, page_size=page_size)


@mcp.tool(annotations=_READ_ONLY)
async def get_tts_task(
    task_id: str,
    download: bool = False,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Get details/status of a TTS or dialogue task, optionally downloading its output files."""
    client = _get_client()
    preview_dest = (
        _validate_local_output_path(output_path, client.output_dir)
        if download and output_path
        else None
    )
    task = await client.get_tts_history_detail(task_id)
    if download and str(task.get("status", "")).lower() == "completed":
        dest = preview_dest or _resolve_output_path(client, None, f"tts_{task_id}.mp3")
        task["downloaded_files"] = await _download_tts_result(client, task, dest)
    return task


@mcp.tool(annotations=_GENERATION)
async def retry_tts_task(
    task_id: str,
    wait: bool = True,
    output_path: str | None = None,
    timeout_seconds: float = 600.0,
) -> dict[str, Any]:
    """Retry a failed or completed TTS, SRT, or dialogue task."""
    client = _get_client()
    preview_dest = (
        _validate_local_output_path(output_path, client.output_dir) if output_path else None
    )
    accepted = await client.retry_tts_task(task_id)
    if not wait:
        return accepted
    new_id = client.extract_task_id(accepted)
    task = await client.poll_task(
        lambda: client.get_tts_history_detail(new_id),
        timeout=timeout_seconds,
    )
    dest = preview_dest or _resolve_output_path(client, None, f"tts_{new_id}.mp3")
    downloaded = await _download_tts_result(client, task, dest)
    return {**task, "downloaded_files": downloaded}


@mcp.tool(annotations=_DESTRUCTIVE)
async def delete_tts_task(task_id: str) -> dict[str, Any]:
    """Delete a TTS or dialogue task from history."""
    return await _get_client().delete_tts_task(task_id)


# ── Multi-Speaker Dialogue ───────────────────────────────────────────────────


@mcp.tool(annotations=_GENERATION)
async def create_dialogue(
    speakers: dict[str, dict[str, Any]],
    text: str | None = None,
    script_file_path: str | None = None,
    pause_between_turns: float = 0.0,
    output_path: str | None = None,
    wait: bool = True,
    timeout_seconds: float = 600.0,
) -> dict[str, Any]:
    """Generate a multi-speaker dialogue audio track from 'SpeakerName: text' lines.

    Args:
        speakers: Mapping of speaker name -> {provider, voice_id, model_id, language_code, voice_settings?}.
                  At least 2 speakers are required and names must match the script.
        text: Dialogue script text (omit if passing script_file_path).
        script_file_path: Optional local .txt/.md script file path.
        pause_between_turns: Silence in seconds between turns (0 to 3).
        output_path: Optional destination .mp3 path; omit to save in VIBI_OUTPUT_DIR.
    """
    client = _get_client()
    script_text, source_path = _read_text_input(text, script_file_path, label="text")
    preview_dest = (
        _validate_local_output_path(output_path, client.output_dir) if output_path else None
    )

    accepted = await client.create_dialogue(
        text=script_text,
        speakers=speakers,
        pause_between_turns=pause_between_turns,
    )
    task_id = client.extract_task_id(accepted)
    if not wait:
        return accepted

    task = await client.poll_task(
        lambda: client.get_tts_history_detail(task_id),
        timeout=timeout_seconds,
    )
    default_name = f"{source_path.stem}_{task_id}.mp3" if source_path else f"dialogue_{task_id}.mp3"
    dest = preview_dest or _resolve_output_path(client, None, default_name)
    downloaded = await _download_tts_result(client, task, dest)
    return {**task, "downloaded_files": downloaded}


# ── AI Dubbing (Video & Audio) ───────────────────────────────────────────────


@mcp.tool(annotations=_GENERATION)
async def dub_media(
    file_path: str,
    source_language: str,
    target_language: str,
    voice_id: str,
    provider: str = "minimax",
    output_path: str | None = None,
    wait: bool = True,
    timeout_seconds: float = 1800.0,
) -> dict[str, Any]:
    """Upload a local video or audio file (mp4, mov, mp3, wav, aac, m4a; up to 2GB) and dub it.

    Automatically handles the 3-step chunked upload (init -> chunk -> complete), polls until
    done, and downloads both the dubbed video/audio and translated .srt subtitles.
    Costs 50 credits per second of source duration.
    """
    client = _get_client()
    source = _validate_input_file_path(file_path, label="file_path")
    preview_dest = (
        _validate_local_output_path(output_path, client.output_dir) if output_path else None
    )
    accepted = await client.dubbing_upload_file_and_start(
        file_path=source,
        source_language=source_language,
        target_language=target_language,
        voice_id=voice_id,
        provider=provider,
    )
    task_id = client.extract_task_id(accepted)

    if not wait:
        return accepted

    task = await client.poll_task(
        lambda: client.get_dubbing_history_detail(task_id),
        interval=3.0,
        timeout=timeout_seconds,
    )
    result = task.get("result") or {}
    downloaded: dict[str, str] = {}

    audio_url = result.get("audio_url")
    if audio_url:
        ext = Path(audio_url.split("?")[0]).suffix or (
            ".mp4" if source.suffix.lower() in {".mp4", ".mov"} else ".mp3"
        )
        default_name = f"{source.stem}_{target_language}_{task_id}{ext}"
        dest = preview_dest or _resolve_output_path(client, None, default_name)
        downloaded["media_file"] = str(await client.download_file(audio_url, dest))

    srt_url = result.get("srt_url")
    if srt_url:
        srt_dest = (
            Path(downloaded["media_file"]).with_suffix(f".{target_language}.srt")
            if "media_file" in downloaded
            else _resolve_output_path(client, None, f"{source.stem}_{target_language}_{task_id}.srt")
        )
        downloaded["srt_file"] = str(await client.download_file(srt_url, srt_dest))

    return {**task, "downloaded_files": downloaded}


@mcp.tool(annotations=_READ_ONLY)
async def get_dubbing_history(page: int = 0, page_size: int = 30) -> dict[str, Any]:
    """List AI dubbing tasks, newest first."""
    return await _get_client().get_dubbing_history(page=page, page_size=page_size)


@mcp.tool(annotations=_READ_ONLY)
async def get_dubbing_task(
    task_id: str,
    download: bool = False,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Get details of an AI dubbing task, optionally downloading finished media & SRT files."""
    client = _get_client()
    preview_dest = (
        _validate_local_output_path(output_path, client.output_dir)
        if download and output_path
        else None
    )
    task = await client.get_dubbing_history_detail(task_id)
    if download and str(task.get("status", "")).lower() == "completed":
        result = task.get("result") or {}
        downloaded: dict[str, str] = {}
        if result.get("audio_url"):
            ext = Path(result["audio_url"].split("?")[0]).suffix or ".mp4"
            dest = preview_dest or _resolve_output_path(client, None, f"dub_{task_id}{ext}")
            downloaded["media_file"] = str(await client.download_file(result["audio_url"], dest))
        if result.get("srt_url"):
            srt_dest = (
                Path(downloaded["media_file"]).with_suffix(".srt")
                if "media_file" in downloaded
                else _resolve_output_path(client, None, f"dub_{task_id}.srt")
            )
            downloaded["srt_file"] = str(await client.download_file(result["srt_url"], srt_dest))
        task["downloaded_files"] = downloaded
    return task


@mcp.tool(annotations=_GENERATION)
async def retry_dubbing_task(
    task_id: str,
    wait: bool = True,
    output_path: str | None = None,
    timeout_seconds: float = 1800.0,
) -> dict[str, Any]:
    """Retry a completed or failed AI dubbing task from its stored source."""
    client = _get_client()
    preview_dest = (
        _validate_local_output_path(output_path, client.output_dir) if output_path else None
    )
    accepted = await client.retry_dubbing_task(task_id)
    if not wait:
        return accepted
    new_id = client.extract_task_id(accepted)
    task = await client.poll_task(
        lambda: client.get_dubbing_history_detail(new_id),
        interval=3.0,
        timeout=timeout_seconds,
    )
    result = task.get("result") or {}
    downloaded: dict[str, str] = {}
    if result.get("audio_url"):
        ext = Path(result["audio_url"].split("?")[0]).suffix or ".mp4"
        dest = preview_dest or _resolve_output_path(client, None, f"dub_{new_id}{ext}")
        downloaded["media_file"] = str(await client.download_file(result["audio_url"], dest))
    if result.get("srt_url"):
        srt_dest = (
            Path(downloaded["media_file"]).with_suffix(".srt")
            if "media_file" in downloaded
            else _resolve_output_path(client, None, f"dub_{new_id}.srt")
        )
        downloaded["srt_file"] = str(await client.download_file(result["srt_url"], srt_dest))
    return {**task, "downloaded_files": downloaded}


@mcp.tool(annotations=_DESTRUCTIVE)
async def delete_dubbing_task(task_id: str) -> dict[str, Any]:
    """Delete an AI dubbing task and its stored files."""
    return await _get_client().delete_dubbing_task(task_id)


# ── Speech-to-Text ───────────────────────────────────────────────────────────


@mcp.tool(annotations=_GENERATION)
async def speech_to_text(
    file_path: str,
    language_code: str,
    timestamps_granularity: str = "word",
    diarize: bool = False,
    num_speakers: int | None = None,
    diarization_threshold: float | None = None,
    tag_audio_events: bool = True,
    no_verbatim: bool = False,
    temperature: float | None = None,
    seed: int | None = None,
    file_format: str = "other",
    use_multi_channel: bool = False,
    keyterms: list[str] | None = None,
    entity_detection: list[str] | None = None,
    entity_redaction: list[str] | None = None,
    entity_redaction_mode: str | None = None,
    additional_formats: list[str] | None = None,
    output_dir: str | None = None,
    wait: bool = True,
    timeout_seconds: float = 900.0,
) -> dict[str, Any]:
    """Transcribe a local audio/video file (max 90MB) using ElevenLabs Scribe v2.

    Supports speaker diarization, keyterms, entity detection/redaction, and exporting
    additional formats ('srt', 'txt', 'docx', 'html', 'pdf', 'segmented_json').
    When wait=True, any returned additional_formats are saved to disk automatically.
    """
    client = _get_client()
    source = _validate_input_file_path(file_path, label="file_path")
    export_dir = (
        _validate_local_output_path(output_dir, client.output_dir)
        if output_dir
        else client.output_dir.resolve()
    )
    accepted = await client.create_speech_to_text(
        file_path=source,
        language_code=language_code,
        timestamps_granularity=timestamps_granularity,
        diarize=diarize,
        num_speakers=num_speakers,
        diarization_threshold=diarization_threshold,
        tag_audio_events=tag_audio_events,
        no_verbatim=no_verbatim,
        temperature=temperature,
        seed=seed,
        file_format=file_format,
        use_multi_channel=use_multi_channel,
        keyterms=keyterms,
        entity_detection=entity_detection,
        entity_redaction=entity_redaction,
        entity_redaction_mode=entity_redaction_mode,
        additional_formats=additional_formats,
    )
    task_id = client.extract_task_id(accepted)
    if not wait:
        return accepted

    task = await client.poll_task(
        lambda: client.get_transcription(task_id),
        interval=2.0,
        timeout=timeout_seconds,
    )
    saved_exports: dict[str, str] = {}
    result = task.get("result") or {}
    export_dir.mkdir(parents=True, exist_ok=True)

    for fmt in result.get("additional_formats") or []:
        ext = str(fmt.get("file_extension", "")).lstrip(".")
        content = fmt.get("content")
        if not ext or content is None:
            continue
        dest = export_dir / f"{source.stem}_{task_id}.{ext}"
        if fmt.get("is_base64_encoded") or isinstance(content, str) and ext in {"docx", "pdf"}:
            try:
                dest.write_bytes(base64.b64decode(content))
            except Exception:
                dest.write_text(str(content), encoding="utf-8")
        else:
            dest.write_text(str(content), encoding="utf-8")
        saved_exports[ext] = str(dest)

    return {**task, "saved_exports": saved_exports}


@mcp.tool(annotations=_READ_ONLY)
async def get_transcription(task_id: str) -> dict[str, Any]:
    """Get/poll a speech-to-text transcription task by task_id."""
    return await _get_client().get_transcription(task_id)


@mcp.tool(annotations=_READ_ONLY)
async def list_transcriptions(page: int = 0, page_size: int = 30) -> dict[str, Any]:
    """List speech-to-text transcription jobs (without full transcript bodies)."""
    return await _get_client().list_transcriptions(page=page, page_size=page_size)


@mcp.tool(annotations=_DESTRUCTIVE)
async def delete_transcription(task_id: str) -> dict[str, Any]:
    """Delete a completed/failed transcription and its stored audio."""
    return await _get_client().delete_transcription(task_id)


# ── Voice Changer (Speech-to-Speech) ─────────────────────────────────────────


@mcp.tool(annotations=_GENERATION)
async def voice_changer(
    audio_file_path: str,
    voice_id: str,
    model_id: str = "eleven_multilingual_sts_v2",
    remove_background_noise: bool = False,
    voice_settings: dict[str, Any] | None = None,
    output_path: str | None = None,
    wait: bool = True,
    timeout_seconds: float = 600.0,
) -> dict[str, Any]:
    """Convert an audio recording (max 50MB, max 5min) to a different ElevenLabs voice."""
    client = _get_client()
    source = _validate_input_file_path(audio_file_path, label="audio_file_path")
    preview_dest = (
        _validate_local_output_path(output_path, client.output_dir) if output_path else None
    )
    accepted = await client.create_voice_changer(
        audio_file_path=source,
        voice_id=voice_id,
        model_id=model_id,
        remove_background_noise=remove_background_noise,
        voice_settings=voice_settings,
    )
    task_id = client.extract_task_id(accepted)
    if not wait:
        return accepted

    task = await client.poll_task(
        lambda: client.get_voice_changer_history_detail(task_id),
        timeout=timeout_seconds,
    )
    dest = preview_dest or _resolve_output_path(client, None, f"{source.stem}_vc_{task_id}.mp3")
    downloaded = await _download_tts_result(client, task, dest)
    return {**task, "downloaded_files": downloaded}


@mcp.tool(annotations=_READ_ONLY)
async def get_voice_changer_history(page: int = 0, page_size: int = 30) -> dict[str, Any]:
    """List voice changer tasks for the authenticated user."""
    return await _get_client().get_voice_changer_history(page=page, page_size=page_size)


@mcp.tool(annotations=_READ_ONLY)
async def get_voice_changer_history_detail(
    task_id: str,
    download: bool = False,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Get details of a voice changer task, optionally downloading the converted audio."""
    client = _get_client()
    preview_dest = (
        _validate_local_output_path(output_path, client.output_dir)
        if download and output_path
        else None
    )
    task = await client.get_voice_changer_history_detail(task_id)
    if download and str(task.get("status", "")).lower() == "completed":
        dest = preview_dest or _resolve_output_path(client, None, f"vc_{task_id}.mp3")
        task["downloaded_files"] = await _download_tts_result(client, task, dest)
    return task


@mcp.tool(annotations=_GENERATION)
async def retry_voice_changer_task(
    task_id: str,
    wait: bool = True,
    output_path: str | None = None,
    timeout_seconds: float = 600.0,
) -> dict[str, Any]:
    """Retry a failed or completed voice changer task."""
    client = _get_client()
    preview_dest = (
        _validate_local_output_path(output_path, client.output_dir) if output_path else None
    )
    accepted = await client.retry_voice_changer_task(task_id)
    if not wait:
        return accepted
    new_id = client.extract_task_id(accepted)
    task = await client.poll_task(
        lambda: client.get_voice_changer_history_detail(new_id),
        timeout=timeout_seconds,
    )
    dest = preview_dest or _resolve_output_path(client, None, f"vc_{new_id}.mp3")
    downloaded = await _download_tts_result(client, task, dest)
    return {**task, "downloaded_files": downloaded}


@mcp.tool(annotations=_DESTRUCTIVE)
async def delete_voice_changer_task(task_id: str) -> dict[str, Any]:
    """Delete a voice changer task and its associated audio files."""
    return await _get_client().delete_voice_changer_task(task_id)


# ── CLI Entrypoint ───────────────────────────────────────────────────────────


async def _run_check() -> int:
    client = _get_client()
    if not client.api_key:
        print("ERROR: VIBI_API_KEY is not set in .env or environment.", file=sys.stderr)
        return 1
    try:
        me = await client.get_me()
    except VibiAPIError as exc:
        print(f"ERROR: Vibi API check failed ({exc.status_code}): {exc.message}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"ERROR: Could not reach Vibi API: {exc}", file=sys.stderr)
        return 1

    name = me.get("name") or me.get("email") or "User"
    credits = me.get("credit_balance", "unknown")
    print(f"Connected to Vibi Pro as {name} (credits: {credits})", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Vibi Pro Audio MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http", "sse"],
        default="stdio",
        help="MCP transport protocol (default: stdio for Claude Desktop / Claude Code).",
    )
    parser.add_argument(
        "--host",
        default=os.getenv("VIBI_MCP_HOST", "127.0.0.1"),
        help="Bind host for streamable-http/sse transports (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.getenv("VIBI_MCP_PORT", "8765")),
        help="Bind port for streamable-http/sse transports (default: 8765).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify VIBI_API_KEY against GET /v1/auth/me and exit.",
    )
    args = parser.parse_args(argv)

    if args.check:
        return asyncio.run(_run_check())

    if args.transport == "stdio":
        logger.info("Starting Vibi Pro MCP server on stdio transport")
        mcp.run(transport="stdio")
    else:
        logger.info(
            "Starting Vibi Pro MCP server on %s at http://%s:%d",
            args.transport,
            args.host,
            args.port,
        )
        mcp.run(transport=args.transport, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
