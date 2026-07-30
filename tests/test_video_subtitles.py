import video


def test_topic_subtitles_use_safe_caption_box(monkeypatch):
    captured = {}

    def fake_text_clip(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(video, "TextClip", fake_text_clip)

    clip = video._make_subtitle_text_clip(
        "This caption should wrap instead of leaving the frame",
        video_width=1080,
        text_color="#FFFFFF",
    )

    assert clip is not None
    assert captured["method"] == "caption"
    assert captured["text_align"] == "center"
    assert captured["size"] == (900, None)
    assert captured["font_size"] == 72
