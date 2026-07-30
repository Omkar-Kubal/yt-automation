from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import httplib2
from apiclient.discovery import build
from oauth2client.file import Storage


ANALYTICS_READONLY_SCOPE = (
    "https://www.googleapis.com/auth/yt-analytics.readonly"
)
METRIC_NAMES = (
    "views",
    "engagedViews",
    "estimatedMinutesWatched",
    "averageViewDuration",
    "averageViewPercentage",
    "likes",
    "shares",
    "subscribersGained",
    "subscribersLost",
)
DEFAULT_TOKEN_PATH = Path(__file__).resolve().parent / "worker.py-oauth2.json"


def _resolved_token_path(token_path: Optional[Path | str]) -> Path:
    return Path(token_path) if token_path is not None else DEFAULT_TOKEN_PATH


def _has_analytics_scope(credentials: object) -> bool:
    has_scopes = getattr(credentials, "has_scopes", None)
    if callable(has_scopes):
        try:
            return bool(has_scopes([ANALYTICS_READONLY_SCOPE]))
        except (AttributeError, TypeError, ValueError):
            pass

    raw_scopes = getattr(credentials, "scopes", None)
    if raw_scopes is None:
        raw_scopes = getattr(credentials, "scope", None)
    if isinstance(raw_scopes, str):
        scopes = set(raw_scopes.replace(",", " ").split())
    else:
        scopes = set(raw_scopes or ())
    return ANALYTICS_READONLY_SCOPE in scopes


def analytics_oauth_status(
    token_path: Optional[Path | str] = None,
) -> dict[str, bool | str]:
    resolved = _resolved_token_path(token_path)
    if not resolved.is_file():
        return {
            "status": "missing",
            "hasAnalyticsReadonlyScope": False,
        }

    credentials = Storage(str(resolved)).get()
    if credentials is None or bool(getattr(credentials, "invalid", True)):
        return {
            "status": "invalid",
            "hasAnalyticsReadonlyScope": (
                _has_analytics_scope(credentials)
                if credentials is not None
                else False
            ),
        }
    return {
        "status": "ready",
        "hasAnalyticsReadonlyScope": _has_analytics_scope(credentials),
    }


def _numeric(value: object) -> int | float:
    if value is None or value == "":
        return 0
    number = float(value)
    return int(number) if number.is_integer() else number


def fetch_video_metrics(
    video_id: str,
    uploaded_at: datetime,
    checkpoint_hours: int,
    token_path: Optional[Path | str] = None,
) -> dict[str, int | float]:
    resolved = _resolved_token_path(token_path)
    credentials = Storage(str(resolved)).get() if resolved.is_file() else None
    if credentials is None or bool(getattr(credentials, "invalid", True)):
        raise RuntimeError("YouTube OAuth credentials are missing or invalid.")
    if not _has_analytics_scope(credentials):
        raise RuntimeError(
            "YouTube OAuth token is missing the yt-analytics.readonly scope."
        )

    upload_time = uploaded_at
    if upload_time.tzinfo is None:
        upload_time = upload_time.replace(tzinfo=timezone.utc)
    upload_time = upload_time.astimezone(timezone.utc)
    checkpoint_time = upload_time + timedelta(hours=int(checkpoint_hours))

    service = build(
        "youtubeAnalytics",
        "v2",
        http=credentials.authorize(httplib2.Http()),
        cache_discovery=False,
    )
    response = (
        service.reports()
        .query(
            ids="channel==MINE",
            startDate=upload_time.date().isoformat(),
            endDate=checkpoint_time.date().isoformat(),
            metrics=",".join(METRIC_NAMES),
            filters=f"video=={video_id}",
        )
        .execute()
    )
    rows = response.get("rows") or []
    if not rows:
        return {name: 0 for name in METRIC_NAMES}

    headers = response.get("columnHeaders") or []
    names = [header.get("name") for header in headers] or list(METRIC_NAMES)
    values = dict(zip(names, rows[0]))
    return {name: _numeric(values.get(name, 0)) for name in METRIC_NAMES}
