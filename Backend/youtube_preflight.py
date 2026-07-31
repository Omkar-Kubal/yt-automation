import os
import tempfile
from typing import Callable, Optional

from gpt import _ai_provider, generate_response, generate_vision_response
from source_download import apply_youtube_js_runtime_options, is_supported_youtube_url
from system_health import _check_youtube_analytics, _check_youtube_oauth
from utils import TEMP_DIR, resolve_ffmpeg_binary
from youtube_cookies import apply_youtube_cookie_options, get_youtube_cookie_status


def _result_check(
    check_id: str,
    label: str,
    status: str,
    severity: str,
    message: str,
) -> dict:
    return {
        "id": check_id,
        "label": label,
        "status": status,
        "severity": severity,
        "message": message,
    }


def fetch_youtube_metadata(url: str, ydl_factory: Optional[Callable] = None) -> dict:
    if ydl_factory is None:
        from yt_dlp import YoutubeDL

        ydl_factory = YoutubeDL

    options = {
        "quiet": True,
        "skip_download": True,
        "noplaylist": True,
        "extract_flat": False,
    }
    apply_youtube_js_runtime_options(options)
    apply_youtube_cookie_options(options)
    with ydl_factory(options) as ydl:
        return ydl.extract_info(url, download=False)


def check_gemini_text() -> tuple[bool, str]:
    if _ai_provider() != "gemini":
        return False, "Gemini direct mode is not active."
    try:
        generate_response("Reply with: ok", os.getenv("GEMINI_MODEL", ""))
        return True, "Gemini text is reachable."
    except Exception as err:
        return False, f"Gemini text check failed: {err}"


def check_gemini_vision() -> tuple[bool, str]:
    if _ai_provider() != "gemini":
        return False, "Gemini direct mode is not active."
    tiny_png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
        b"\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00"
        b"\x00\x00\x0cIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe"
        b"\x02\xfeA\xe2y\xb7\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    probe_path = TEMP_DIR / ".runtime" / "preflight-vision.png"
    try:
        probe_path.parent.mkdir(parents=True, exist_ok=True)
        probe_path.write_bytes(tiny_png)
        generate_vision_response(
            "Reply with: ok",
            [probe_path],
            os.getenv("GEMINI_VISION_MODEL", ""),
        )
        return True, "Gemini vision is reachable."
    except Exception as err:
        return False, f"Gemini vision check failed: {err}"


def check_ffmpeg() -> tuple[bool, str]:
    ffmpeg = resolve_ffmpeg_binary()
    return (True, f"FFmpeg found at {ffmpeg}.") if ffmpeg else (False, "FFmpeg is missing.")


def check_disk() -> tuple[bool, str]:
    try:
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=TEMP_DIR, delete=True) as handle:
            handle.write(b"ok")
        return True, "Temp folder is writable."
    except Exception as err:
        return False, f"Temp folder is not writable: {err}"


def check_upload_oauth() -> tuple[bool, str]:
    status, message = _check_youtube_oauth()
    return status == "ok", message


def check_analytics_oauth() -> tuple[bool, str]:
    status, message = _check_youtube_analytics()
    return status == "ok", message


def _has_captions(info: dict) -> bool:
    return bool(info.get("subtitles") or info.get("automatic_captions"))


def run_youtube_preflight(
    payload: dict,
    *,
    metadata_fetcher: Callable[[str], dict] = fetch_youtube_metadata,
    gemini_text_checker: Callable[[], tuple[bool, str]] = check_gemini_text,
    gemini_vision_checker: Callable[[], tuple[bool, str]] = check_gemini_vision,
    ffmpeg_checker: Callable[[], tuple[bool, str]] = check_ffmpeg,
    disk_checker: Callable[[], tuple[bool, str]] = check_disk,
    upload_oauth_checker: Callable[[], tuple[bool, str]] = check_upload_oauth,
    analytics_oauth_checker: Callable[[], tuple[bool, str]] = check_analytics_oauth,
    cookies_status_provider: Callable[[], dict] = get_youtube_cookie_status,
) -> dict:
    url = str(payload.get("youtubeUrl") or "").strip()
    checks: list[dict] = []
    blockers: list[str] = []
    warnings: list[str] = []
    source: Optional[dict] = None

    if not is_supported_youtube_url(url):
        checks.append(
            _result_check(
                "invalid_url",
                "YouTube URL",
                "failed",
                "blocker",
                "Enter a valid YouTube video URL.",
            )
        )
        blockers.append("invalid_url")
    else:
        checks.append(_result_check("youtube_url", "YouTube URL", "passed", "info", "URL shape looks valid."))

    if "invalid_url" not in blockers:
        try:
            info = metadata_fetcher(url)
            source = {
                "title": str(info.get("title") or "Untitled YouTube video"),
                "uploader": str(info.get("uploader") or info.get("channel") or "Unknown creator"),
                "durationSeconds": int(float(info.get("duration") or 0)),
                "sourceVideoId": str(info.get("id") or "").strip() or None,
            }
            checks.append(_result_check("source_available", "Source fetch", "passed", "info", "Video metadata is available."))
            if bool(payload.get("captions", True)) and not _has_captions(info):
                warnings.append("no_captions")
                checks.append(_result_check("captions", "Captions", "warning", "warning", "No YouTube captions were found; transcript fallback may be needed."))
            else:
                checks.append(_result_check("captions", "Captions", "passed", "info", "Captions are available or disabled."))
        except Exception as err:
            blockers.append("source_available")
            checks.append(_result_check("source_available", "Source fetch", "failed", "blocker", str(err)))

    for check_id, label, checker, hard_fail in (
        ("gemini_text", "Gemini text", gemini_text_checker, False),
        ("gemini_vision", "Gemini vision", gemini_vision_checker, False),
        ("ffmpeg", "FFmpeg", ffmpeg_checker, True),
        ("disk", "Temp disk", disk_checker, True),
        ("youtube_oauth", "YouTube upload auth", upload_oauth_checker, False),
        ("analytics_oauth", "YouTube Analytics auth", analytics_oauth_checker, False),
    ):
        ok, message = checker()
        if ok:
            checks.append(_result_check(check_id, label, "passed", "info", message))
        elif hard_fail:
            blockers.append(check_id)
            checks.append(_result_check(check_id, label, "failed", "blocker", message))
        else:
            warnings.append(check_id)
            checks.append(_result_check(check_id, label, "warning", "warning", message))

    cookie_status = cookies_status_provider()
    if cookie_status.get("status") == "ok":
        checks.append(_result_check("youtube_cookies", "YouTube cookies", "passed", "info", cookie_status.get("message") or "Cookies are readable."))
    else:
        warnings.append("youtube_cookies")
        checks.append(_result_check("youtube_cookies", "YouTube cookies", "warning", "warning", cookie_status.get("message") or "Cookie status needs attention."))

    return {
        "ready": not blockers,
        "source": source,
        "checks": checks,
        "blockers": blockers,
        "warnings": warnings,
    }
