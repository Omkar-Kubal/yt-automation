import os
from pathlib import Path

import pytest


os.environ.setdefault("PEXELS_API_KEY", "test-key")
os.environ.setdefault("IMAGEMAGICK_BINARY", "/bin/echo")
os.environ.setdefault("FFMPEG_BINARY", "/bin/echo")
os.environ.setdefault("DATABASE_URL", "sqlite:///moneyprinter_api_kids_bootstrap.db")

import clip_library
import main
from repository import create_clip_artifact, create_job, get_clip_artifact, get_job


@pytest.fixture
def kids_client(monkeypatch, session_factory, tmp_path):
    monkeypatch.setattr(main, "SessionLocal", session_factory)
    monkeypatch.setattr(clip_library, "TEMP_DIR", tmp_path)
    return main.app.test_client(), tmp_path


def _kids_clip(session_factory, root: Path) -> int:
    clip_path = root / "KidsCreator" / "job" / "clip_001.mp4"
    clip_path.parent.mkdir(parents=True)
    clip_path.write_bytes(b"clip")
    with session_factory() as session:
        job = create_job(
            session,
            payload={
                "mode": "youtube_repurpose",
                "contentProfile": "kids",
                "youtubeUrl": "https://youtu.be/kids",
            },
        )
        artifact = create_clip_artifact(
            session,
            job_id=job.id,
            path=str(clip_path),
            metadata={
                "title": "Kids candidate",
                "description": "Description",
                "tags": ["kids", "shorts"],
                "contentProfile": "kids",
                "profileVersion": 1,
                "reviewStatus": "review_pending",
                "madeForKids": True,
                "uploadStatus": "not_requested",
            },
        )
        return artifact.id


def test_kids_generate_applies_server_defaults(kids_client, session_factory):
    client, _root = kids_client

    response = client.post(
        "/api/generate",
        json={
            "mode": "youtube_repurpose",
            "youtubeUrl": "https://youtu.be/kids",
            "contentProfile": "kids",
        },
    )

    assert response.status_code == 200
    with session_factory() as session:
        job = get_job(session, response.get_json()["jobId"])
        assert job.payload["candidatePoolSize"] == 8
        assert job.payload["renderCount"] == 4
        assert job.payload["durationMin"] == 20
        assert job.payload["durationMax"] == 45
        assert job.payload["madeForKids"] is True
        assert job.payload["automateYoutubeUpload"] is False


def test_kids_generate_rejects_automatic_public_upload(kids_client):
    client, _root = kids_client

    response = client.post(
        "/api/generate",
        json={
            "youtubeUrl": "https://youtu.be/kids",
            "contentProfile": "kids",
            "automateYoutubeUpload": True,
        },
    )

    assert response.status_code == 400
    assert "review" in response.get_json()["message"].lower()


def test_kids_generate_validates_candidate_and_duration_ranges(kids_client):
    client, _root = kids_client

    response = client.post(
        "/api/generate",
        json={
            "youtubeUrl": "https://youtu.be/kids",
            "contentProfile": "kids",
            "candidatePoolSize": 3,
            "renderCount": 4,
            "durationMin": 50,
            "durationMax": 20,
        },
    )

    assert response.status_code == 400
    assert response.get_json()["status"] == "error"


def test_review_status_can_be_rejected_and_restored(kids_client, session_factory):
    client, root = kids_client
    artifact_id = _kids_clip(session_factory, root)

    rejected = client.patch(
        f"/api/clips/{artifact_id}",
        json={"reviewStatus": "rejected"},
    )
    restored = client.patch(
        f"/api/clips/{artifact_id}",
        json={"reviewStatus": "review_pending"},
    )
    invalid = client.patch(
        f"/api/clips/{artifact_id}",
        json={"reviewStatus": "approved"},
    )

    assert rejected.status_code == 200
    assert rejected.get_json()["clip"]["reviewStatus"] == "rejected"
    assert restored.status_code == 200
    assert restored.get_json()["clip"]["reviewStatus"] == "review_pending"
    assert invalid.status_code == 400


def test_upload_atomically_approves_kids_candidate(kids_client, session_factory):
    client, root = kids_client
    artifact_id = _kids_clip(session_factory, root)

    response = client.post(f"/api/clips/{artifact_id}/upload")

    assert response.status_code == 202
    with session_factory() as session:
        artifact = get_clip_artifact(session, artifact_id)
        assert artifact.metadata_json["reviewStatus"] == "approved"
        assert artifact.metadata_json["madeForKids"] is True
        assert artifact.metadata_json["uploadStatus"] == "queued"
