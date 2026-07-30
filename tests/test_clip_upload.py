from pathlib import Path

import pytest

import clip_upload
from analytics_repository import list_snapshots_for_clip
from repository import create_clip_artifact, create_job, get_clip_artifact


def _artifact(session_factory, tmp_path: Path) -> int:
    clip_path = tmp_path / "Creator" / "job" / "clip.mp4"
    clip_path.parent.mkdir(parents=True)
    clip_path.write_bytes(b"clip")
    with session_factory() as session:
        job = create_job(session, payload={"youtubeUrl": "https://youtu.be/source"})
        artifact = create_clip_artifact(
            session,
            job_id=job.id,
            path=str(clip_path),
            metadata={
                "title": "Clip title",
                "description": "Description",
                "tags": ["kids", "shorts"],
                "madeForKids": True,
                "uploadStatus": "queued",
            },
        )
        return artifact.id


def test_run_clip_upload_job_updates_uploaded_metadata(
    monkeypatch, session_factory, tmp_path
):
    artifact_id = _artifact(session_factory, tmp_path)
    log_events = []
    monkeypatch.setattr(clip_upload, "TEMP_DIR", tmp_path)
    monkeypatch.setattr(
        clip_upload,
        "upload_video",
        lambda **kwargs: {"id": "youtube-123"},
    )

    result = clip_upload.run_clip_upload_job(
        {"artifactId": artifact_id},
        session_factory=session_factory,
        on_log=lambda message, level: log_events.append((message, level)),
    )

    assert result.endswith("clip.mp4")
    assert ("[+] YouTube URL: https://www.youtube.com/watch?v=youtube-123", "success") in log_events
    assert (
        "[+] Analytics snapshots scheduled at 24h, 72h, and 168h.",
        "success",
    ) in log_events
    with session_factory() as session:
        artifact = get_clip_artifact(session, artifact_id)
        assert artifact.metadata_json["uploadStatus"] == "uploaded"
        assert artifact.metadata_json["youtubeVideoId"] == "youtube-123"
        assert artifact.metadata_json["youtubeUrl"] == (
            "https://www.youtube.com/watch?v=youtube-123"
        )
        assert artifact.metadata_json["analyticsScheduleCreated"] is True
        assert artifact.metadata_json["madeForKids"] is True
        assert [
            snapshot.checkpoint_hours
            for snapshot in list_snapshots_for_clip(session, artifact_id)
        ] == [24, 72, 168]


def test_run_clip_upload_job_records_failure(
    monkeypatch, session_factory, tmp_path
):
    artifact_id = _artifact(session_factory, tmp_path)
    monkeypatch.setattr(clip_upload, "TEMP_DIR", tmp_path)
    monkeypatch.setattr(
        clip_upload,
        "upload_video",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("quota exceeded")),
    )

    with pytest.raises(RuntimeError, match="quota exceeded"):
        clip_upload.run_clip_upload_job(
            {"artifactId": artifact_id},
            session_factory=session_factory,
            on_log=None,
        )

    with session_factory() as session:
        artifact = get_clip_artifact(session, artifact_id)
        assert artifact.metadata_json["uploadStatus"] == "failed"
        assert artifact.metadata_json["uploadError"] == "quota exceeded"
