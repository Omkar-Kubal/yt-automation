import json
import os
import re
import subprocess
from pathlib import Path
from typing import Optional

from utils import resolve_ffmpeg_binary


SAFE_CAPTION_LINE_CHARS = 34
LOW_CROP_CONFIDENCE = 60.0


def _check(check_id: str, label: str, status: str, message: str) -> dict:
    return {"id": check_id, "label": label, "status": status, "message": message}


def _ffprobe_binary() -> Optional[str]:
    ffmpeg = resolve_ffmpeg_binary()
    if ffmpeg:
        path = Path(ffmpeg)
        sibling = path.with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
        if sibling.exists():
            return str(sibling)
    return "ffprobe"


def probe_media(video_path: str | Path) -> dict:
    ffprobe = _ffprobe_binary()
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "ffprobe failed.")
    data = json.loads(result.stdout or "{}")
    streams = data.get("streams") or []
    video_stream = next(
        (stream for stream in streams if stream.get("codec_type") == "video"),
        {},
    )
    return {
        "durationSeconds": float((data.get("format") or {}).get("duration") or 0),
        "width": int(video_stream.get("width") or 0),
        "height": int(video_stream.get("height") or 0),
        "hasAudio": any(stream.get("codec_type") == "audio" for stream in streams),
    }


def detect_black_edges(_video_path: str | Path) -> list[str]:
    return []


def _caption_blocks(subtitle_path: Path) -> list[list[str]]:
    content = subtitle_path.read_text(encoding="utf-8", errors="ignore")
    blocks: list[list[str]] = []
    for raw_block in re.split(r"\n\s*\n", content.strip()):
        lines = [
            line.strip()
            for line in raw_block.splitlines()
            if line.strip()
            and "-->" not in line
            and not line.strip().isdigit()
        ]
        if lines:
            blocks.append(lines)
    return blocks


def run_clip_qa(
    video_path: str | Path,
    metadata: dict,
    *,
    captions_enabled: bool = True,
) -> dict:
    path = Path(video_path)
    checks: list[dict] = []
    warnings: list[str] = []
    failed = False

    if not path.exists():
        return {
            "qaStatus": "failed",
            "qaWarnings": ["Rendered video file is missing."],
            "qaChecks": [
                _check("video_exists", "Video exists", "failed", "Rendered video file is missing.")
            ],
        }
    checks.append(_check("video_exists", "Video exists", "passed", "Video file exists."))

    try:
        probe = probe_media(path)
    except Exception as err:
        return {
            "qaStatus": "failed",
            "qaWarnings": [f"Could not inspect rendered video: {err}"],
            "qaChecks": checks
            + [_check("media_probe", "Media probe", "failed", str(err))],
        }

    expected_duration = float(metadata.get("durationSeconds") or 0)
    actual_duration = float(probe.get("durationSeconds") or 0)
    if expected_duration and abs(actual_duration - expected_duration) > 3:
        message = "Rendered duration does not match the selected window."
        warnings.append(message)
        checks.append(_check("duration", "Duration", "warning", message))
    else:
        checks.append(_check("duration", "Duration", "passed", "Duration matches target window."))

    if int(probe.get("width") or 0) != 1080 or int(probe.get("height") or 0) != 1920:
        message = "Rendered output is not 1080x1920."
        warnings.append(message)
        failed = True
        checks.append(_check("aspect_ratio", "1080x1920 output", "failed", message))
    else:
        checks.append(_check("aspect_ratio", "1080x1920 output", "passed", "Output is 1080x1920."))

    if not bool(probe.get("hasAudio")):
        message = "Rendered output has no audio stream."
        warnings.append(message)
        failed = True
        checks.append(_check("audio", "Audio stream", "failed", message))
    else:
        checks.append(_check("audio", "Audio stream", "passed", "Audio stream exists."))

    for edge in detect_black_edges(path):
        message = f"Possible black frame detected at {edge} frame."
        warnings.append(message)
        checks.append(_check(f"black_{edge}", f"{edge.title()} frame", "warning", message))

    subtitle_path = Path(str(metadata.get("subtitlesPath") or "")) if metadata.get("subtitlesPath") else None
    if captions_enabled:
        if not subtitle_path or not subtitle_path.exists():
            message = "Subtitle file is missing while captions are enabled."
            warnings.append(message)
            checks.append(_check("captions", "Subtitle file", "warning", message))
        else:
            caption_warning = None
            for block in _caption_blocks(subtitle_path):
                if len(block) > 2:
                    caption_warning = "Caption block exceeds the two-line safe area."
                    break
                if any(len(line) > SAFE_CAPTION_LINE_CHARS for line in block):
                    caption_warning = "Caption line may exceed the safe area."
                    break
            if caption_warning:
                warnings.append(caption_warning)
                checks.append(_check("caption_safe_area", "Caption safe area", "warning", caption_warning))
            else:
                checks.append(_check("caption_safe_area", "Caption safe area", "passed", "Captions fit within the two-line safe area."))

    if metadata.get("contentProfile") == "kids":
        crop_confidence = metadata.get("cropConfidence")
        if crop_confidence is None:
            message = "Crop confidence is missing for Kids profile."
            warnings.append(message)
            checks.append(_check("crop_confidence", "Crop confidence", "warning", message))
        elif float(crop_confidence) < LOW_CROP_CONFIDENCE:
            message = "Crop confidence is low."
            warnings.append(message)
            checks.append(_check("crop_confidence", "Crop confidence", "warning", message))
        else:
            checks.append(_check("crop_confidence", "Crop confidence", "passed", "Crop confidence is acceptable."))

    status = "failed" if failed else "warning" if warnings else "passed"
    return {
        "qaStatus": status,
        "qaWarnings": warnings,
        "qaChecks": checks,
    }
