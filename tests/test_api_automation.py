import os
from pathlib import Path

import pytest


os.environ.setdefault("PEXELS_API_KEY", "test-key")
os.environ.setdefault("TIKTOK_SESSION_ID", "test-session")
os.environ.setdefault("IMAGEMAGICK_BINARY", "/bin/echo")
os.environ.setdefault("FFMPEG_BINARY", "/bin/echo")
os.environ.setdefault("DATABASE_URL", "sqlite:///moneyprinter_api_automation_bootstrap.db")

import main
from automation_repository import create_automation_source
from repository import create_clip_artifact, create_job, mark_completed


@pytest.fixture
def automation_client(monkeypatch, session_factory):
    monkeypatch.setattr(main, "SessionLocal", session_factory)
    return main.app.test_client()


def test_automation_source_crud_endpoints(automation_client):
    created = automation_client.post(
        "/api/automation/sources",
        json={
            "sourceUrl": "https://www.youtube.com/watch?v=source-1",
            "label": "Kids source",
        },
    )
    listed = automation_client.get("/api/automation/sources")
    deleted = automation_client.delete(
        f"/api/automation/sources/{created.get_json()['source']['id']}"
    )

    assert created.status_code == 201
    assert created.get_json()["source"]["status"] == "ready"
    assert listed.get_json()["sources"][0]["label"] == "Kids source"
    assert deleted.status_code == 200
    assert deleted.get_json()["source"]["enabled"] is False
    assert deleted.get_json()["source"]["status"] == "disabled"


def test_automation_runs_can_be_created_patched_and_listed(
    automation_client,
    session_factory,
):
    with session_factory() as session:
        source = create_automation_source(
            session,
            source_url="https://www.youtube.com/watch?v=source-1",
        )
        source_id = source.id

    created = automation_client.post(
        "/api/automation/runs",
        json={"preset": "kids-auto", "sourceId": source_id},
    )
    run_id = created.get_json()["run"]["id"]
    patched = automation_client.patch(
        f"/api/automation/runs/{run_id}",
        json={
            "status": "completed",
            "generationJobId": "generation-job",
            "selectedClipId": 7,
            "uploadJobId": "upload-job",
            "youtubeUrl": "https://www.youtube.com/watch?v=uploaded",
            "result": {"status": "success"},
        },
    )
    listed = automation_client.get("/api/automation/runs")

    assert created.status_code == 201
    assert created.get_json()["run"]["preset"] == "kids-auto"
    assert patched.get_json()["run"]["status"] == "completed"
    assert listed.get_json()["runs"][0]["youtubeUrl"] == (
        "https://www.youtube.com/watch?v=uploaded"
    )


def test_job_clips_endpoint_returns_clips_for_one_generation_job(
    automation_client,
    session_factory,
    tmp_path,
):
    clip_path = tmp_path / "clip.mp4"
    clip_path.write_bytes(b"clip")
    with session_factory() as session:
        job = create_job(session, payload={"mode": "youtube_repurpose"})
        other_job = create_job(session, payload={"mode": "youtube_repurpose"})
        create_clip_artifact(
            session,
            job_id=job.id,
            path=str(clip_path),
            metadata={"title": "Selected", "uploadStatus": "not_requested"},
        )
        create_clip_artifact(
            session,
            job_id=other_job.id,
            path=str(clip_path),
            metadata={"title": "Other", "uploadStatus": "not_requested"},
        )
        mark_completed(session, job.id, str(tmp_path))
        job_id = job.id

    response = automation_client.get(f"/api/jobs/{job_id}/clips")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["status"] == "success"
    assert payload["jobId"] == job_id
    assert [clip["title"] for clip in payload["clips"]] == ["Selected"]
