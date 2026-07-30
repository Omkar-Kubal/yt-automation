import youtube_cookies


def test_get_cookies_from_browser_uses_chrome_default(monkeypatch):
    monkeypatch.setenv("YOUTUBE_COOKIES_MODE", "browser")
    monkeypatch.delenv("YOUTUBE_COOKIES_BROWSER", raising=False)
    monkeypatch.delenv("YOUTUBE_COOKIES_PROFILE", raising=False)

    assert youtube_cookies.get_cookies_from_browser() == (
        "chrome",
        None,
        None,
        None,
    )


def test_get_cookies_from_browser_includes_profile(monkeypatch):
    monkeypatch.setenv("YOUTUBE_COOKIES_MODE", "browser")
    monkeypatch.setenv("YOUTUBE_COOKIES_BROWSER", "edge")
    monkeypatch.setenv("YOUTUBE_COOKIES_PROFILE", "Profile 1")

    assert youtube_cookies.get_cookies_from_browser() == (
        "edge",
        "Profile 1",
        None,
        None,
    )


def test_get_cookies_from_browser_returns_none_when_disabled(monkeypatch):
    monkeypatch.setenv("YOUTUBE_COOKIES_MODE", "off")

    assert youtube_cookies.get_cookies_from_browser() is None


def test_cookie_auth_error_detection_matches_youtube_login_errors():
    assert youtube_cookies.is_cookie_auth_error(
        RuntimeError("Sign in to confirm you're not a bot")
    )
    assert youtube_cookies.is_cookie_auth_error(
        RuntimeError("Could not copy Chrome cookie database")
    )
    assert not youtube_cookies.is_cookie_auth_error(RuntimeError("network timeout"))


def test_status_reports_disabled_without_secret_details(monkeypatch):
    monkeypatch.setenv("YOUTUBE_COOKIES_MODE", "off")

    status = youtube_cookies.get_youtube_cookie_status()

    assert status["status"] == "disabled"
    assert status["browser"] == "chrome"
    assert "cookie" not in status


def test_validate_youtube_cookies_uses_youtube_test_url(monkeypatch):
    seen = {}

    class FakeYoutubeDL:
        def __init__(self, opts):
            seen["opts"] = opts

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url, download):
            seen["url"] = url
            seen["download"] = download
            return {"id": "abc123"}

    monkeypatch.setenv("YOUTUBE_COOKIES_MODE", "browser")
    monkeypatch.delenv("YOUTUBE_COOKIE_TEST_URL", raising=False)

    assert youtube_cookies.validate_youtube_cookies(ydl_factory=FakeYoutubeDL)
    assert "youtube.com/watch" in seen["url"]
    assert seen["download"] is False
    assert seen["opts"]["cookiesfrombrowser"][0] == "chrome"
