from pathlib import Path

import clip_qa


def test_clip_qa_passes_expected_render(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video")
    subtitles = tmp_path / "clip.srt"
    subtitles.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nHello there\n\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        clip_qa,
        "probe_media",
        lambda _path: {
            "durationSeconds": 30.0,
            "width": 1080,
            "height": 1920,
            "hasAudio": True,
        },
    )
    monkeypatch.setattr(clip_qa, "detect_black_edges", lambda _path: [])

    result = clip_qa.run_clip_qa(
        video,
        {
            "durationSeconds": 30,
            "contentProfile": "kids",
            "cropConfidence": 82,
            "subtitlesPath": str(subtitles),
        },
        captions_enabled=True,
    )

    assert result["qaStatus"] == "passed"
    assert result["qaWarnings"] == []
    assert all(check["status"] == "passed" for check in result["qaChecks"])


def test_clip_qa_flags_caption_and_crop_warnings(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video")
    subtitles = tmp_path / "clip.srt"
    subtitles.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\n"
        "This caption line is intentionally much too long for the safe area\n"
        "Line two\n"
        "Line three\n\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        clip_qa,
        "probe_media",
        lambda _path: {
            "durationSeconds": 24.0,
            "width": 1080,
            "height": 1920,
            "hasAudio": True,
        },
    )
    monkeypatch.setattr(clip_qa, "detect_black_edges", lambda _path: [])

    result = clip_qa.run_clip_qa(
        video,
        {
            "durationSeconds": 30,
            "contentProfile": "kids",
            "cropConfidence": 45,
            "subtitlesPath": str(subtitles),
        },
        captions_enabled=True,
    )

    assert result["qaStatus"] == "warning"
    assert "Caption block exceeds the two-line safe area." in result["qaWarnings"]
    assert "Crop confidence is low." in result["qaWarnings"]


def test_clip_qa_fails_missing_audio_or_bad_size(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video")
    monkeypatch.setattr(
        clip_qa,
        "probe_media",
        lambda _path: {
            "durationSeconds": 30.0,
            "width": 720,
            "height": 1280,
            "hasAudio": False,
        },
    )
    monkeypatch.setattr(clip_qa, "detect_black_edges", lambda _path: ["first"])

    result = clip_qa.run_clip_qa(
        video,
        {"durationSeconds": 30, "contentProfile": "legacy"},
        captions_enabled=False,
    )

    assert result["qaStatus"] == "failed"
    assert "Rendered output is not 1080x1920." in result["qaWarnings"]
    assert "Rendered output has no audio stream." in result["qaWarnings"]
    assert "Possible black frame detected at first frame." in result["qaWarnings"]
