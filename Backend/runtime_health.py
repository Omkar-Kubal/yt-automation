import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from utils import TEMP_DIR


HEARTBEAT_PATH = TEMP_DIR / ".runtime" / "worker-heartbeat.json"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def write_worker_heartbeat(*, now: Optional[datetime] = None) -> Path:
    heartbeat_time = now or _utcnow()
    HEARTBEAT_PATH.parent.mkdir(parents=True, exist_ok=True)
    HEARTBEAT_PATH.write_text(
        json.dumps(
            {
                "updatedAt": heartbeat_time.isoformat(),
                "status": "alive",
            }
        ),
        encoding="utf-8",
    )
    return HEARTBEAT_PATH


def read_worker_heartbeat(
    *,
    max_age_seconds: int = 15,
    now: Optional[datetime] = None,
) -> dict:
    if not HEARTBEAT_PATH.exists():
        return {
            "status": "missing",
            "fresh": False,
            "ageSeconds": None,
            "updatedAt": None,
            "message": "Worker heartbeat has not been written yet.",
        }

    try:
        payload = json.loads(HEARTBEAT_PATH.read_text(encoding="utf-8"))
        updated_at = datetime.fromisoformat(str(payload.get("updatedAt")))
    except Exception:
        return {
            "status": "invalid",
            "fresh": False,
            "ageSeconds": None,
            "updatedAt": None,
            "message": "Worker heartbeat file is unreadable.",
        }

    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    check_time = now or _utcnow()
    age_seconds = max(0, int((check_time - updated_at).total_seconds()))
    fresh = age_seconds <= max_age_seconds
    return {
        "status": "ok" if fresh else "stale",
        "fresh": fresh,
        "ageSeconds": age_seconds,
        "updatedAt": updated_at.isoformat(),
        "message": (
            "Worker heartbeat is fresh."
            if fresh
            else f"Worker heartbeat is stale ({age_seconds}s old)."
        ),
    }
