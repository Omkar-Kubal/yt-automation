from datetime import datetime, timedelta, timezone

from repository import (
    claim_next_queued_job,
    create_clip_artifact,
    create_job,
    get_clip_artifact,
    list_clip_artifacts,
    summarize_clip_artifacts,
    list_job_events,
    mark_failed,
    mark_completed,
    mark_cancelled,
    request_cancel,
    reconcile_stale_running_jobs,
)


def test_create_job_persists_payload_and_queued_event(session):
    payload = {"videoSubject": "money basics", "paragraphNumber": 1}

    job = create_job(session, payload=payload)

    assert job.id
    assert job.status == "queued"
    assert job.payload == payload

    events = list_job_events(session, job.id)
    assert len(events) == 1
    assert events[0].event_type == "queued"
    assert events[0].message == "Job queued."


def test_request_cancel_cancels_queued_job_and_tracks_events(session):
    job = create_job(session, payload={"videoSubject": "cancel me"})

    cancelled = request_cancel(session, job.id)

    assert cancelled is True

    events = list_job_events(session, job.id)
    event_types = [event.event_type for event in events]
    assert "cancel_requested" in event_types
    assert "cancelled" in event_types


def test_claim_next_queued_job_marks_running_and_skips_cancelled(session):
    first_job = create_job(session, payload={"videoSubject": "first"})
    second_job = create_job(session, payload={"videoSubject": "second"})
    request_cancel(session, first_job.id)

    claimed_job = claim_next_queued_job(session)

    assert claimed_job is not None
    assert claimed_job.id == second_job.id
    assert claimed_job.status == "running"
    assert claimed_job.attempt_count == 1


def test_reconcile_stale_running_jobs_marks_only_interrupted_jobs_failed(session):
    stale = create_job(session, payload={"videoSubject": "stale"})
    recent = create_job(session, payload={"videoSubject": "recent"})
    now = datetime(2026, 7, 27, 10, 0, tzinfo=timezone.utc)
    for job, started_at in (
        (stale, now - timedelta(hours=8)),
        (recent, now - timedelta(minutes=10)),
    ):
        job.status = "running"
        job.started_at = started_at
        job.updated_at = started_at
    session.commit()

    recovered = reconcile_stale_running_jobs(
        session,
        now=now,
        stale_after_seconds=3600,
    )

    assert recovered == 1
    assert stale.status == "failed"
    assert "interrupted" in stale.error_message.lower()
    assert recent.status == "running"
    assert list_job_events(session, stale.id)[-1].event_type == "error"


def test_mark_completed_updates_status_and_emits_complete_event(session):
    job = create_job(session, payload={"videoSubject": "done"})
    running_job = claim_next_queued_job(session)
    assert running_job is not None

    mark_completed(session, job.id, result_path="/tmp/output.mp4")

    events = list_job_events(session, job.id)
    complete_events = [event for event in events if event.event_type == "complete"]
    assert len(complete_events) == 1
    assert complete_events[0].payload == {"path": "/tmp/output.mp4"}


def test_mark_failed_updates_error_message_and_event(session):
    job = create_job(session, payload={"videoSubject": "bad run"})

    mark_failed(session, job.id, error_message="render crash")

    events = list_job_events(session, job.id)
    assert events[-1].event_type == "error"
    assert events[-1].message == "render crash"


def test_mark_cancelled_sets_status_and_writes_cancelled_event(session):
    job = create_job(session, payload={"videoSubject": "stop"})

    mark_cancelled(session, job.id, reason="cancelled in worker")

    events = list_job_events(session, job.id)
    assert events[-1].event_type == "cancelled"
    assert events[-1].message == "cancelled in worker"


def test_create_clip_artifact_persists_clip_metadata(session):
    job = create_job(session, payload={"youtubeUrl": "https://youtu.be/source"})

    artifact = create_clip_artifact(
        session,
        job_id=job.id,
        path="/tmp/creator/job/clip_001.mp4",
        metadata={
            "title": "A useful moment",
            "sourceCreator": "Creator",
            "uploadStatus": "not_requested",
        },
    )

    stored = get_clip_artifact(session, artifact.id)

    assert stored is not None
    assert stored.artifact_type == "youtube_clip"
    assert stored.path == "/tmp/creator/job/clip_001.mp4"
    assert stored.metadata_json["title"] == "A useful moment"


def test_list_clip_artifacts_filters_by_creator_status_and_search(session):
    first_job = create_job(session, payload={"youtubeUrl": "https://youtu.be/one"})
    second_job = create_job(session, payload={"youtubeUrl": "https://youtu.be/two"})
    create_clip_artifact(
        session,
        job_id=first_job.id,
        path="/tmp/creator-a/clip.mp4",
        metadata={
            "title": "Bedtime counting",
            "sourceCreator": "Moon Kids",
            "uploadStatus": "uploaded",
        },
    )
    create_clip_artifact(
        session,
        job_id=second_job.id,
        path="/tmp/creator-b/clip.mp4",
        metadata={
            "title": "Space facts",
            "sourceCreator": "Science Studio",
            "uploadStatus": "not_requested",
        },
    )

    clips, total = list_clip_artifacts(
        session,
        search="counting",
        status="uploaded",
        creator="Moon Kids",
        limit=50,
        offset=0,
    )

    assert total == 1
    assert [clip.metadata_json["title"] for clip in clips] == ["Bedtime counting"]


def test_summarize_clip_artifacts_counts_every_upload_state(session):
    job = create_job(session, payload={"youtubeUrl": "https://youtu.be/source"})
    for index, status in enumerate(
        ["not_requested", "queued", "uploading", "uploaded", "failed"],
        start=1,
    ):
        create_clip_artifact(
            session,
            job_id=job.id,
            path=f"/tmp/clip-{index}.mp4",
            metadata={"title": f"Clip {index}", "uploadStatus": status},
        )

    assert summarize_clip_artifacts(session) == {
        "total": 5,
        "ready": 1,
        "uploaded": 1,
        "active": 2,
        "failed": 1,
    }
