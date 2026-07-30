from pathlib import Path

import clip_cutter
from youtube_repurpose import ClipWindow


def test_cut_repurpose_clip_keeps_original_audio_and_applies_crop(tmp_path, monkeypatch):
    captured = {}

    def fake_crop_filter(source_path, start_seconds, duration):
        assert source_path == str(tmp_path / "source.mp4")
        assert start_seconds == 5
        assert duration == 15
        return "crop=ih*9/16:ih:(iw-ih*9/16)*0.5:0,scale=1080:1920", "face"

    def fake_run(command, check, capture_output, text):
        captured["command"] = command

        class Result:
            returncode = 0
            stderr = ""

        return Result()

    monkeypatch.setattr(clip_cutter, "get_smart_crop_filter", fake_crop_filter)
    monkeypatch.setattr(clip_cutter.subprocess, "run", fake_run)
    monkeypatch.setattr(clip_cutter, "choose_random_song", lambda: None)

    output_path, method = clip_cutter.cut_repurpose_clip(
        source_path=tmp_path / "source.mp4",
        clip_window=ClipWindow(start=5, end=20, reason="test"),
        output_dir=tmp_path / "Creator",
        filename="clip_001.mp4",
        use_music=False,
        subtitles=None,
    )

    command = captured["command"]
    assert output_path == tmp_path / "Creator" / "clip_001.mp4"
    assert method == "face"
    assert "-map" in command
    assert "0:v:0" in command
    assert "0:a?" in command
    assert "-vf" in command
    assert "crop=ih*9/16" in command[command.index("-vf") + 1]
    assert command[command.index("-crf") + 1] == "18"
    assert "-pix_fmt" in command
    assert command[command.index("-pix_fmt") + 1] == "yuv420p"
    assert str(output_path) == command[-1]


def test_cut_repurpose_clip_mixes_optional_background_music(tmp_path, monkeypatch):
    captured = {}
    song = tmp_path / "song.mp3"
    song.write_bytes(b"song")

    monkeypatch.setattr(
        clip_cutter,
        "get_smart_crop_filter",
        lambda *_args: ("scale=1080:1920", "center"),
    )
    monkeypatch.setattr(clip_cutter, "choose_random_song", lambda: str(song))

    def fake_run(command, check, capture_output, text):
        captured["command"] = command

        class Result:
            returncode = 0
            stderr = ""

        return Result()

    monkeypatch.setattr(clip_cutter.subprocess, "run", fake_run)

    clip_cutter.cut_repurpose_clip(
        source_path=tmp_path / "source.mp4",
        clip_window=ClipWindow(start=0, end=10, reason="test"),
        output_dir=tmp_path / "Creator",
        filename="clip_001.mp4",
        use_music=True,
        subtitles=tmp_path / "clip.srt",
    )

    command = captured["command"]
    assert "-filter_complex" in command
    assert str(song) in command
    assert "subtitles=" in command[command.index("-filter_complex") + 1]
    assert (
        "amix=inputs=2:duration=first:dropout_transition=0"
        in command[command.index("-filter_complex") + 1]
    )


def test_cut_repurpose_clip_styles_subtitles_inside_vertical_frame(tmp_path, monkeypatch):
    captured = {}

    monkeypatch.setattr(
        clip_cutter,
        "get_smart_crop_filter",
        lambda *_args: ("scale=1080:1920", "center"),
    )
    monkeypatch.setattr(clip_cutter, "choose_random_song", lambda: None)

    def fake_run(command, check, capture_output, text):
        captured["command"] = command

        class Result:
            returncode = 0
            stderr = ""

        return Result()

    monkeypatch.setattr(clip_cutter.subprocess, "run", fake_run)

    clip_cutter.cut_repurpose_clip(
        source_path=tmp_path / "source.mp4",
        clip_window=ClipWindow(start=0, end=10, reason="test"),
        output_dir=tmp_path / "Creator",
        filename="clip_001.mp4",
        use_music=False,
        subtitles=tmp_path / "clip.srt",
    )

    command = captured["command"]
    video_filter = command[command.index("-vf") + 1]
    assert "subtitles=" in video_filter
    assert "original_size=1080x1920" in video_filter
    assert "force_style=" in video_filter
    assert "FontSize=9" in video_filter
    assert "Alignment=2" in video_filter
    assert "MarginL=90" in video_filter
    assert "MarginR=90" in video_filter
    assert "MarginV=220" in video_filter
    assert "WrapStyle=0" in video_filter


def test_cut_repurpose_clip_can_disable_face_framing_and_original_audio(
    tmp_path, monkeypatch
):
    captured = {}
    smart_crop_calls = []
    monkeypatch.setattr(
        clip_cutter,
        "get_smart_crop_filter",
        lambda *_args: smart_crop_calls.append(True) or ("smart", "face"),
    )
    monkeypatch.setattr(
        clip_cutter,
        "get_center_crop_filter",
        lambda: "center-crop",
    )
    monkeypatch.setattr(clip_cutter, "choose_random_song", lambda: None)

    def fake_run(command, check, capture_output, text):
        captured["command"] = command

        class Result:
            returncode = 0
            stderr = ""

        return Result()

    monkeypatch.setattr(clip_cutter.subprocess, "run", fake_run)

    _path, method = clip_cutter.cut_repurpose_clip(
        source_path=tmp_path / "source.mp4",
        clip_window=ClipWindow(start=0, end=10, reason="test"),
        output_dir=tmp_path / "Creator",
        filename="clip.mp4",
        use_music=False,
        subtitles=None,
        face_framing=False,
        use_original_audio=False,
    )

    command = captured["command"]
    assert smart_crop_calls == []
    assert method == "center"
    assert command[command.index("-vf") + 1] == "center-crop"
    assert "-an" in command
    assert "0:a?" not in command
