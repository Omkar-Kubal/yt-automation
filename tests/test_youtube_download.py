from pathlib import Path

import pytest

import source_download


def test_supported_youtube_url_accepts_youtube_and_youtu_be():
    assert source_download.is_supported_youtube_url("https://youtu.be/abc123")
    assert source_download.is_supported_youtube_url(
        "https://www.youtube.com/watch?v=abc123"
    )


def test_supported_youtube_url_rejects_non_youtube_hosts():
    assert not source_download.is_supported_youtube_url("https://example.com/video")
    assert not source_download.is_supported_youtube_url("not-a-url")


def test_channel_url_detection_accepts_channel_urls():
    assert source_download.is_supported_youtube_channel_url(
        "https://www.youtube.com/@OpenAI"
    )
    assert source_download.is_supported_youtube_channel_url(
        "https://www.youtube.com/channel/UC123"
    )


def test_channel_url_detection_rejects_direct_video_urls():
    assert not source_download.is_supported_youtube_channel_url(
        "https://www.youtube.com/watch?v=abc123"
    )
    assert not source_download.is_supported_youtube_channel_url(
        "https://youtu.be/abc123"
    )


def test_list_channel_video_urls_returns_latest_watch_urls(monkeypatch):
    captured_opts = {}

    class FakeYoutubeDL:
        def __init__(self, opts):
            captured_opts.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url, download):
            assert url == "https://www.youtube.com/@OpenAI/videos"
            assert download is False
            return {
                "entries": [
                    {"id": "one", "url": "https://www.youtube.com/watch?v=one"},
                    {"id": "two"},
                    None,
                ]
            }

    monkeypatch.setenv("YOUTUBE_COOKIES_MODE", "off")

    urls = source_download.list_channel_video_urls(
        "https://www.youtube.com/@OpenAI",
        limit=2,
        ydl_factory=FakeYoutubeDL,
    )

    assert urls == [
        "https://www.youtube.com/watch?v=one",
        "https://www.youtube.com/watch?v=two",
    ]
    assert captured_opts["extract_flat"] is True
    assert captured_opts["playlistend"] == 2


def test_list_channel_video_urls_retries_without_cookies_when_browser_cookie_copy_fails(
    monkeypatch,
):
    attempts = []

    class FakeYoutubeDL:
        def __init__(self, opts):
            attempts.append(dict(opts))

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url, download):
            if len(attempts) == 1:
                raise RuntimeError("Could not copy Chrome cookie database")
            return {"entries": [{"id": "latest"}]}

    monkeypatch.setenv("YOUTUBE_COOKIES_MODE", "browser")
    monkeypatch.setenv("YOUTUBE_COOKIES_BROWSER", "chrome")

    urls = source_download.list_channel_video_urls(
        "https://www.youtube.com/@OpenAI",
        ydl_factory=FakeYoutubeDL,
    )

    assert urls == ["https://www.youtube.com/watch?v=latest"]
    assert "cookiesfrombrowser" in attempts[0]
    assert "cookiesfrombrowser" not in attempts[1]


def test_download_youtube_channel_downloads_latest_urls(monkeypatch, tmp_path):
    monkeypatch.setattr(
        source_download,
        "list_channel_video_urls",
        lambda channel_url, limit, ydl_factory=None: [
            "https://www.youtube.com/watch?v=one",
            "https://www.youtube.com/watch?v=two",
        ],
    )

    def fake_download(url, output_dir=None, ydl_factory=None):
        return tmp_path / f"{url.rsplit('=', 1)[-1]}.mp4"

    monkeypatch.setattr(source_download, "download_youtube_video", fake_download)

    paths = source_download.download_youtube_channel(
        "https://www.youtube.com/@OpenAI",
        limit=2,
        output_dir=tmp_path,
    )

    assert paths == [tmp_path / "one.mp4", tmp_path / "two.mp4"]


def test_download_youtube_video_uses_safe_output_template(tmp_path):
    captured_opts = {}

    class FakeYoutubeDL:
        def __init__(self, opts):
            captured_opts.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url, download):
            assert url == "https://youtu.be/abc123"
            assert download is True
            return {"id": "abc123", "ext": "mp4"}

        def prepare_filename(self, info):
            return str(tmp_path / f"{info['id']}.{info['ext']}")

    result = source_download.download_youtube_video(
        "https://youtu.be/abc123",
        output_dir=tmp_path,
        ydl_factory=FakeYoutubeDL,
    )

    assert result == tmp_path / "abc123.mp4"
    assert captured_opts["format"] == (
        "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/"
        "best[height<=1080][ext=mp4]/best[height<=1080]/best"
    )
    assert captured_opts["merge_output_format"] == "mp4"
    assert captured_opts["noplaylist"] is True
    assert captured_opts["windowsfilenames"] is True
    assert captured_opts["writesubtitles"] is True
    assert captured_opts["writeautomaticsub"] is True
    assert captured_opts["subtitlesformat"] == "vtt"
    assert "max_filesize" not in captured_opts
    assert str(tmp_path) in captured_opts["outtmpl"]


def test_download_youtube_video_adds_browser_cookie_options(monkeypatch, tmp_path):
    captured_opts = {}

    class FakeYoutubeDL:
        def __init__(self, opts):
            captured_opts.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url, download):
            return {"id": "abc123", "ext": "mp4"}

        def prepare_filename(self, info):
            return str(tmp_path / f"{info['id']}.{info['ext']}")

    monkeypatch.setenv("YOUTUBE_COOKIES_MODE", "browser")
    monkeypatch.setenv("YOUTUBE_COOKIES_BROWSER", "chrome")
    monkeypatch.setenv("YOUTUBE_COOKIES_PROFILE", "Default")

    source_download.download_youtube_video(
        "https://youtu.be/abc123",
        output_dir=tmp_path,
        ydl_factory=FakeYoutubeDL,
    )

    assert captured_opts["cookiesfrombrowser"] == ("chrome", "Default", None, None)


def test_download_youtube_video_passes_configured_ffmpeg_location(monkeypatch, tmp_path):
    captured_opts = {}
    ffmpeg_binary = tmp_path / "ffmpeg.exe"
    ffmpeg_binary.write_text("binary")

    class FakeYoutubeDL:
        def __init__(self, opts):
            captured_opts.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url, download):
            return {"id": "abc123", "ext": "mp4"}

        def prepare_filename(self, info):
            return str(tmp_path / f"{info['id']}.{info['ext']}")

    monkeypatch.setenv("FFMPEG_BINARY", str(ffmpeg_binary))
    monkeypatch.setenv("YOUTUBE_COOKIES_MODE", "off")

    source_download.download_youtube_video(
        "https://youtu.be/abc123",
        output_dir=tmp_path,
        ydl_factory=FakeYoutubeDL,
    )

    assert captured_opts["ffmpeg_location"] == str(ffmpeg_binary)


def test_download_youtube_video_enables_configured_node_runtime(monkeypatch, tmp_path):
    captured_opts = {}
    node_binary = tmp_path / "node.exe"
    node_binary.write_text("binary")

    class FakeYoutubeDL:
        def __init__(self, opts):
            captured_opts.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url, download):
            return {"id": "abc123", "ext": "mp4"}

        def prepare_filename(self, info):
            return str(tmp_path / f"{info['id']}.{info['ext']}")

    monkeypatch.setenv("YOUTUBE_JS_RUNTIME", str(node_binary))
    monkeypatch.setenv("YOUTUBE_COOKIES_MODE", "off")

    source_download.download_youtube_video(
        "https://youtu.be/abc123",
        output_dir=tmp_path,
        ydl_factory=FakeYoutubeDL,
    )

    assert captured_opts["js_runtimes"] == {"node": {"path": str(node_binary)}}
    assert captured_opts["remote_components"] == {"ejs:github"}


def test_download_youtube_video_omits_cookies_when_disabled(monkeypatch, tmp_path):
    captured_opts = {}

    class FakeYoutubeDL:
        def __init__(self, opts):
            captured_opts.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url, download):
            return {"id": "abc123", "ext": "mp4"}

        def prepare_filename(self, info):
            return str(tmp_path / f"{info['id']}.{info['ext']}")

    monkeypatch.setenv("YOUTUBE_COOKIES_MODE", "off")

    source_download.download_youtube_video(
        "https://youtu.be/abc123",
        output_dir=tmp_path,
        ydl_factory=FakeYoutubeDL,
    )

    assert "cookiesfrombrowser" not in captured_opts


def test_download_youtube_video_retries_once_on_cookie_auth_failure(
    monkeypatch, tmp_path
):
    attempts = []

    class FakeYoutubeDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url, download):
            attempts.append(url)
            if len(attempts) == 1:
                raise RuntimeError("Sign in to confirm you're not a bot")
            return {"id": "abc123", "ext": "mp4"}

        def prepare_filename(self, info):
            return str(tmp_path / f"{info['id']}.{info['ext']}")

    monkeypatch.setenv("YOUTUBE_COOKIES_MODE", "browser")

    result = source_download.download_youtube_video(
        "https://youtu.be/abc123",
        output_dir=tmp_path,
        ydl_factory=FakeYoutubeDL,
    )

    assert result == tmp_path / "abc123.mp4"
    assert attempts == ["https://youtu.be/abc123", "https://youtu.be/abc123"]


def test_download_youtube_video_retries_without_cookies_when_browser_cookie_copy_fails(
    monkeypatch, tmp_path
):
    attempts = []

    class FakeYoutubeDL:
        def __init__(self, opts):
            attempts.append(dict(opts))

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url, download):
            if len(attempts) == 1:
                raise RuntimeError("Could not copy Chrome cookie database")
            return {"id": "abc123", "ext": "mp4"}

        def prepare_filename(self, info):
            return str(tmp_path / f"{info['id']}.{info['ext']}")

    monkeypatch.setenv("YOUTUBE_COOKIES_MODE", "browser")
    monkeypatch.setenv("YOUTUBE_COOKIES_BROWSER", "chrome")

    result = source_download.download_youtube_video(
        "https://youtu.be/abc123",
        output_dir=tmp_path,
        ydl_factory=FakeYoutubeDL,
    )

    assert result == tmp_path / "abc123.mp4"
    assert "cookiesfrombrowser" in attempts[0]
    assert "cookiesfrombrowser" not in attempts[1]


def test_download_youtube_video_rejects_invalid_url(tmp_path):
    with pytest.raises(ValueError, match="Only YouTube URLs are supported"):
        source_download.download_youtube_video(
            "https://example.com/video",
            output_dir=tmp_path,
            ydl_factory=None,
        )
