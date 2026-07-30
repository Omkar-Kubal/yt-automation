import os
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGED_FFMPEG = (
    PROJECT_ROOT
    / ".venv"
    / "Lib"
    / "site-packages"
    / "imageio_ffmpeg"
    / "binaries"
    / "ffmpeg-win-x86_64-v7.1.exe"
)

os.environ["PEXELS_API_KEY"] = "test-key"
os.environ["TIKTOK_SESSION_ID"] = "test-session"
os.environ["IMAGEMAGICK_BINARY"] = str(PACKAGED_FFMPEG)
os.environ["FFMPEG_BINARY"] = str(PACKAGED_FFMPEG)
os.environ["DATABASE_URL"] = "sqlite:///moneyprinter_api_download_bootstrap.db"

import main


@pytest.fixture
def client():
    return main.app.test_client()


def test_download_youtube_requires_url(client):
    response = client.post("/api/download-youtube", json={})

    assert response.status_code == 400
    payload = response.get_json()
    assert payload["status"] == "error"
    assert payload["message"] == "url is required."


def test_download_youtube_returns_downloaded_path(client, monkeypatch, tmp_path):
    downloaded = tmp_path / "abc123.mp4"

    def fake_download(url):
        assert url == "https://youtu.be/abc123"
        return downloaded

    monkeypatch.setattr(main, "download_youtube_video", fake_download)

    response = client.post(
        "/api/download-youtube",
        json={"url": "https://youtu.be/abc123"},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload == {
        "status": "success",
        "message": "Video downloaded.",
        "path": str(downloaded),
        "fileName": "abc123.mp4",
    }


def test_download_youtube_channel_returns_downloaded_paths(client, monkeypatch, tmp_path):
    downloaded = [tmp_path / "one.mp4", tmp_path / "two.mp4"]

    def fake_channel_download(url, limit):
        assert url == "https://www.youtube.com/@OpenAI"
        assert limit == 2
        return downloaded

    monkeypatch.setattr(main, "download_youtube_channel", fake_channel_download)

    response = client.post(
        "/api/download-youtube",
        json={"url": "https://www.youtube.com/@OpenAI", "sourceType": "channel", "limit": 2},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload == {
        "status": "success",
        "message": "Downloaded 2 video(s).",
        "paths": [str(path) for path in downloaded],
        "fileNames": ["one.mp4", "two.mp4"],
    }


def test_youtube_cookies_status_returns_safe_metadata(client, monkeypatch):
    monkeypatch.setattr(
        main,
        "get_youtube_cookie_status",
        lambda: {
            "status": "ok",
            "browser": "chrome",
            "profile": "Default",
            "lastCheckedAt": "2026-07-25T12:00:00+00:00",
            "lastSuccessAt": "2026-07-25T12:00:00+00:00",
            "message": "Browser cookies are readable.",
        },
    )

    response = client.get("/api/youtube-cookies/status")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["status"] == "success"
    assert payload["cookies"]["browser"] == "chrome"
    assert "cookie" not in payload["cookies"]


def test_download_youtube_cookie_failure_returns_safe_message(client, monkeypatch):
    def fake_download(url):
        raise RuntimeError("Sign in to confirm you're not a bot with cookie abc123")

    monkeypatch.setattr(main, "download_youtube_video", fake_download)

    response = client.post(
        "/api/download-youtube",
        json={"url": "https://youtu.be/abc123"},
    )

    assert response.status_code == 500
    payload = response.get_json()
    assert payload["status"] == "error"
    assert payload["message"] == (
        "Could not read valid YouTube cookies. Sign in to YouTube in Chrome."
    )
    assert "abc123" not in payload["message"]
