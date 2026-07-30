import os
import subprocess
from pathlib import Path
from typing import Optional, Tuple

from smart_crop import (
    get_center_crop_filter,
    get_saliency_crop_filter,
    get_smart_crop_filter,
)
from utils import choose_random_song


SUBTITLE_FORCE_STYLE = (
    "FontName=Arial,"
    "FontSize=9,"
    "PrimaryColour=&H00FFFFFF,"
    "OutlineColour=&H00000000,"
    "BorderStyle=1,"
    "Outline=3,"
    "Shadow=0,"
    "Alignment=2,"
    "MarginL=90,"
    "MarginR=90,"
    "MarginV=220,"
    "WrapStyle=0"
)


def _quote_filter_path(path: Path) -> str:
    escaped = str(path.resolve()).replace("\\", "/").replace(":", "\\:")
    return escaped.replace("'", "\\'")


def _subtitle_filter(path: Path) -> str:
    return (
        f"subtitles='{_quote_filter_path(path)}'"
        ":original_size=1080x1920"
        f":force_style='{SUBTITLE_FORCE_STYLE}'"
    )


def _build_filter(
    crop_filter: str,
    subtitles: Optional[Path],
    use_music: bool,
    use_original_audio: bool = True,
) -> str:
    video_filter = crop_filter
    if subtitles:
        video_filter = f"{video_filter},{_subtitle_filter(subtitles)}"

    if use_music:
        if not use_original_audio:
            return (
                f"[0:v]{video_filter}[v];"
                "[1:a]volume=0.1,aloop=loop=-1:size=2147483647,asetpts=N/SR/TB[a]"
            )
        return (
            f"[0:v]{video_filter}[v];"
            "[1:a]volume=0.1,aloop=loop=-1:size=2147483647,asetpts=N/SR/TB[music];"
            "[0:a][music]amix=inputs=2:duration=first:dropout_transition=0[a]"
        )

    return video_filter


def cut_repurpose_clip(
    source_path: str | Path,
    clip_window,
    output_dir: str | Path,
    filename: str,
    use_music: bool,
    subtitles: Optional[str | Path],
    face_framing: bool = True,
    use_original_audio: bool = True,
    crop_center: Optional[float] = None,
    crop_center_end: Optional[float] = None,
) -> Tuple[Path, str]:
    source = Path(source_path)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    output_path = destination / filename

    duration = max(1, int(round(clip_window.end - clip_window.start)))
    if crop_center is not None:
        crop_filter, crop_method = get_saliency_crop_filter(
            crop_center,
            end_center=crop_center_end,
            duration=duration,
        )
    elif face_framing:
        crop_filter, crop_method = get_smart_crop_filter(
            str(source),
            clip_window.start,
            duration,
        )
    else:
        crop_filter, crop_method = get_center_crop_filter(), "center"
    subtitle_path = Path(subtitles) if subtitles else None
    song_path = choose_random_song() if use_music else None
    ffmpeg_binary = os.getenv("FFMPEG_BINARY", "ffmpeg")

    if song_path:
        filter_complex = _build_filter(
            crop_filter,
            subtitle_path,
            use_music=True,
            use_original_audio=use_original_audio,
        )
        command = [
            ffmpeg_binary,
            "-y",
            "-ss",
            str(clip_window.start),
            "-i",
            str(source),
            "-i",
            str(song_path),
            "-t",
            str(duration),
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-c:v",
            "libx264",
            "-preset",
            "slow",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
    else:
        video_filter = _build_filter(crop_filter, subtitle_path, use_music=False)
        command = [
            ffmpeg_binary,
            "-y",
            "-ss",
            str(clip_window.start),
            "-i",
            str(source),
            "-t",
            str(duration),
            "-vf",
            video_filter,
            "-map",
            "0:v:0",
            "-c:v",
            "libx264",
            "-preset",
            "slow",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
        audio_index = command.index("-c:v")
        if use_original_audio:
            command[audio_index:audio_index] = ["-map", "0:a?"]
            movflags_index = command.index("-movflags")
            command[movflags_index:movflags_index] = [
                "-c:a",
                "aac",
                "-b:a",
                "192k",
            ]
        else:
            command.insert(command.index("-movflags"), "-an")

    process = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
    )
    if process.returncode != 0:
        raise RuntimeError(f"FFmpeg failed while clipping {filename}: {process.stderr}")

    return output_path, crop_method
