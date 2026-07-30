import os
import shutil
import subprocess
import threading
import time

from dataclasses import dataclass
from pathlib import Path

import requests

from utils import PROJECT_ROOT


@dataclass(frozen=True)
class OmniRouteStatus:
    ready: bool
    state: str
    message: str


_state_lock = threading.Lock()
_last_start_attempt: float | None = None


def _env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


def _autostart_enabled() -> bool:
    return os.getenv("OMNIROUTE_AUTOSTART", "true").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _headers() -> dict[str, str]:
    api_key = os.getenv("OMNIROUTE_API_KEY", "").strip()
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


def _health_url() -> str:
    base_url = os.getenv(
        "OMNIROUTE_BASE_URL",
        "http://localhost:20128/v1",
    ).rstrip("/")
    return f"{base_url}/models"


def _is_healthy() -> bool:
    try:
        response = requests.get(
            _health_url(),
            headers=_headers(),
            timeout=_env_float("OMNIROUTE_HEALTH_TIMEOUT", 3.0),
        )
        return response.status_code == 200
    except requests.RequestException:
        return False
    except Exception:
        return False


def _resolve_command() -> str:
    configured = os.getenv("OMNIROUTE_COMMAND", "omniroute").strip().strip('"')
    if not configured:
        raise RuntimeError("OMNIROUTE_COMMAND is empty.")

    configured_path = Path(configured).expanduser()
    if configured_path.is_file():
        return str(configured_path.resolve())

    resolved = shutil.which(configured)
    if not resolved:
        raise RuntimeError(
            f"OmniRoute command '{configured}' was not found in PATH."
        )
    return resolved


def _start_process() -> subprocess.Popen:
    command = [_resolve_command(), "--no-open"]
    kwargs = {
        "cwd": str(PROJECT_ROOT),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        )
    else:
        kwargs["start_new_session"] = True

    return subprocess.Popen(command, **kwargs)


def reset_watchdog_state() -> None:
    global _last_start_attempt
    with _state_lock:
        _last_start_attempt = None


def ensure_omniroute_available() -> OmniRouteStatus:
    global _last_start_attempt

    if os.getenv("AI_PROVIDER", "ollama").strip().lower() != "omniroute":
        return OmniRouteStatus(
            ready=False,
            state="not_configured",
            message="OmniRoute autostart skipped because AI_PROVIDER is not omniroute.",
        )

    if _is_healthy():
        return OmniRouteStatus(
            ready=True,
            state="ready",
            message="OmniRoute server is ready.",
        )

    if not _autostart_enabled():
        return OmniRouteStatus(
            ready=False,
            state="disabled",
            message=(
                "OmniRoute is unavailable and autostart is disabled. "
                "Continuing with fallback clipping."
            ),
        )

    now = time.monotonic()
    cooldown = _env_float("OMNIROUTE_RESTART_COOLDOWN", 60.0)
    with _state_lock:
        if (
            _last_start_attempt is not None
            and now - _last_start_attempt < cooldown
        ):
            return OmniRouteStatus(
                ready=False,
                state="cooldown",
                message=(
                    "OmniRoute is still unavailable; restart cooldown is active. "
                    "Continuing with fallback clipping."
                ),
            )
        _last_start_attempt = now

    try:
        process = _start_process()
    except Exception as err:
        return OmniRouteStatus(
            ready=False,
            state="unavailable",
            message=(
                f"OmniRoute could not be started: {err} "
                "Continuing with fallback clipping."
            ),
        )

    timeout = _env_float("OMNIROUTE_STARTUP_TIMEOUT", 60.0)
    poll_seconds = max(
        0.1,
        _env_float("OMNIROUTE_STARTUP_POLL_SECONDS", 1.0),
    )
    deadline = time.monotonic() + timeout

    while True:
        if _is_healthy():
            with _state_lock:
                _last_start_attempt = None
            return OmniRouteStatus(
                ready=True,
                state="recovered",
                message="OmniRoute server was started automatically.",
            )

        exit_code = process.poll()
        if exit_code is not None:
            return OmniRouteStatus(
                ready=False,
                state="unavailable",
                message=(
                    f"OmniRoute exited during startup with code {exit_code}. "
                    "Continuing with fallback clipping."
                ),
            )

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(poll_seconds, remaining))

    return OmniRouteStatus(
        ready=False,
        state="unavailable",
        message=(
            f"OmniRoute did not become ready within {timeout:g} seconds. "
            "Continuing with fallback clipping."
        ),
    )
