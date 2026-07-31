import youtube_preflight


def test_youtube_preflight_blocks_invalid_url():
    result = youtube_preflight.run_youtube_preflight(
        {
            "youtubeUrl": "https://example.com/video",
            "contentProfile": "kids",
            "captions": True,
        },
        metadata_fetcher=lambda _url: {},
        gemini_text_checker=lambda: (True, "ok"),
        gemini_vision_checker=lambda: (True, "ok"),
        ffmpeg_checker=lambda: (True, "ok"),
        disk_checker=lambda: (True, "ok"),
        upload_oauth_checker=lambda: (True, "ok"),
        analytics_oauth_checker=lambda: (True, "ok"),
        cookies_status_provider=lambda: {"status": "ok", "message": "cookies ok"},
    )

    assert result["ready"] is False
    assert "invalid_url" in result["blockers"]


def test_fetch_youtube_metadata_enables_configured_node_runtime(
    monkeypatch, tmp_path
):
    captured_opts = {}
    node_binary = tmp_path / "node.exe"
    node_binary.write_text("binary", encoding="utf-8")

    class FakeYoutubeDL:
        def __init__(self, opts):
            captured_opts.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url, download):
            assert url == "https://www.youtube.com/watch?v=abc123"
            assert download is False
            return {"id": "abc123"}

    monkeypatch.setenv("YOUTUBE_JS_RUNTIME", str(node_binary))
    monkeypatch.setenv("YOUTUBE_COOKIES_MODE", "off")

    assert youtube_preflight.fetch_youtube_metadata(
        "https://www.youtube.com/watch?v=abc123",
        ydl_factory=FakeYoutubeDL,
    ) == {"id": "abc123"}
    assert captured_opts["js_runtimes"] == {"node": {"path": str(node_binary)}}
    assert captured_opts["remote_components"] == {"ejs:github"}


def test_youtube_preflight_reports_success_with_soft_warnings():
    result = youtube_preflight.run_youtube_preflight(
        {
            "youtubeUrl": "https://www.youtube.com/watch?v=abc123",
            "contentProfile": "kids",
            "captions": True,
        },
        metadata_fetcher=lambda _url: {
            "title": "Source title",
            "uploader": "Creator",
            "duration": 123,
            "subtitles": {},
            "automatic_captions": {},
        },
        gemini_text_checker=lambda: (True, "text ok"),
        gemini_vision_checker=lambda: (True, "vision ok"),
        ffmpeg_checker=lambda: (True, "ffmpeg ok"),
        disk_checker=lambda: (True, "disk ok"),
        upload_oauth_checker=lambda: (True, "upload ok"),
        analytics_oauth_checker=lambda: (False, "analytics consent required"),
        cookies_status_provider=lambda: {"status": "disabled", "message": "cookies disabled"},
    )

    assert result["ready"] is True
    assert result["source"] == {
        "title": "Source title",
        "uploader": "Creator",
        "durationSeconds": 123,
        "sourceVideoId": None,
    }
    assert "no_captions" in result["warnings"]
    assert "analytics_oauth" in result["warnings"]
    assert "youtube_cookies" in result["warnings"]
    assert not result["blockers"]


def test_youtube_preflight_warns_on_gemini_failures_because_worker_has_fallbacks():
    result = youtube_preflight.run_youtube_preflight(
        {
            "youtubeUrl": "https://www.youtube.com/watch?v=abc123",
            "contentProfile": "kids",
        },
        metadata_fetcher=lambda _url: {
            "title": "Source title",
            "uploader": "Creator",
            "duration": 123,
            "subtitles": {"en": []},
            "id": "abc123",
        },
        gemini_text_checker=lambda: (False, "gemini text failed"),
        gemini_vision_checker=lambda: (False, "gemini vision failed"),
        ffmpeg_checker=lambda: (True, "ffmpeg ok"),
        disk_checker=lambda: (True, "disk ok"),
        upload_oauth_checker=lambda: (True, "upload ok"),
        analytics_oauth_checker=lambda: (True, "analytics ok"),
        cookies_status_provider=lambda: {"status": "ok", "message": "cookies ok"},
    )

    assert result["ready"] is True
    assert result["blockers"] == []
    assert "gemini_text" in result["warnings"]
    assert "gemini_vision" in result["warnings"]


def test_youtube_preflight_blocks_unavailable_video_and_missing_gemini():
    result = youtube_preflight.run_youtube_preflight(
        {
            "youtubeUrl": "https://www.youtube.com/watch?v=abc123",
            "contentProfile": "kids",
        },
        metadata_fetcher=lambda _url: (_ for _ in ()).throw(RuntimeError("Video unavailable")),
        gemini_text_checker=lambda: (False, "gemini text failed"),
        gemini_vision_checker=lambda: (False, "gemini vision failed"),
        ffmpeg_checker=lambda: (True, "ffmpeg ok"),
        disk_checker=lambda: (True, "disk ok"),
        upload_oauth_checker=lambda: (True, "upload ok"),
        analytics_oauth_checker=lambda: (True, "analytics ok"),
        cookies_status_provider=lambda: {"status": "ok", "message": "cookies ok"},
    )

    assert result["ready"] is False
    assert "source_available" in result["blockers"]
    assert "gemini_text" in result["warnings"]
    assert "gemini_vision" in result["warnings"]
