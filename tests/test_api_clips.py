import os
from pathlib import Path

import pytest


os.environ.setdefault("PEXELS_API_KEY", "test-key")
os.environ.setdefault("TIKTOK_SESSION_ID", "test-session")
os.environ.setdefault("IMAGEMAGICK_BINARY", "/bin/echo")
os.environ.setdefault("FFMPEG_BINARY", "/bin/echo")
os.environ.setdefault("DATABASE_URL", "sqlite:///moneyprinter_api_clips_bootstrap.db")

import clip_library
import main
from repository import (
    create_clip_artifact,
    create_job,
    get_clip_artifact,
    get_job,
    mark_completed,
)


@pytest.fixture
def clip_client(monkeypatch, session_factory, tmp_path):
    monkeypatch.setattr(main, "SessionLocal", session_factory)
    monkeypatch.setattr(clip_library, "TEMP_DIR", tmp_path)
    return main.app.test_client(), tmp_path


def _create_clip(session_factory, root: Path, **metadata):
    with session_factory() as session:
        job = create_job(session, payload={"youtubeUrl": "https://youtu.be/source"})
        clip_path = root / "Creator" / job.id / "clip_001.mp4"
        clip_path.parent.mkdir(parents=True)
        clip_path.write_bytes(b"0123456789")
        artifact = create_clip_artifact(
            session,
            job_id=job.id,
            path=str(clip_path),
            metadata={
                "title": "Counting with colors",
                "description": "Description",
                "tags": ["kids", "shorts"],
                "sourceCreator": "Creator",
                "sourceUrl": "https://youtu.be/source",
                "durationSeconds": 30,
                "madeForKids": True,
                "uploadStatus": "not_requested",
                **metadata,
            },
        )
        mark_completed(session, job.id, str(clip_path.parent))
        return artifact.id


def test_list_clips_returns_filtered_library_and_summary(
    clip_client, session_factory
):
    client, root = clip_client
    _create_clip(session_factory, root)
    _create_clip(
        session_factory,
        root,
        title="Uploaded lesson",
        uploadStatus="uploaded",
        sourceCreator="Other Creator",
    )

    response = client.get("/api/clips?search=counting&status=not_requested")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["status"] == "success"
    assert payload["total"] == 1
    assert payload["clips"][0]["title"] == "Counting with colors"
    assert payload["summary"]["total"] == 2
    assert payload["summary"]["ready"] == 1
    assert payload["summary"]["uploaded"] == 1


def test_clip_detail_patch_and_range_media(clip_client, session_factory):
    client, root = clip_client
    artifact_id = _create_clip(session_factory, root)

    patch_response = client.patch(
        f"/api/clips/{artifact_id}",
        json={
            "title": "New title",
            "description": "New description",
            "tags": ["learning", "shorts"],
            "madeForKids": False,
            "path": "C:/Windows/system.ini",
        },
    )
    media_response = client.get(
        f"/api/clips/{artifact_id}/media",
        headers={"Range": "bytes=2-5"},
    )

    assert patch_response.status_code == 200
    assert patch_response.get_json()["clip"]["title"] == "New title"
    assert "path" not in patch_response.get_json()["clip"]
    assert media_response.status_code == 206
    assert media_response.data == b"2345"

    with session_factory() as session:
        stored = get_clip_artifact(session, artifact_id)
        assert stored is not None
        assert stored.path.startswith(str(root))


def test_manual_upload_queues_upload_job_once(clip_client, session_factory):
    client, root = clip_client
    artifact_id = _create_clip(session_factory, root)

    response = client.post(f"/api/clips/{artifact_id}/upload")
    second_response = client.post(f"/api/clips/{artifact_id}/upload")

    assert response.status_code == 202
    payload = response.get_json()
    assert payload["status"] == "success"
    assert payload["jobId"]
    assert payload["clip"]["uploadStatus"] == "queued"
    assert "queued -> uploading -> uploaded" in payload["message"]
    assert second_response.status_code == 409

    with session_factory() as session:
        upload_job = get_job(session, payload["jobId"])
        stored = get_clip_artifact(session, artifact_id)
        assert upload_job is not None
        assert upload_job.payload == {
            "mode": "youtube_upload",
            "artifactId": artifact_id,
        }
        assert stored.metadata_json["uploadStatus"] == "queued"


def test_delete_clip_removes_only_media_inside_temp(
    clip_client, session_factory, tmp_path
):
    client, root = clip_client
    artifact_id = _create_clip(session_factory, root)
    outside = tmp_path.parent / "outside-clip.mp4"
    outside.write_bytes(b"keep")

    with session_factory() as session:
        job = create_job(session, payload={"youtubeUrl": "https://youtu.be/outside"})
        outside_artifact = create_clip_artifact(
            session,
            job_id=job.id,
            path=str(outside),
            metadata={"title": "Outside", "uploadStatus": "not_requested"},
        )
        mark_completed(session, job.id, str(outside.parent))
        outside_id = outside_artifact.id

    delete_response = client.delete(f"/api/clips/{artifact_id}")
    outside_response = client.delete(f"/api/clips/{outside_id}")

    assert delete_response.status_code == 200
    assert not (root / "Creator").joinpath(
        next((root / "Creator").iterdir()).name,
        "clip_001.mp4",
    ).exists()
    assert outside_response.status_code == 400
    assert outside.exists()


def test_uploaded_clip_cannot_be_queued_again(clip_client, session_factory):
    client, root = clip_client
    artifact_id = _create_clip(
        session_factory,
        root,
        uploadStatus="uploaded",
        youtubeVideoId="already-uploaded",
    )

    response = client.post(f"/api/clips/{artifact_id}/upload")

    assert response.status_code == 409
    assert "already uploaded" in response.get_json()["message"].lower()


def test_clip_from_active_job_cannot_be_deleted(clip_client, session_factory):
    client, root = clip_client
    clip_path = root / "Creator" / "active" / "clip.mp4"
    clip_path.parent.mkdir(parents=True)
    clip_path.write_bytes(b"clip")
    with session_factory() as session:
        job = create_job(session, payload={"youtubeUrl": "https://youtu.be/active"})
        artifact = create_clip_artifact(
            session,
            job_id=job.id,
            path=str(clip_path),
            metadata={"title": "Active", "uploadStatus": "not_requested"},
        )
        artifact_id = artifact.id

    response = client.delete(f"/api/clips/{artifact_id}")

    assert response.status_code == 409
    assert clip_path.exists()
