from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import youtube_analytics


class _Request:
    def __init__(self, response):
        self.response = response

    def execute(self):
        return self.response


class _Reports:
    def __init__(self, response):
        self.response = response
        self.query_kwargs = None

    def query(self, **kwargs):
        self.query_kwargs = kwargs
        return _Request(self.response)


class _Service:
    def __init__(self, response):
        self.reports_resource = _Reports(response)

    def reports(self):
        return self.reports_resource


class _Credentials:
    def __init__(self, *, invalid=False, scopes=()):
        self.invalid = invalid
        self.scopes = set(scopes)

    def has_scopes(self, required):
        return set(required).issubset(self.scopes)

    def authorize(self, http):
        return ("authorized", http)


def _install_credentials(monkeypatch, credentials):
    class FakeStorage:
        def __init__(self, path):
            self.path = path

        def get(self):
            return credentials

    monkeypatch.setattr(youtube_analytics, "Storage", FakeStorage)


def test_fetch_video_metrics_queries_analytics_v2_and_maps_numeric_metrics(
    monkeypatch,
    tmp_path,
):
    token = tmp_path / "worker.py-oauth2.json"
    token.write_text("token", encoding="utf-8")
    credentials = _Credentials(scopes={youtube_analytics.ANALYTICS_READONLY_SCOPE})
    _install_credentials(monkeypatch, credentials)
    response = {
        "columnHeaders": [
            {"name": name, "columnType": "METRIC", "dataType": "INTEGER"}
            for name in youtube_analytics.METRIC_NAMES
        ],
        "rows": [
            [
                "1200",
                "900",
                "450.5",
                "30.25",
                "82.75",
                "41",
                "7",
                "12",
                "2",
            ]
        ],
    }
    service = _Service(response)
    build_calls = []

    def fake_build(name, version, **kwargs):
        build_calls.append((name, version, kwargs))
        return service

    monkeypatch.setattr(youtube_analytics, "build", fake_build)

    metrics = youtube_analytics.fetch_video_metrics(
        "video-123",
        datetime(2026, 7, 1, 10, 0, tzinfo=timezone.utc),
        72,
        token_path=token,
    )

    assert metrics == {
        "views": 1200,
        "engagedViews": 900,
        "estimatedMinutesWatched": 450.5,
        "averageViewDuration": 30.25,
        "averageViewPercentage": 82.75,
        "likes": 41,
        "shares": 7,
        "subscribersGained": 12,
        "subscribersLost": 2,
    }
    assert build_calls[0][0:2] == ("youtubeAnalytics", "v2")
    assert service.reports_resource.query_kwargs == {
        "ids": "channel==MINE",
        "startDate": "2026-07-01",
        "endDate": "2026-07-04",
        "metrics": ",".join(youtube_analytics.METRIC_NAMES),
        "filters": "video==video-123",
    }


def test_fetch_video_metrics_returns_zeroes_for_empty_rows(monkeypatch, tmp_path):
    token = tmp_path / "worker.py-oauth2.json"
    token.write_text("token", encoding="utf-8")
    _install_credentials(
        monkeypatch,
        _Credentials(scopes={youtube_analytics.ANALYTICS_READONLY_SCOPE}),
    )
    monkeypatch.setattr(
        youtube_analytics,
        "build",
        lambda *_args, **_kwargs: _Service({"rows": []}),
    )

    metrics = youtube_analytics.fetch_video_metrics(
        "video-123",
        datetime(2026, 7, 1, tzinfo=timezone.utc),
        24,
        token_path=token,
    )

    assert metrics == {name: 0 for name in youtube_analytics.METRIC_NAMES}


@pytest.mark.parametrize(
    ("token_exists", "credentials", "expected"),
    [
        (
            False,
            None,
            {"status": "missing", "hasAnalyticsReadonlyScope": False},
        ),
        (
            True,
            _Credentials(invalid=True),
            {"status": "invalid", "hasAnalyticsReadonlyScope": False},
        ),
        (
            True,
            _Credentials(scopes={"youtube.upload"}),
            {"status": "ready", "hasAnalyticsReadonlyScope": False},
        ),
        (
            True,
            _Credentials(scopes={youtube_analytics.ANALYTICS_READONLY_SCOPE}),
            {"status": "ready", "hasAnalyticsReadonlyScope": True},
        ),
    ],
)
def test_analytics_oauth_status_is_credential_safe(
    monkeypatch,
    tmp_path,
    token_exists,
    credentials,
    expected,
):
    token = tmp_path / "worker.py-oauth2.json"
    if token_exists:
        token.write_text("token", encoding="utf-8")
    _install_credentials(monkeypatch, credentials)

    result = youtube_analytics.analytics_oauth_status(token)

    assert result == expected
    assert "credentials" not in result
    assert "accessToken" not in result


def test_fetch_video_metrics_rejects_credentials_without_analytics_scope(
    monkeypatch,
    tmp_path,
):
    token = tmp_path / "worker.py-oauth2.json"
    token.write_text("token", encoding="utf-8")
    _install_credentials(
        monkeypatch,
        _Credentials(scopes={"https://www.googleapis.com/auth/youtube.upload"}),
    )

    with pytest.raises(RuntimeError, match="yt-analytics.readonly"):
        youtube_analytics.fetch_video_metrics(
            "video-123",
            datetime(2026, 7, 1, tzinfo=timezone.utc),
            24,
            token_path=token,
        )
