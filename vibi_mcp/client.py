"""Async HTTP client for all 35 documented Vibi Pro API endpoints."""

from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.vibi.pro"
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent.parent / "output"


class VibiAPIError(Exception):
    """Raised when the Vibi Pro API returns an error or configuration is invalid."""

    def __init__(
        self,
        status_code: int,
        message: str,
        payload: Any = None,
    ) -> None:
        self.status_code = status_code
        self.message = message
        self.payload = payload
        super().__init__(f"Vibi API error ({status_code}): {message}")


class VibiClient:
    """Async client wrapping the Vibi Pro REST API."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        bearer_token: str | None = None,
        output_dir: str | Path | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.getenv("VIBI_API_KEY", "")).strip()
        self.base_url = (
            base_url if base_url is not None else os.getenv("VIBI_BASE_URL", DEFAULT_BASE_URL)
        ).rstrip("/")
        self.bearer_token = (
            bearer_token if bearer_token is not None else os.getenv("VIBI_BEARER_TOKEN", "")
        ).strip()
        raw_out = output_dir if output_dir is not None else os.getenv("VIBI_OUTPUT_DIR", "")
        self.output_dir = Path(raw_out).expanduser() if raw_out else DEFAULT_OUTPUT_DIR
        self._transport = transport

    def _build_client(self, timeout: float = 120.0) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {
            "base_url": self.base_url,
            "timeout": httpx.Timeout(timeout, connect=30.0),
            "follow_redirects": True,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.AsyncClient(**kwargs)

    def _auth_headers(self, auth_mode: str) -> dict[str, str]:
        if auth_mode == "api_key":
            if not self.api_key:
                raise VibiAPIError(
                    401,
                    "VIBI_API_KEY is not configured. Set it in .env or Claude Desktop MCP config.",
                )
            return {"xi-api-key": self.api_key}
        if auth_mode == "bearer":
            if not self.bearer_token:
                raise VibiAPIError(
                    401,
                    "VIBI_BEARER_TOKEN is not configured. BearerAuth is required for /v1/api-keys endpoints.",
                )
            return {"Authorization": f"Bearer {self.bearer_token}"}
        raise ValueError(f"Unsupported auth_mode: {auth_mode}")

    @staticmethod
    def _extract_error_message(response: httpx.Response) -> tuple[str, Any]:
        try:
            payload = response.json()
        except Exception:
            text = response.text.strip()
            return (text or response.reason_phrase or "HTTP error"), text

        if isinstance(payload, dict):
            msg = (
                payload.get("detail_error")
                or payload.get("message")
                or payload.get("error")
                or payload.get("detail")
            )
            if response.status_code == 402 and "required" in payload:
                msg = f"{msg or 'insufficient credits'} (required: {payload['required']})"
            if msg:
                return str(msg), payload
        return json.dumps(payload), payload

    async def _request(
        self,
        method: str,
        path: str,
        *,
        auth_mode: str = "api_key",
        params: Any = None,
        json_body: Any = None,
        data: Any = None,
        files: Any = None,
        timeout: float = 120.0,
    ) -> Any:
        headers = self._auth_headers(auth_mode)
        async with self._build_client(timeout=timeout) as client:
            response = await client.request(
                method,
                path,
                headers=headers,
                params=params,
                json=json_body,
                data=data,
                files=files,
            )

        if response.status_code >= 400:
            message, payload = self._extract_error_message(response)
            raise VibiAPIError(response.status_code, message, payload)

        if not response.content:
            return {}
        try:
            return response.json()
        except Exception:
            return {"raw": response.text}

    async def download_file(self, url: str, dest_path: str | Path) -> Path:
        """Stream-download a generated media or subtitle file to disk."""
        target = Path(dest_path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        headers = {"xi-api-key": self.api_key} if self.api_key else {}

        async with self._build_client(timeout=300.0) as client:
            async with client.stream("GET", url, headers=headers) as response:
                if response.status_code >= 400:
                    await response.aread()
                    message, payload = self._extract_error_message(response)
                    raise VibiAPIError(response.status_code, message, payload)
                with target.open("wb") as fh:
                    async for chunk in response.aiter_bytes(chunk_size=65536):
                        if chunk:
                            fh.write(chunk)
        return target

    async def poll_task(
        self,
        fetch_fn: Callable[[], Awaitable[dict[str, Any]]],
        *,
        interval: float = 2.0,
        timeout: float = 600.0,
        done_statuses: tuple[str, ...] = ("completed", "done"),
        fail_statuses: tuple[str, ...] = ("failed",),
    ) -> dict[str, Any]:
        """Poll an async task endpoint until it reaches a terminal status."""
        deadline = time.monotonic() + timeout
        while True:
            task = await fetch_fn()
            status = str(task.get("status", "")).lower()
            if status in done_statuses:
                return task
            if status in fail_statuses:
                err = task.get("detail_error") or task.get("error") or "Task failed"
                raise VibiAPIError(500, f"Task failed: {err}", task)
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Timed out after {timeout:.0f}s waiting for task (last status={status!r})"
                )
            await asyncio.sleep(interval)

    @staticmethod
    def _clean_params(params: dict[str, Any]) -> list[tuple[str, str]]:
        cleaned: list[tuple[str, str]] = []
        for key, value in params.items():
            if value is None:
                continue
            if isinstance(value, (list, tuple)):
                for item in value:
                    if item is not None:
                        cleaned.append((key, str(item)))
            else:
                cleaned.append((key, str(value)))
        return cleaned

    @staticmethod
    def _guess_mime(file_path: Path, default: str = "application/octet-stream") -> str:
        mime, _ = mimetypes.guess_type(str(file_path))
        return mime or default

    @staticmethod
    def extract_task_id(payload: dict[str, Any]) -> str:
        task_id = payload.get("task_id") or payload.get("id")
        if not task_id:
            raise VibiAPIError(500, "API response missing task id", payload)
        return str(task_id)

    # ── 1. Auth & API Keys ───────────────────────────────────────────────────

    async def get_me(self) -> dict[str, Any]:
        """GET /v1/auth/me"""
        return await self._request("GET", "/v1/auth/me")

    async def get_api_key(self) -> dict[str, Any]:
        """GET /v1/api-keys (BearerAuth)"""
        return await self._request("GET", "/v1/api-keys", auth_mode="bearer")

    async def regenerate_api_key(self) -> dict[str, Any]:
        """POST /v1/api-keys/regenerate (BearerAuth)"""
        return await self._request("POST", "/v1/api-keys/regenerate", auth_mode="bearer")

    # ── 2. Models & Languages ────────────────────────────────────────────────

    async def get_models(self, provider: str | None = None) -> Any:
        """GET /v1/models"""
        params = self._clean_params({"provider": provider})
        return await self._request("GET", "/v1/models", params=params or None)

    async def get_languages(self, provider: str | None = None) -> Any:
        """GET /v1/languages"""
        params = self._clean_params({"provider": provider})
        return await self._request("GET", "/v1/languages", params=params or None)

    # ── 3. Voices ────────────────────────────────────────────────────────────

    async def list_default_voices(
        self,
        *,
        page_size: int = 30,
        search: str | None = None,
    ) -> dict[str, Any]:
        """GET /v1/default-voices"""
        params = self._clean_params({"page_size": page_size, "search": search})
        return await self._request("GET", "/v1/default-voices", params=params)

    async def list_shared_voices(
        self,
        *,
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
        """GET /v1/shared-voices"""
        params = self._clean_params(
            {
                "page_size": page_size,
                "page": page,
                "search": search,
                "sort": sort,
                "category": category,
                "gender": gender,
                "age": age,
                "accent": accent,
                "required_languages": required_languages,
                "use_cases[]": use_cases,
            }
        )
        return await self._request("GET", "/v1/shared-voices", params=params)

    async def list_minimax_system_voices(
        self,
        *,
        page: int = 1,
        page_size: int = 30,
        search: str | None = None,
        gender: str | None = None,
        language: str | None = None,
        accent: str | None = None,
        age: str | None = None,
        use_cases: str | None = None,
    ) -> dict[str, Any]:
        """GET /v1/minimax/system-voices"""
        params = self._clean_params(
            {
                "page": page,
                "page_size": page_size,
                "search": search,
                "gender": gender,
                "language": language,
                "accent": accent,
                "age": age,
                "use_cases": use_cases,
            }
        )
        return await self._request("GET", "/v1/minimax/system-voices", params=params)

    async def list_capcut_system_voices(
        self,
        *,
        page: int = 1,
        page_size: int = 30,
        search: str | None = None,
        language: str | None = None,
        gender: str | None = None,
        age: str | None = None,
        emotion: str | None = None,
        accent: str | None = None,
    ) -> dict[str, Any]:
        """GET /v1/capcut/system-voices"""
        params = self._clean_params(
            {
                "page": page,
                "page_size": page_size,
                "search": search,
                "language": language,
                "gender": gender,
                "age": age,
                "emotion": emotion,
                "accent": accent,
            }
        )
        return await self._request("GET", "/v1/capcut/system-voices", params=params)

    # ── 4. MiniMax Cloned Voices ─────────────────────────────────────────────

    async def list_minimax_cloned_voices(self) -> dict[str, Any]:
        """GET /v1/minimax/voices"""
        return await self._request("GET", "/v1/minimax/voices")

    async def clone_minimax_voice(
        self,
        file_path: str | Path,
        voice_name: str,
        *,
        language_tag: str = "English",
        gender: str = "Male",
        need_noise_reduction: bool = True,
        preview_text: str = "Hello",
    ) -> dict[str, Any]:
        """POST /v1/minimax/voices/clone"""
        path = Path(file_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Voice clone sample file not found: {path}")

        form_data = {
            "voice_name": voice_name,
            "language_tag": language_tag,
            "gender": gender,
            "need_noise_reduction": "true" if need_noise_reduction else "false",
            "preview_text": preview_text,
        }
        mime = self._guess_mime(path)
        with path.open("rb") as fh:
            return await self._request(
                "POST",
                "/v1/minimax/voices/clone",
                data=form_data,
                files={"file": (path.name, fh, mime)},
                timeout=300.0,
            )

    async def delete_minimax_cloned_voice(self, voice_id: str) -> dict[str, Any]:
        """DELETE /v1/minimax/voices/{id}"""
        return await self._request("DELETE", f"/v1/minimax/voices/{voice_id}")

    async def retry_minimax_voice_clone(self, voice_id: str) -> dict[str, Any]:
        """POST /v1/minimax/voices/{voice_id}/retry"""
        return await self._request("POST", f"/v1/minimax/voices/{voice_id}/retry")

    # ── 5. Text-to-Speech, Dialogue & History ────────────────────────────────

    async def create_tts(
        self,
        voice_id: str,
        text: str,
        language_code: str,
        *,
        provider: str = "elevenlabs",
        model_id: str | None = None,
        voice_settings: dict[str, Any] | None = None,
        export_transcript: bool = False,
        name: str | None = None,
    ) -> dict[str, Any]:
        """POST /v1/text-to-speech/{voice_id}"""
        body: dict[str, Any] = {
            "text": text,
            "provider": provider,
            "language_code": language_code,
            "export_transcript": export_transcript,
        }
        if model_id is not None:
            body["model_id"] = model_id
        if voice_settings is not None:
            body["voice_settings"] = voice_settings
        if name is not None:
            body["name"] = name
        return await self._request(
            "POST",
            f"/v1/text-to-speech/{voice_id}",
            json_body=body,
        )

    async def create_dialogue(
        self,
        text: str,
        speakers: dict[str, dict[str, Any]],
        *,
        pause_between_turns: float = 0.0,
    ) -> dict[str, Any]:
        """POST /v1/dialogue"""
        body: dict[str, Any] = {
            "text": text,
            "speakers": speakers,
            "pause_between_turns": pause_between_turns,
        }
        return await self._request("POST", "/v1/dialogue", json_body=body)

    async def get_tts_history(self, *, page: int = 0, page_size: int = 30) -> dict[str, Any]:
        """GET /v1/history"""
        params = self._clean_params({"page": page, "page_size": page_size})
        return await self._request("GET", "/v1/history", params=params)

    async def get_tts_history_detail(self, task_id: str) -> dict[str, Any]:
        """GET /v1/history/{id}"""
        return await self._request("GET", f"/v1/history/{task_id}")

    async def retry_tts_task(self, task_id: str) -> dict[str, Any]:
        """POST /v1/history/{id}/retry"""
        return await self._request("POST", f"/v1/history/{task_id}/retry")

    async def delete_tts_task(self, task_id: str) -> dict[str, Any]:
        """DELETE /v1/history/{id}"""
        return await self._request("DELETE", f"/v1/history/{task_id}")

    # ── 6. AI Dubbing ────────────────────────────────────────────────────────

    async def dubbing_upload_init(self) -> dict[str, Any]:
        """POST /v1/aidubbing/upload/init"""
        return await self._request("POST", "/v1/aidubbing/upload/init")

    async def dubbing_upload_chunk(
        self,
        upload_id: str,
        index: int,
        chunk_bytes: bytes,
    ) -> dict[str, Any]:
        """POST /v1/aidubbing/upload/chunk"""
        return await self._request(
            "POST",
            "/v1/aidubbing/upload/chunk",
            data={"upload_id": upload_id, "index": str(index)},
            files={"chunk": (f"part_{index}", chunk_bytes, "application/octet-stream")},
            timeout=300.0,
        )

    async def dubbing_upload_complete(
        self,
        upload_id: str,
        total_chunks: int,
        source_language: str,
        target_language: str,
        voice_id: str,
        *,
        provider: str = "minimax",
        filename: str = "upload",
        content_type: str | None = None,
    ) -> dict[str, Any]:
        """POST /v1/aidubbing/upload/complete (multipart/form-data)"""
        fields: list[tuple[str, tuple[None, str]]] = [
            ("upload_id", (None, upload_id)),
            ("total_chunks", (None, str(total_chunks))),
            ("filename", (None, filename)),
            ("target_language", (None, target_language)),
            ("source_language", (None, source_language)),
            ("provider", (None, provider)),
            ("voice_id", (None, voice_id)),
        ]
        if content_type:
            fields.append(("content_type", (None, content_type)))
        return await self._request(
            "POST",
            "/v1/aidubbing/upload/complete",
            files=fields,
            timeout=180.0,
        )

    async def dubbing_upload_file_and_start(
        self,
        file_path: str | Path,
        source_language: str,
        target_language: str,
        voice_id: str,
        *,
        provider: str = "minimax",
    ) -> dict[str, Any]:
        """Orchestrate 3-step chunked upload: init -> chunk (xN) -> complete."""
        path = Path(file_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Media file not found: {path}")

        session = await self.dubbing_upload_init()
        upload_id = str(session["upload_id"])
        chunk_size = int(session.get("chunk_size", 52_428_800))
        chunk_size = max(1, min(chunk_size, 100 * 1024 * 1024))

        index = 0
        with path.open("rb") as fh:
            while True:
                part = fh.read(chunk_size)
                if not part:
                    break
                try:
                    await self.dubbing_upload_chunk(upload_id, index, part)
                except Exception:
                    # Retry once per chunk as recommended by the chunk upload spec
                    await self.dubbing_upload_chunk(upload_id, index, part)
                index += 1

        if index == 0:
            raise VibiAPIError(400, f"Cannot dub an empty file: {path}")

        mime = self._guess_mime(path)
        return await self.dubbing_upload_complete(
            upload_id=upload_id,
            total_chunks=index,
            source_language=source_language,
            target_language=target_language,
            voice_id=voice_id,
            provider=provider,
            filename=path.name,
            content_type=mime,
        )

    async def get_dubbing_history(self, *, page: int = 0, page_size: int = 30) -> dict[str, Any]:
        """GET /v1/aidubbing/history"""
        params = self._clean_params({"page": page, "page_size": page_size})
        return await self._request("GET", "/v1/aidubbing/history", params=params)

    async def get_dubbing_history_detail(self, task_id: str) -> dict[str, Any]:
        """GET /v1/aidubbing/history/{id}"""
        return await self._request("GET", f"/v1/aidubbing/history/{task_id}")

    async def retry_dubbing_task(self, task_id: str) -> dict[str, Any]:
        """POST /v1/aidubbing/history/{id}/retry"""
        return await self._request("POST", f"/v1/aidubbing/history/{task_id}/retry")

    async def delete_dubbing_task(self, task_id: str) -> dict[str, Any]:
        """DELETE /v1/aidubbing/history/{id}"""
        return await self._request("DELETE", f"/v1/aidubbing/history/{task_id}")

    # ── 7. Speech-to-Text ────────────────────────────────────────────────────

    async def create_speech_to_text(
        self,
        file_path: str | Path,
        language_code: str,
        *,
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
    ) -> dict[str, Any]:
        """POST /v1/speech-to-text"""
        path = Path(file_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Audio/video file not found: {path}")

        form_fields: list[tuple[str, str]] = [
            ("language_code", language_code),
            ("timestamps_granularity", timestamps_granularity),
            ("diarize", "true" if diarize else "false"),
            ("tag_audio_events", "true" if tag_audio_events else "false"),
            ("no_verbatim", "true" if no_verbatim else "false"),
            ("file_format", file_format),
            ("use_multi_channel", "true" if use_multi_channel else "false"),
        ]
        if num_speakers is not None:
            form_fields.append(("num_speakers", str(num_speakers)))
        if diarization_threshold is not None:
            form_fields.append(("diarization_threshold", str(diarization_threshold)))
        if temperature is not None:
            form_fields.append(("temperature", str(temperature)))
        if seed is not None:
            form_fields.append(("seed", str(seed)))
        if entity_redaction_mode is not None:
            form_fields.append(("entity_redaction_mode", entity_redaction_mode))

        for term in keyterms or []:
            form_fields.append(("keyterms", term))
        for ent in entity_detection or []:
            form_fields.append(("entity_detection", ent))
        for red in entity_redaction or []:
            form_fields.append(("entity_redaction", red))
        for fmt in additional_formats or []:
            form_fields.append(("additional_formats", fmt))

        mime = self._guess_mime(path)
        multipart_fields: list[tuple[str, Any]] = [
            (key, (None, val)) for key, val in form_fields
        ]
        with path.open("rb") as fh:
            multipart_fields.append(("file", (path.name, fh, mime)))
            return await self._request(
                "POST",
                "/v1/speech-to-text",
                files=multipart_fields,
                timeout=300.0,
            )

    async def get_transcription(self, task_id: str) -> dict[str, Any]:
        """GET /v1/speech-to-text/{task_id}"""
        return await self._request("GET", f"/v1/speech-to-text/{task_id}")

    async def list_transcriptions(self, *, page: int = 0, page_size: int = 30) -> dict[str, Any]:
        """GET /v1/speech-to-text"""
        params = self._clean_params({"page": page, "page_size": page_size})
        return await self._request("GET", "/v1/speech-to-text", params=params)

    async def delete_transcription(self, task_id: str) -> dict[str, Any]:
        """DELETE /v1/speech-to-text/{task_id}"""
        return await self._request("DELETE", f"/v1/speech-to-text/{task_id}")

    # ── 8. Voice Changer ─────────────────────────────────────────────────────

    async def create_voice_changer(
        self,
        audio_file_path: str | Path,
        voice_id: str,
        *,
        model_id: str = "eleven_multilingual_sts_v2",
        remove_background_noise: bool = False,
        voice_settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """POST /v1/voice-changer"""
        path = Path(audio_file_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Source audio file not found: {path}")

        form_data: dict[str, str] = {
            "voice_id": voice_id,
            "model_id": model_id,
            "remove_background_noise": "true" if remove_background_noise else "false",
        }
        if voice_settings is not None:
            form_data["voice_settings"] = json.dumps(voice_settings)

        mime = self._guess_mime(path)
        with path.open("rb") as fh:
            return await self._request(
                "POST",
                "/v1/voice-changer",
                data=form_data,
                files={"audio": (path.name, fh, mime)},
                timeout=300.0,
            )

    async def get_voice_changer_history(
        self,
        *,
        page: int = 0,
        page_size: int = 30,
    ) -> dict[str, Any]:
        """GET /v1/voice-changer/history"""
        params = self._clean_params({"page": page, "page_size": page_size})
        return await self._request("GET", "/v1/voice-changer/history", params=params)

    async def get_voice_changer_history_detail(self, task_id: str) -> dict[str, Any]:
        """GET /v1/voice-changer/history/{id}"""
        return await self._request("GET", f"/v1/voice-changer/history/{task_id}")

    async def retry_voice_changer_task(self, task_id: str) -> dict[str, Any]:
        """POST /v1/voice-changer/history/{id}/retry"""
        return await self._request("POST", f"/v1/voice-changer/history/{task_id}/retry")

    async def delete_voice_changer_task(self, task_id: str) -> dict[str, Any]:
        """DELETE /v1/voice-changer/history/{id}"""
        return await self._request("DELETE", f"/v1/voice-changer/history/{task_id}")
