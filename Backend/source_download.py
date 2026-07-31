import os
import shutil
from pathlib import Path
from typing import Callable, Optional, Tuple
from urllib.parse import urlparse, urlunparse

from utils import TEMP_DIR
from youtube_cookies import (
    apply_youtube_cookie_options,
    is_cookie_auth_error,
    mark_cookie_status,
)


YOUTUBE_HOSTS = {
    "youtu.be",
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
}


VIDEO_PATH_PREFIXES = ("/watch", "/shorts/", "/embed/", "/live/")
CHANNEL_PATH_PREFIXES = ("/@", "/channel/", "/c/", "/user/")


def is_supported_youtube_url(url: str) -> bool:
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower()
    return parsed.scheme in {"http", "https"} and host in YOUTUBE_HOSTS


def is_supported_youtube_channel_url(url: str) -> bool:
    parsed = urlparse((url or "").strip())
    if not is_supported_youtube_url(url):
        return False
    if parsed.hostname == "youtu.be":
        return False
    path = parsed.path.rstrip("/")
    if path.startswith(VIDEO_PATH_PREFIXES):
        return False
    return path.startswith(CHANNEL_PATH_PREFIXES)


def _channel_videos_url(channel_url: str) -> str:
    parsed = urlparse(channel_url.strip())
    path = parsed.path.rstrip("/")
    if not path.endswith("/videos"):
        path = f"{path}/videos"
    return urlunparse((parsed.scheme, parsed.netloc, path, "", "", ""))


def _youtube_watch_url(entry: dict) -> Optional[str]:
    entry_url = entry.get("url") or entry.get("webpage_url")
    if isinstance(entry_url, str) and entry_url.startswith("http"):
        return entry_url
    video_id = entry.get("id")
    if video_id:
        return f"https://www.youtube.com/watch?v={video_id}"
    return None


def _entry_int(entry: dict, *keys: str) -> Optional[int]:
    for key in keys:
        value = entry.get(key)
        if value in (None, ""):
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def list_channel_video_candidates(
    channel_url: str,
    limit: int = 1,
    ydl_factory: Optional[Callable] = None,
) -> list[dict]:
    if not is_supported_youtube_channel_url(channel_url):
        raise ValueError("Only YouTube channel URLs are supported.")

    if ydl_factory is None:
        from yt_dlp import YoutubeDL

        ydl_factory = YoutubeDL

    safe_limit = max(1, min(int(limit), 10))
    options = {
        "extract_flat": True,
        "skip_download": True,
        "quiet": True,
        "noplaylist": False,
        "playlistend": safe_limit,
    }
    apply_youtube_cookie_options(options)

    try:
        with ydl_factory(options) as ydl:
            info = ydl.extract_info(_channel_videos_url(channel_url), download=False)
    except Exception as err:
        if not is_cookie_auth_error(err) or "cookiesfrombrowser" not in options:
            raise
        mark_cookie_status(
            "disabled",
            "Chrome cookies could not be read; retrying public channel lookup without cookies.",
        )
        public_options = _without_browser_cookies(options)
        with ydl_factory(public_options) as ydl:
            info = ydl.extract_info(_channel_videos_url(channel_url), download=False)

    entries = info.get("entries") or []
    candidates = []
    for index, entry in enumerate(entries):
        if not entry:
            continue
        watch_url = _youtube_watch_url(entry)
        if watch_url:
            candidates.append(
                {
                    "url": watch_url,
                    "id": entry.get("id"),
                    "title": entry.get("title"),
                    "viewCount": _entry_int(entry, "view_count", "viewCount", "views"),
                    "uploadDate": entry.get("upload_date") or entry.get("uploadDate"),
                    "duration": _entry_int(entry, "duration", "durationSeconds"),
                    "rankIndex": index,
                }
            )
        if len(candidates) >= safe_limit:
            break

    if not candidates:
        raise RuntimeError("No videos found for this YouTube channel.")
    return candidates


def list_channel_video_urls(
    channel_url: str,
    limit: int = 1,
    ydl_factory: Optional[Callable] = None,
) -> list[str]:
    candidates = list_channel_video_candidates(
        channel_url,
        limit=limit,
        ydl_factory=ydl_factory,
    )
    urls = [candidate["url"] for candidate in candidates if candidate.get("url")]
    if not urls:
        raise RuntimeError("No videos found for this YouTube channel.")
    return urls


def _youtube_download_options(target_dir: Path) -> dict:
    options = {
        "format": (
            "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/"
            "best[height<=1080][ext=mp4]/best[height<=1080]/best"
        ),
        "outtmpl": str(target_dir / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "overwrites": True,
        "windowsfilenames": True,
        "merge_output_format": "mp4",
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": ["en", "en.*"],
        "subtitlesformat": "vtt",
    }
    ffmpeg_binary = os.getenv("FFMPEG_BINARY", "").strip().strip('"')
    if ffmpeg_binary:
        options["ffmpeg_location"] = ffmpeg_binary
    apply_youtube_js_runtime_options(options)
    apply_youtube_cookie_options(options)
    return options


def apply_youtube_js_runtime_options(options: dict) -> dict:
    js_runtime = os.getenv("YOUTUBE_JS_RUNTIME", "").strip().strip('"')
    if not js_runtime:
        js_runtime = shutil.which("node") or ""
    if js_runtime:
        options["js_runtimes"] = {"node": {"path": js_runtime}}
        options["remote_components"] = {"ejs:github"}
    return options


def _without_browser_cookies(options: dict) -> dict:
    retry_options = dict(options)
    retry_options.pop("cookiesfrombrowser", None)
    return retry_options


def download_youtube_video_with_info(
    url: str,
    output_dir: Optional[Path] = None,
    ydl_factory: Optional[Callable] = None,
) -> Tuple[Path, dict]:
    if not is_supported_youtube_url(url):
        raise ValueError("Only YouTube URLs are supported.")

    if ydl_factory is None:
        from yt_dlp import YoutubeDL

        ydl_factory = YoutubeDL

    target_dir = output_dir or (TEMP_DIR / "youtube-downloads")
    target_dir.mkdir(parents=True, exist_ok=True)

    options = _youtube_download_options(target_dir)

    try:
        with ydl_factory(options) as ydl:
            info = ydl.extract_info(url, download=True)
            mark_cookie_status("ok", "Browser cookies are readable.")
            return Path(ydl.prepare_filename(info)), info
    except Exception as err:
        if not is_cookie_auth_error(err):
            raise
        if "cookiesfrombrowser" in options:
            mark_cookie_status(
                "disabled",
                "Chrome cookies could not be read; retrying public download without cookies.",
            )
            public_options = _without_browser_cookies(options)
            with ydl_factory(public_options) as ydl:
                info = ydl.extract_info(url, download=True)
                return Path(ydl.prepare_filename(info)), info

    mark_cookie_status(
        "refreshing",
        "YouTube cookies looked expired; retrying with a fresh browser read.",
    )
    try:
        with ydl_factory(options) as ydl:
            info = ydl.extract_info(url, download=True)
            mark_cookie_status("ok", "Browser cookies are readable.")
            return Path(ydl.prepare_filename(info)), info
    except Exception as err:
        if is_cookie_auth_error(err):
            mark_cookie_status(
                "error",
                "Could not read valid YouTube cookies. Sign in to YouTube in the configured browser.",
            )
        raise


def download_youtube_video(
    url: str,
    output_dir: Optional[Path] = None,
    ydl_factory: Optional[Callable] = None,
) -> Path:
    path, _info = download_youtube_video_with_info(
        url=url,
        output_dir=output_dir,
        ydl_factory=ydl_factory,
    )
    return path


def download_youtube_channel(
    channel_url: str,
    limit: int = 1,
    output_dir: Optional[Path] = None,
    ydl_factory: Optional[Callable] = None,
) -> list[Path]:
    video_urls = list_channel_video_urls(
        channel_url,
        limit=limit,
        ydl_factory=ydl_factory,
    )
    return [
        download_youtube_video(
            video_url,
            output_dir=output_dir,
            ydl_factory=ydl_factory,
        )
        for video_url in video_urls
    ]
