"""SRT parsing, scene splitting, and ffmpeg audio stitching helpers."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SRTCue:
    """Represents a single subtitle cue from an SRT file."""

    index: int
    start_ms: int
    end_ms: int
    text: str


_TIMESTAMP_RE = re.compile(
    r"^\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)


def _to_ms(hours: str, minutes: str, seconds: str, millis: str) -> int:
    ms_padded = int(millis.ljust(3, "0")[:3])
    return ((int(hours) * 3600) + (int(minutes) * 60) + int(seconds)) * 1000 + ms_padded


def parse_srt(content: str) -> list[SRTCue]:
    """Parse SRT subtitle text into a sorted list of SRTCue entries."""
    cleaned = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return []

    blocks = re.split(r"\n\s*\n", cleaned)
    cues: list[SRTCue] = []

    for fallback_idx, block in enumerate(blocks, start=1):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue

        ts_line_idx = 0
        cue_index = fallback_idx
        if len(lines) >= 2 and lines[0].isdigit() and _TIMESTAMP_RE.match(lines[1]):
            cue_index = int(lines[0])
            ts_line_idx = 1

        match = _TIMESTAMP_RE.match(lines[ts_line_idx])
        if not match:
            continue

        start_ms = _to_ms(*match.groups()[:4])
        end_ms = _to_ms(*match.groups()[4:])
        text_lines = lines[ts_line_idx + 1 :]
        text = " ".join(text_lines).strip()
        if not text:
            continue
        cues.append(SRTCue(index=cue_index, start_ms=start_ms, end_ms=end_ms, text=text))

    return cues


def srt_to_plain_text(cues: list[SRTCue]) -> str:
    """Join parsed SRT cues into a single plain-text script."""
    return " ".join(cue.text for cue in cues if cue.text).strip()


def split_script_into_scenes(text: str, delimiter: str = "---") -> list[str]:
    """Split a long script into scenes by delimiter, or blank lines if absent."""
    normalized = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []

    if delimiter and delimiter in normalized:
        parts = [part.strip() for part in normalized.split(delimiter)]
    else:
        parts = [part.strip() for part in re.split(r"\n\s*\n", normalized)]

    return [part for part in parts if part]


def get_ffmpeg_exe() -> str:
    """Locate ffmpeg on PATH or fall back to imageio-ffmpeg's bundled binary."""
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe:
            return exe
    except Exception as exc:
        raise RuntimeError(
            "ffmpeg not found on PATH and imageio-ffmpeg failed to provide a binary."
        ) from exc
    raise RuntimeError("ffmpeg executable is not available.")


def _run_ffmpeg(args: list[str]) -> None:
    ffmpeg_exe = get_ffmpeg_exe()
    cmd = [ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error", *args]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed (exit {result.returncode}): {result.stderr.strip()}")


def stitch_timed_audio(clips: list[tuple[int, Path]], output_path: str | Path) -> Path:
    """Place each audio clip at its exact start_ms timestamp and mix to a single MP3."""
    if not clips:
        raise ValueError("Cannot stitch empty clip list.")

    target = Path(output_path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    sorted_clips = sorted(clips, key=lambda item: item[0])
    if len(sorted_clips) == 1 and sorted_clips[0][0] <= 0:
        _run_ffmpeg(["-i", str(sorted_clips[0][1]), "-c:a", "libmp3lame", "-q:a", "2", str(target)])
        return target

    args: list[str] = []
    filter_parts: list[str] = []
    mix_labels: list[str] = []

    for idx, (start_ms, clip_path) in enumerate(sorted_clips):
        args.extend(["-i", str(clip_path)])
        delay = max(0, int(start_ms))
        label = f"a{idx}"
        # Normalize sample rate/channels before adelay+amix so mixed inputs align cleanly.
        filter_parts.append(
            f"[{idx}:a]aresample=44100,aformat=channel_layouts=stereo,adelay={delay}:all=1[{label}]"
        )
        mix_labels.append(f"[{label}]")

    if len(mix_labels) == 1:
        filter_complex = f"{filter_parts[0]};" + f"{mix_labels[0]}acopy[out]"
    else:
        filter_complex = (
            ";".join(filter_parts)
            + ";"
            + "".join(mix_labels)
            + f"amix=inputs={len(mix_labels)}:duration=longest:dropout_transition=0:normalize=0[out]"
        )

    args.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            "[out]",
            "-c:a",
            "libmp3lame",
            "-q:a",
            "2",
            str(target),
        ]
    )
    _run_ffmpeg(args)
    return target


def concat_audio_with_pauses(
    clips: list[tuple[Path, float]],
    output_path: str | Path,
) -> Path:
    """Concatenate audio clips sequentially with optional trailing silence (seconds)."""
    if not clips:
        raise ValueError("Cannot concatenate empty clip list.")

    target = Path(output_path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    if len(clips) == 1 and clips[0][1] <= 0:
        _run_ffmpeg(["-i", str(clips[0][0]), "-c:a", "libmp3lame", "-q:a", "2", str(target)])
        return target

    args: list[str] = []
    filter_parts: list[str] = []
    concat_inputs: list[str] = []
    input_idx = 0

    for clip_idx, (clip_path, pause_sec) in enumerate(clips):
        args.extend(["-i", str(clip_path)])
        label = f"c{clip_idx}"
        filter_parts.append(f"[{input_idx}:a]aresample=44100,aformat=channel_layouts=stereo[{label}]")
        concat_inputs.append(f"[{label}]")
        input_idx += 1

        if pause_sec > 0 and clip_idx < len(clips) - 1:
            args.extend(
                [
                    "-f",
                    "lavfi",
                    "-t",
                    f"{pause_sec:.3f}",
                    "-i",
                    "anullsrc=channel_layout=stereo:sample_rate=44100",
                ]
            )
            sil_label = f"s{clip_idx}"
            filter_parts.append(f"[{input_idx}:a]anull[{sil_label}]")
            concat_inputs.append(f"[{sil_label}]")
            input_idx += 1

    filter_complex = (
        ";".join(filter_parts)
        + ";"
        + "".join(concat_inputs)
        + f"concat=n={len(concat_inputs)}:v=0:a=1[out]"
    )
    args.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            "[out]",
            "-c:a",
            "libmp3lame",
            "-q:a",
            "2",
            str(target),
        ]
    )
    _run_ffmpeg(args)
    return target
