import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import requests

from gpt import (
    OMNIROUTE_BASE_URL,
    _ai_provider,
    generate_response,
    generate_vision_response,
)
from runtime_health import read_worker_heartbeat
from utils import TEMP_DIR, resolve_ffmpeg_binary
from youtube import CLIENT_SECRETS_FILE, oauth_token_path
from youtube_analytics import analytics_oauth_status
from youtube_cookies import get_youtube_cookie_status


_HEALTH_CACHE: dict[str, tuple[datetime, tuple[str, str]]] = {}
_HEALTH_CACHE_SECONDS = int(os.getenv("HEALTH_AI_CACHE_SECONDS", "300"))


def _check(status: str, message: str, *, details: dict | None = None) -> dict:
    payload = {"status": status, "message": message}
    if details:
        payload["details"] = details
    return payload


def _rollup(checks: dict[str, dict]) -> str:
    statuses = [check.get("status") for check in checks.values()]
    if "error" in statuses:
        return "error"
    if "warning" in statuses:
        return "warning"
    return "ok"


def _cached_check(name: str, checker: Callable[[], tuple[str, str]]) -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    cached = _HEALTH_CACHE.get(name)
    if cached:
        cached_at, result = cached
        if now - cached_at <= timedelta(seconds=_HEALTH_CACHE_SECONDS):
            status, message = result
            return status, f"{message} (cached)"
    result = checker()
    _HEALTH_CACHE[name] = (now, result)
    return result


def _check_gemini_text() -> tuple[str, str]:
    if _ai_provider() != "gemini":
        return "warning", "Gemini direct mode is not active."
    try:
        generate_response("Reply with: ok", os.getenv("GEMINI_MODEL", ""))
        return "ok", "Gemini text is reachable."
    except Exception as err:
        return "error", f"Gemini text check failed: {err}"


def _check_gemini_vision() -> tuple[str, str]:
    if _ai_provider() != "gemini":
        return "warning", "Gemini vision is not active because Gemini direct mode is not active."
    tiny_png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
        b"\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00"
        b"\x00\x00\x0cIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe"
        b"\x02\xfeA\xe2y\xb7\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    probe_path = TEMP_DIR / ".runtime" / "vision-health.png"
    try:
        probe_path.parent.mkdir(parents=True, exist_ok=True)
        probe_path.write_bytes(tiny_png)
        generate_vision_response(
            "Reply with: ok",
            [probe_path],
            os.getenv("GEMINI_VISION_MODEL", ""),
        )
        return "ok", "Gemini vision is reachable."
    except Exception as err:
        return "error", f"Gemini vision check failed: {err}"


def _check_youtube_oauth() -> tuple[str, str]:
    if not Path(CLIENT_SECRETS_FILE).exists():
        return "error", "YouTube client_secret.json is missing."
    token_path = oauth_token_path("worker.py")
    if not token_path.exists():
        return "warning", "YouTube OAuth token is missing; connect upload consent."
    return "ok", "YouTube upload OAuth token exists."


def _check_youtube_analytics() -> tuple[str, str]:
    state = analytics_oauth_status()
    if state.get("status") == "ready" and state.get("hasAnalyticsReadonlyScope") is True:
        return "ok", "YouTube Analytics OAuth is ready."
    return "warning", state.get("message") or "Analytics OAuth consent is required."


def _check_youtube_cookies() -> tuple[str, str]:
    state = get_youtube_cookie_status()
    cookie_status = state.get("status")
    if cookie_status == "ok":
        return "ok", state.get("message") or "YouTube cookies are readable."
    if cookie_status in {"disabled", "unknown", "refreshing"}:
        return "warning", state.get("message") or "YouTube cookies need attention."
    return "error", state.get("message") or "YouTube cookies are not readable."


def _check_ffmpeg() -> tuple[str, str]:
    ffmpeg = resolve_ffmpeg_binary()
    if ffmpeg:
        return "ok", f"FFmpeg found at {ffmpeg}."
    return "error", "FFmpeg is missing."


def _check_disk() -> tuple[str, str]:
    try:
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=TEMP_DIR, delete=True) as handle:
            handle.write(b"ok")
        return "ok", "Temp folder is writable."
    except Exception as err:
        return "error", f"Temp folder is not writable: {err}"


def _check_omniroute() -> tuple[str, str]:
    try:
        response = requests.get(
            f"{os.getenv('OMNIROUTE_BASE_URL', OMNIROUTE_BASE_URL).rstrip('/')}/models",
            timeout=3,
        )
        if response.ok:
            return "info", "OmniRoute is reachable but optional while Gemini direct mode is active."
        return "info", f"OmniRoute returned HTTP {response.status_code}; Gemini remains primary."
    except Exception:
        return "info", "OmniRoute is not reachable; Gemini direct mode remains primary."


def collect_system_health() -> dict:
    heartbeat = read_worker_heartbeat(max_age_seconds=15)
    worker_status = "ok" if heartbeat.get("fresh") else "warning"
    checks = {
        "backend": _check("ok", "Backend API is running."),
        "worker": _check(worker_status, heartbeat.get("message") or "Worker heartbeat unavailable.", details=heartbeat),
    }

    for key, checker in (
        ("geminiText", lambda: _cached_check("geminiText", _check_gemini_text)),
        ("geminiVision", lambda: _cached_check("geminiVision", _check_gemini_vision)),
        ("youtubeOAuth", _check_youtube_oauth),
        ("youtubeAnalytics", _check_youtube_analytics),
        ("youtubeCookies", _check_youtube_cookies),
        ("ffmpeg", _check_ffmpeg),
        ("disk", _check_disk),
        ("omniroute", _check_omniroute),
    ):
        status, message = checker()
        checks[key] = _check(status, message)

    return {
        "status": _rollup(checks),
        "checks": checks,
    }
