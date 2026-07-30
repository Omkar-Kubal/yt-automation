import os

import pytest


os.environ.setdefault("PEXELS_API_KEY", "test-key")
os.environ.setdefault("IMAGEMAGICK_BINARY", "/bin/echo")
os.environ.setdefault("FFMPEG_BINARY", "/bin/echo")
os.environ.setdefault("DATABASE_URL", "sqlite:///moneyprinter_system_health_bootstrap.db")

import main
import system_health


@pytest.fixture
def health_client(monkeypatch, session_factory):
    monkeypatch.setattr(main, "SessionLocal", session_factory)
    return main.app.test_client()


def test_system_health_endpoint_returns_separate_checks(health_client, monkeypatch):
    monkeypatch.setattr(
        main,
        "collect_system_health",
        lambda: {
            "status": "warning",
            "checks": {
                "backend": {"status": "ok", "message": "Backend API is running."},
                "worker": {"status": "warning", "message": "Worker heartbeat is stale."},
                "geminiText": {"status": "ok", "message": "Gemini text is reachable."},
                "geminiVision": {"status": "ok", "message": "Gemini vision is reachable."},
                "youtubeOAuth": {"status": "ok", "message": "Upload OAuth is ready."},
                "youtubeAnalytics": {"status": "ok", "message": "Analytics OAuth is ready."},
                "youtubeCookies": {"status": "warning", "message": "Cookies are disabled."},
                "ffmpeg": {"status": "ok", "message": "FFmpeg found."},
                "disk": {"status": "ok", "message": "Temp folder is writable."},
                "omniroute": {"status": "info", "message": "OmniRoute is informational."},
            },
        },
    )

    response = health_client.get("/api/system/health")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["status"] == "success"
    assert payload["health"]["status"] == "warning"
    assert set(payload["health"]["checks"]) >= {
        "backend",
        "worker",
        "geminiText",
        "geminiVision",
        "youtubeOAuth",
        "youtubeAnalytics",
        "youtubeCookies",
        "ffmpeg",
        "disk",
        "omniroute",
    }


def test_collect_system_health_rolls_up_warnings(monkeypatch):
    monkeypatch.setattr(
        system_health,
        "read_worker_heartbeat",
        lambda max_age_seconds=15: {"status": "missing", "fresh": False},
    )
    monkeypatch.setattr(system_health, "_check_gemini_text", lambda: ("ok", "Text ok"))
    monkeypatch.setattr(system_health, "_check_gemini_vision", lambda: ("ok", "Vision ok"))
    monkeypatch.setattr(system_health, "_check_youtube_oauth", lambda: ("ok", "Upload ok"))
    monkeypatch.setattr(system_health, "_check_youtube_analytics", lambda: ("ok", "Analytics ok"))
    monkeypatch.setattr(system_health, "_check_youtube_cookies", lambda: ("warning", "Cookies warning"))
    monkeypatch.setattr(system_health, "_check_ffmpeg", lambda: ("ok", "FFmpeg ok"))
    monkeypatch.setattr(system_health, "_check_disk", lambda: ("ok", "Disk ok"))
    monkeypatch.setattr(system_health, "_check_omniroute", lambda: ("info", "OmniRoute info"))

    health = system_health.collect_system_health()

    assert health["status"] == "warning"
    assert health["checks"]["worker"]["status"] == "warning"
