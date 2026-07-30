import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from logstream import log


AUTH_FAILURE_MARKERS = (
    "sign in",
    "not a bot",
    "confirm you're not a bot",
    "could not copy chrome cookie database",
    "cookie",
    "cookies",
    "login",
    "authentication",
    "private video",
)

_status_lock = threading.Lock()
_status = {
    "status": "unknown",
    "browser": "chrome",
    "profile": None,
    "lastCheckedAt": None,
    "lastSuccessAt": None,
    "message": "Cookie validation has not run yet.",
}
_scheduler_started = False


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def youtube_cookies_mode() -> str:
    return os.getenv("YOUTUBE_COOKIES_MODE", "browser").strip().lower()


def youtube_cookies_enabled() -> bool:
    return youtube_cookies_mode() == "browser"


def youtube_cookies_browser() -> str:
    return os.getenv("YOUTUBE_COOKIES_BROWSER", "chrome").strip().lower() or "chrome"


def youtube_cookies_profile() -> Optional[str]:
    profile = os.getenv("YOUTUBE_COOKIES_PROFILE", "").strip()
    return profile or None


def get_cookies_from_browser() -> Optional[tuple[str, Optional[str], None, None]]:
    if not youtube_cookies_enabled():
        return None
    return (youtube_cookies_browser(), youtube_cookies_profile(), None, None)


def apply_youtube_cookie_options(options: dict[str, Any]) -> dict[str, Any]:
    cookies_from_browser = get_cookies_from_browser()
    if cookies_from_browser:
        options["cookiesfrombrowser"] = cookies_from_browser
    return options


def is_cookie_auth_error(err: Exception) -> bool:
    message = str(err).lower()
    return any(marker in message for marker in AUTH_FAILURE_MARKERS)


def mark_cookie_status(status: str, message: str) -> None:
    now = _utc_now()
    with _status_lock:
        _status.update(
            {
                "status": status,
                "browser": youtube_cookies_browser(),
                "profile": youtube_cookies_profile(),
                "lastCheckedAt": now,
                "message": message,
            }
        )
        if status == "ok":
            _status["lastSuccessAt"] = now


def get_youtube_cookie_status() -> dict[str, Any]:
    with _status_lock:
        status = dict(_status)
    status["browser"] = youtube_cookies_browser()
    status["profile"] = youtube_cookies_profile()
    if not youtube_cookies_enabled():
        status["status"] = "disabled"
        status["message"] = "YouTube browser cookies are disabled."
    return status


def validate_youtube_cookies(ydl_factory: Optional[Callable] = None) -> bool:
    if not youtube_cookies_enabled():
        mark_cookie_status("disabled", "YouTube browser cookies are disabled.")
        return False

    if ydl_factory is None:
        from yt_dlp import YoutubeDL

        ydl_factory = YoutubeDL

    test_url = os.getenv(
        "YOUTUBE_COOKIE_TEST_URL",
        "https://www.youtube.com/watch?v=BaW_jenozKc",
    ).strip()
    options: dict[str, Any] = {
        "quiet": True,
        "skip_download": True,
        "noplaylist": True,
    }
    apply_youtube_cookie_options(options)

    try:
        with ydl_factory(options) as ydl:
            ydl.extract_info(test_url, download=False)
        mark_cookie_status("ok", "Browser cookies are readable.")
        return True
    except Exception as err:
        mark_cookie_status(
            "error",
            "Could not read YouTube browser cookies. Sign in to YouTube in the configured browser.",
        )
        log(f"[-] YouTube cookie validation failed: {str(err)}", "warning")
        return False


def start_youtube_cookie_scheduler(
    validator: Callable[[], bool] = validate_youtube_cookies,
) -> bool:
    global _scheduler_started

    if not youtube_cookies_enabled():
        return False

    with _status_lock:
        if _scheduler_started:
            return False
        _scheduler_started = True

    interval = int(os.getenv("YOUTUBE_COOKIES_REFRESH_INTERVAL_SECONDS", "21600"))

    def run() -> None:
        while True:
            validator()
            time.sleep(max(interval, 60))

    thread = threading.Thread(
        target=run,
        name="youtube-cookie-validator",
        daemon=True,
    )
    thread.start()
    return True
