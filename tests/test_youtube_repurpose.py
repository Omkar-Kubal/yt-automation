from pathlib import Path

import pytest

import kids_analysis
import kids_captions
import youtube_repurpose


def test_sanitize_output_folder_name_keeps_channel_names_filesystem_safe():
    assert youtube_repurpose.sanitize_output_folder_name("Creator: One!") == "Creator_One"
    assert youtube_repurpose.sanitize_output_folder_name("   ") == "unknown_youtuber"


def test_default_clip_windows_are_bounded_by_source_duration():
    windows = youtube_repurpose.default_clip_windows(
        source_duration=75,
        clip_count=3,
        clip_duration=30,
    )

    assert windows == [
        youtube_repurpose.ClipWindow(start=0, end=30, reason="Auto-selected segment 1"),
        youtube_repurpose.ClipWindow(start=30, end=60, reason="Auto-selected segment 2"),
        youtube_repurpose.ClipWindow(start=60, end=75, reason="Auto-selected segment 3"),
    ]


def test_parse_vtt_transcript_segments(tmp_path):
    subtitles = tmp_path / "source.en.vtt"
    subtitles.write_text(
        """WEBVTT

00:00:05.000 --> 00:00:08.500
This is the hook.

00:00:12.000 --> 00:00:15.000
This is the payoff.
""",
        encoding="utf-8",
    )

    segments = youtube_repurpose.parse_vtt_transcript(subtitles)

    assert segments == [
        youtube_repurpose.TranscriptSegment(start=5, end=8, text="This is the hook."),
        youtube_repurpose.TranscriptSegment(start=12, end=15, text="This is the payoff."),
    ]


def test_kids_vision_prompt_includes_local_signal_evidence(monkeypatch, tmp_path):
    sheet = tmp_path / "candidate.jpg"
    sheet.write_bytes(b"image")
    candidate = youtube_repurpose.KidsCandidate(
        start=10,
        end=40,
        reason="scene boundary",
        signals={
            "openingClarity": 0.8,
            "visualEnergy": 0.7,
            "characterFocus": 0.6,
            "narrativeCompleteness": 0.9,
            "loopability": 0.5,
            "cropSafety": 0.75,
        },
        fingerprint="abc",
    )
    prompts = []
    monkeypatch.setattr(
        youtube_repurpose,
        "generate_vision_response",
        lambda prompt, _paths, _model: prompts.append(prompt)
        or '{"openingClarity":80,"visualEnergy":70,"characterFocus":60,'
        '"narrativeCompleteness":90,"loopability":50,"cropSafety":75}',
    )

    youtube_repurpose._score_kids_contact_sheet(sheet, candidate, "vision")

    assert '"openingClarity": 0.8' in prompts[0]
    assert '"cropSafety": 0.75' in prompts[0]


def test_select_clip_windows_uses_ai_when_transcript_is_available(monkeypatch):
    prompts = []

    def fake_generate_response(prompt, ai_model):
        prompts.append((prompt, ai_model))
        return """
        [
          {"start": 7, "end": 37, "reason": "Strong opening hook"},
          {"start": 40, "end": 70, "reason": "Clear payoff"}
        ]
        """

    monkeypatch.setattr(youtube_repurpose, "generate_response", fake_generate_response)

    windows = youtube_repurpose.select_clip_windows(
        transcript=[
            youtube_repurpose.TranscriptSegment(5, 9, "This is the hook."),
            youtube_repurpose.TranscriptSegment(40, 45, "This is the payoff."),
        ],
        source_duration=120,
        clip_count=2,
        clip_duration=30,
        ai_model="auto",
    )

    assert windows == [
        youtube_repurpose.ClipWindow(start=7, end=37, reason="Strong opening hook"),
        youtube_repurpose.ClipWindow(start=40, end=70, reason="Clear payoff"),
    ]
    assert "This is the hook." in prompts[0][0]
    assert prompts[0][1] == "auto"


def test_select_clip_windows_falls_back_when_ai_fails(monkeypatch):
    def fake_generate_response(prompt, ai_model):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(youtube_repurpose, "generate_response", fake_generate_response)

    windows = youtube_repurpose.select_clip_windows(
        transcript=[youtube_repurpose.TranscriptSegment(5, 9, "usable text")],
        source_duration=65,
        clip_count=2,
        clip_duration=30,
        ai_model="auto",
    )

    assert windows == [
        youtube_repurpose.ClipWindow(start=0, end=30, reason="Auto-selected segment 1"),
        youtube_repurpose.ClipWindow(start=30, end=60, reason="Auto-selected segment 2"),
    ]


def test_generate_clip_upload_metadata_uses_ai_json(monkeypatch):
    def fake_generate_response(prompt, ai_model):
        assert "Strong opening hook" in prompt
        assert ai_model == "auto"
        return """
        {
          "title": "Money Won't Save You",
          "description": "A sharp money lesson for founders.",
          "keywords": ["money", "founders", "wealth"],
          "hashtags": ["#Money", "#Founders", "#Shorts"]
        }
        """

    monkeypatch.setattr(youtube_repurpose, "generate_response", fake_generate_response)

    metadata = youtube_repurpose.generate_clip_upload_metadata(
        source_title="Long Money Podcast Episode",
        source_url="https://youtu.be/abc123",
        uploader_name="Creator Name",
        clip_window=youtube_repurpose.ClipWindow(7, 37, "Strong opening hook"),
        clip_number=1,
        transcript=[
            youtube_repurpose.TranscriptSegment(7, 9, "Money will not solve this."),
        ],
        ai_model="auto",
    )

    assert metadata.title == "Money Won't Save You"
    assert "A sharp money lesson for founders." in metadata.description
    assert "Source: https://youtu.be/abc123" in metadata.description
    assert metadata.keywords == ["money", "founders", "wealth"]
    assert "#Shorts" in metadata.description


def test_generate_clip_upload_metadata_falls_back_when_ai_fails(monkeypatch):
    monkeypatch.setattr(
        youtube_repurpose,
        "generate_response",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("offline")),
    )

    metadata = youtube_repurpose.generate_clip_upload_metadata(
        source_title="A Very Long Source Title That Needs To Be Trimmed For Shorts Upload",
        source_url="https://youtu.be/abc123",
        uploader_name="Creator Name",
        clip_window=youtube_repurpose.ClipWindow(0, 30, "Strong opening hook"),
        clip_number=2,
        transcript=[],
        ai_model="auto",
    )

    assert metadata.title == "Strong opening hook"
    assert "Source: https://youtu.be/abc123" in metadata.description
    assert metadata.keywords == ["shorts", "creator name", "strong opening hook"]


def test_build_repurpose_output_dir_uses_uploader_name(tmp_path, monkeypatch):
    monkeypatch.setattr(youtube_repurpose, "TEMP_DIR", tmp_path)

    output_dir = youtube_repurpose.build_repurpose_output_dir("Some/Creator")

    assert output_dir == tmp_path / "Some_Creator"


def test_run_pipeline_downloads_video_and_writes_clips_under_uploader_folder(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("ASSEMBLY_AI_API_KEY", raising=False)
    downloaded = tmp_path / "source.mp4"
    downloaded.write_bytes(b"not a real video")
    calls = []
    persisted = []

    def fake_download(url, output_dir=None):
        assert url == "https://www.youtube.com/watch?v=abc123"
        return downloaded, {
            "uploader": "Creator Name",
            "duration": 45,
            "id": "abc123",
        }

    def fake_cut(
        source_path,
        clip_window,
        output_dir,
        filename,
        use_music,
        subtitles,
        **_kwargs,
    ):
        calls.append((source_path, clip_window, output_dir, filename, use_music, subtitles))
        output_dir.mkdir(parents=True, exist_ok=True)
        clip_path = output_dir / filename
        clip_path.write_bytes(b"clip")
        return clip_path, "face"

    monkeypatch.setattr(youtube_repurpose, "download_youtube_video_with_info", fake_download)
    monkeypatch.setattr(youtube_repurpose, "cut_repurpose_clip", fake_cut)
    monkeypatch.setattr(youtube_repurpose, "TEMP_DIR", tmp_path)

    logs = []
    result = youtube_repurpose.run_youtube_repurpose_pipeline(
        data={
            "youtubeUrl": "https://www.youtube.com/watch?v=abc123",
            "clipCount": 2,
            "clipDuration": 30,
            "useMusic": True,
        },
        job_id="job-123",
        is_cancelled=lambda: False,
        on_log=lambda message, level: logs.append((message, level)),
        on_clip_rendered=lambda path, metadata: persisted.append((path, metadata)),
    )

    output_dir = tmp_path / "Creator_Name" / "job-123"
    assert result == str(output_dir)
    assert [call[1] for call in calls] == [
        youtube_repurpose.ClipWindow(start=0, end=30, reason="Auto-selected segment 1"),
        youtube_repurpose.ClipWindow(start=30, end=45, reason="Auto-selected segment 2"),
    ]
    assert calls[0][2] == output_dir
    assert calls[0][4] is True
    assert output_dir.joinpath("clip_001.mp4").exists()
    assert len(persisted) == 2
    assert persisted[0][0] == output_dir / "clip_001.mp4"
    assert persisted[0][1]["sourceCreator"] == "Creator Name"
    assert persisted[0][1]["uploadStatus"] == "not_requested"
    assert ("[+] Saved 2 clip(s) under " + str(output_dir), "success") in logs


def test_run_pipeline_uploads_each_clip_public_when_enabled(tmp_path, monkeypatch):
    monkeypatch.delenv("ASSEMBLY_AI_API_KEY", raising=False)
    downloaded = tmp_path / "source.mp4"
    downloaded.write_bytes(b"not a real video")
    uploads = []
    artifact_updates = []

    def fake_download(url, output_dir=None):
        return downloaded, {
            "uploader": "Creator Name",
            "title": "Source Title",
            "duration": 35,
            "webpage_url": url,
        }

    def fake_cut(
        source_path,
        clip_window,
        output_dir,
        filename,
        use_music,
        subtitles,
        **_kwargs,
    ):
        output_dir.mkdir(parents=True, exist_ok=True)
        clip_path = output_dir / filename
        clip_path.write_bytes(b"clip")
        return clip_path, "face"

    def fake_upload_video(**kwargs):
        uploads.append(kwargs)
        return {"id": f"video_{len(uploads)}"}

    monkeypatch.setattr(youtube_repurpose, "download_youtube_video_with_info", fake_download)
    monkeypatch.setattr(youtube_repurpose, "cut_repurpose_clip", fake_cut)
    monkeypatch.setattr(youtube_repurpose, "upload_video", fake_upload_video)
    monkeypatch.setattr(youtube_repurpose, "TEMP_DIR", tmp_path)
    monkeypatch.setattr(
        youtube_repurpose,
        "CLIENT_SECRETS_FILE",
        str(tmp_path / "client_secret.json"),
    )
    monkeypatch.setattr(
        youtube_repurpose,
        "generate_clip_upload_metadata",
        lambda **kwargs: youtube_repurpose.ClipUploadMetadata(
            title=f"Hook {kwargs['clip_number']}",
            description="Description #Shorts",
            keywords=["shorts", "money"],
        ),
    )
    (tmp_path / "client_secret.json").write_text("{}", encoding="utf-8")

    logs = []
    result = youtube_repurpose.run_youtube_repurpose_pipeline(
        data={
            "youtubeUrl": "https://www.youtube.com/watch?v=abc123",
            "clipCount": 2,
            "clipDuration": 30,
            "automateYoutubeUpload": True,
            "madeForKids": True,
        },
        job_id="upload-job",
        is_cancelled=lambda: False,
        on_log=lambda message, level: logs.append((message, level)),
        on_clip_rendered=lambda _path, _metadata: len(uploads) + 1,
        on_clip_updated=lambda artifact_id, updates: artifact_updates.append(
            (artifact_id, updates)
        ),
    )

    assert result == str(tmp_path / "Creator_Name" / "upload-job")
    assert [upload["privacy_status"] for upload in uploads] == ["public", "public"]
    assert [upload["made_for_kids"] for upload in uploads] == [True, True]
    assert [upload["title"] for upload in uploads] == ["Hook 1", "Hook 2"]
    assert uploads[0]["category"] == "28"
    assert uploads[0]["keywords"] == "shorts,money"
    assert artifact_updates[-1][1]["uploadStatus"] == "uploaded"
    assert artifact_updates[-1][1]["youtubeVideoId"] == "video_2"
    assert artifact_updates[-1][1]["youtubeUrl"] == (
        "https://www.youtube.com/watch?v=video_2"
    )
    assert artifact_updates[-1][1]["uploadedAt"]
    assert ("[+] Uploaded clip_001.mp4 to YouTube: video_1", "success") in logs


def test_run_pipeline_preserves_clip_and_continues_after_upload_failure(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("ASSEMBLY_AI_API_KEY", raising=False)
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source")
    upload_calls = 0
    updates = []

    monkeypatch.setattr(
        youtube_repurpose,
        "download_youtube_video_with_info",
        lambda *_args, **_kwargs: (
            source,
            {"uploader": "Creator", "duration": 45, "id": "source-id"},
        ),
    )

    def fake_cut(
        source_path,
        clip_window,
        output_dir,
        filename,
        use_music,
        subtitles,
        **_kwargs,
    ):
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / filename
        path.write_bytes(b"clip")
        return path, "face"

    def fake_upload(**_kwargs):
        nonlocal upload_calls
        upload_calls += 1
        if upload_calls == 1:
            raise RuntimeError("quota exceeded")
        return {"id": "second-video"}

    monkeypatch.setattr(youtube_repurpose, "cut_repurpose_clip", fake_cut)
    monkeypatch.setattr(youtube_repurpose, "upload_video", fake_upload)
    monkeypatch.setattr(youtube_repurpose, "TEMP_DIR", tmp_path)
    monkeypatch.setattr(
        youtube_repurpose,
        "CLIENT_SECRETS_FILE",
        str(tmp_path / "client_secret.json"),
    )
    (tmp_path / "client_secret.json").write_text("{}", encoding="utf-8")

    youtube_repurpose.run_youtube_repurpose_pipeline(
        data={
            "youtubeUrl": "https://youtu.be/source-id",
            "clipCount": 2,
            "automateYoutubeUpload": True,
        },
        job_id="job",
        is_cancelled=lambda: False,
        on_log=None,
        on_clip_rendered=lambda _path, metadata: metadata["clipNumber"],
        on_clip_updated=lambda artifact_id, changes: updates.append(
            (artifact_id, changes)
        ),
    )

    assert upload_calls == 2
    assert (1, {"uploadStatus": "failed", "uploadError": "quota exceeded"}) in updates
    assert any(
        artifact_id == 2 and changes["uploadStatus"] == "uploaded"
        for artifact_id, changes in updates
    )


def test_run_pipeline_skips_upload_when_client_secret_missing(tmp_path, monkeypatch):
    monkeypatch.delenv("ASSEMBLY_AI_API_KEY", raising=False)
    downloaded = tmp_path / "source.mp4"
    downloaded.write_bytes(b"not a real video")
    uploads = []

    monkeypatch.setattr(
        youtube_repurpose,
        "download_youtube_video_with_info",
        lambda *_args, **_kwargs: (
            downloaded,
            {"uploader": "Creator Name", "duration": 30},
        ),
    )
    monkeypatch.setattr(
        youtube_repurpose,
        "cut_repurpose_clip",
        lambda source_path, clip_window, output_dir, filename, use_music, subtitles, **_kwargs: (
            output_dir / filename,
            "center",
        ),
    )
    monkeypatch.setattr(youtube_repurpose, "upload_video", lambda **kwargs: uploads.append(kwargs))
    monkeypatch.setattr(youtube_repurpose, "TEMP_DIR", tmp_path)
    monkeypatch.setattr(
        youtube_repurpose,
        "CLIENT_SECRETS_FILE",
        str(tmp_path / "missing_client_secret.json"),
    )

    logs = []
    youtube_repurpose.run_youtube_repurpose_pipeline(
        data={
            "youtubeUrl": "https://www.youtube.com/watch?v=abc123",
            "clipCount": 1,
            "automateYoutubeUpload": True,
        },
        is_cancelled=lambda: False,
        on_log=lambda message, level: logs.append((message, level)),
    )

    assert uploads == []
    assert any("Client secrets file missing" in message for message, _level in logs)


def test_run_pipeline_raises_when_cancelled(monkeypatch, tmp_path):
    monkeypatch.setattr(youtube_repurpose, "TEMP_DIR", tmp_path)

    with pytest.raises(youtube_repurpose.PipelineCancelled):
        youtube_repurpose.run_youtube_repurpose_pipeline(
            data={"youtubeUrl": "https://www.youtube.com/watch?v=abc123"},
            is_cancelled=lambda: True,
            on_log=None,
        )


def test_run_pipeline_skips_caption_service_when_captions_are_disabled(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("ASSEMBLY_AI_API_KEY", "configured")
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source")
    cuts = []
    monkeypatch.setattr(
        youtube_repurpose,
        "download_youtube_video_with_info",
        lambda *_args, **_kwargs: (source, {"uploader": "Creator", "duration": 20}),
    )

    def fake_cut(**kwargs):
        cuts.append(kwargs)
        kwargs["output_dir"].mkdir(parents=True, exist_ok=True)
        path = kwargs["output_dir"] / kwargs["filename"]
        path.write_bytes(b"clip")
        return path, "center"

    monkeypatch.setattr(youtube_repurpose, "cut_repurpose_clip", fake_cut)
    monkeypatch.setattr(
        youtube_repurpose,
        "_generate_subtitles_for_clip",
        lambda *_args: (_ for _ in ()).throw(AssertionError("captions should be disabled")),
    )
    monkeypatch.setattr(youtube_repurpose, "TEMP_DIR", tmp_path)

    youtube_repurpose.run_youtube_repurpose_pipeline(
        data={
            "youtubeUrl": "https://youtu.be/source",
            "clipCount": 1,
            "captions": False,
            "faceFraming": False,
            "useOriginalAudio": False,
        },
        job_id="job",
        is_cancelled=lambda: False,
        on_log=None,
    )

    assert len(cuts) == 1
    assert cuts[0]["subtitles"] is None
    assert cuts[0]["face_framing"] is False
    assert cuts[0]["use_original_audio"] is False


def test_kids_pipeline_ranks_eight_renders_four_once_and_waits_for_review(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv("ASSEMBLY_AI_API_KEY", "configured")
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source")
    rendered = []
    persisted = []
    uploads = []
    transcriptions = []

    monkeypatch.setattr(
        youtube_repurpose,
        "download_youtube_video_with_info",
        lambda *_args, **_kwargs: (
            source,
            {
                "uploader": "Kids Creator",
                "title": "Kids Source",
                "duration": 240,
                "id": "kids-source",
                "webpage_url": "https://youtu.be/kids-source",
            },
        ),
    )
    candidates = [
        kids_analysis.KidsCandidate(
            start=index * 30,
            end=(index * 30) + (22 if index == 0 else 30 if index < 7 else 43),
            reason=f"Candidate {index + 1}",
            signals={key: 0.9 - (index * 0.05) for key in kids_analysis.SCORE_KEYS},
            fingerprint=f"{index:016x}",
            crop_center=0.4 + (index * 0.01),
            crop_confidence=0.8,
            quality_score=95 - index,
            score_breakdown={key: 90 - index for key in kids_analysis.SCORE_KEYS},
            selection_method="hybrid",
        )
        for index in range(8)
    ]
    monkeypatch.setattr(
        youtube_repurpose,
        "analyze_kids_candidates",
        lambda *_args, **_kwargs: candidates,
    )
    monkeypatch.setattr(
        kids_captions,
        "transcribe_source_once",
        lambda _path: transcriptions.append(_path)
        or [youtube_repurpose.TranscriptSegment(0, 240, "Sing and learn together")],
    )

    def fake_cut(**kwargs):
        rendered.append(kwargs)
        kwargs["output_dir"].mkdir(parents=True, exist_ok=True)
        path = kwargs["output_dir"] / kwargs["filename"]
        path.write_bytes(b"clip")
        return path, "saliency"

    monkeypatch.setattr(youtube_repurpose, "cut_repurpose_clip", fake_cut)
    monkeypatch.setattr(
        youtube_repurpose,
        "upload_video",
        lambda **kwargs: uploads.append(kwargs),
    )
    monkeypatch.setattr(youtube_repurpose, "TEMP_DIR", tmp_path)
    monkeypatch.setattr(youtube_repurpose, "SUBTITLES_DIR", tmp_path / "subtitles")

    result = youtube_repurpose.run_youtube_repurpose_pipeline(
        data={
            "youtubeUrl": "https://youtu.be/kids-source",
            "contentProfile": "kids",
            "candidatePoolSize": 8,
            "renderCount": 4,
            "durationMin": 20,
            "durationMax": 45,
            "captions": True,
            "automateYoutubeUpload": True,
        },
        job_id="kids-job",
        is_cancelled=lambda: False,
        on_log=None,
        on_clip_rendered=lambda path, metadata: persisted.append((path, metadata)),
    )

    assert result == str(tmp_path / "Kids_Creator" / "kids-job")
    assert len(transcriptions) == 1
    assert len(rendered) == 4
    assert len(persisted) == 4
    assert uploads == []
    assert all(call["subtitles"] for call in rendered)
    assert persisted[0][1]["contentProfile"] == "kids"
    assert persisted[0][1]["reviewStatus"] == "review_pending"
    assert persisted[0][1]["madeForKids"] is True
    assert persisted[0][1]["selectionMethod"] == "hybrid"
    assert persisted[0][1]["qualityScore"] == 95
    assert persisted[0][1]["profileVersion"] == 1
    assert persisted[0][1]["uploadStatus"] == "not_requested"
