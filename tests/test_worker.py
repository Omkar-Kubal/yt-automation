from datetime import datetime, timedelta, timezone

from analytics_repository import (
    list_snapshots_for_clip,
    schedule_analytics_snapshots,
)
from repository import (
    create_clip_artifact,
    create_job,
    get_job,
    list_job_events,
)
from types import SimpleNamespace

import worker


def _disable_cleanup(monkeypatch):
    monkeypatch.setattr(worker, "clean_dir", lambda _: None)


def test_process_next_job_returns_false_when_queue_is_empty(
    monkeypatch, session_factory
):
    monkeypatch.setattr(worker, "SessionLocal", session_factory)
    _disable_cleanup(monkeypatch)

    assert worker.process_next_job() is False


def test_process_next_job_marks_completed_on_pipeline_success(
    monkeypatch, session_factory
):
    with session_factory() as session:
        job = create_job(session, payload={"videoSubject": "worker success"})

    monkeypatch.setattr(worker, "SessionLocal", session_factory)
    _disable_cleanup(monkeypatch)

    def fake_pipeline(data, is_cancelled, on_log):
        assert data["videoSubject"] == "worker success"
        assert is_cancelled() is False
        on_log("pipeline started", "info")
        return "rendered.mp4"

    monkeypatch.setattr(worker, "run_generation_pipeline", fake_pipeline)

    assert worker.process_next_job() is True

    with session_factory() as session:
        updated_job = get_job(session, job.id)
        assert updated_job is not None
        assert updated_job.status == "completed"
        assert updated_job.result_path == "rendered.mp4"

        event_types = [event.event_type for event in list_job_events(session, job.id)]
        assert "running" in event_types
        assert "log" in event_types
        assert "complete" in event_types


def test_log_event_attaches_structured_stage_payload(monkeypatch, session_factory):
    with session_factory() as session:
        job = create_job(session, payload={"videoSubject": "stage payload"})

    monkeypatch.setattr(worker, "SessionLocal", session_factory)

    worker._log_event(job.id, "[+] Clipping clip_001.mp4: 0s to 30s.", "info")

    with session_factory() as session:
        events = list_job_events(session, job.id)
        assert events[-1].payload["stage"] == "render"
        assert events[-1].payload["stageIndex"] == 4
        assert events[-1].payload["progressPercent"] > 0


def test_worker_loop_updates_heartbeat_when_idle(monkeypatch):
    calls = []
    monkeypatch.setattr(worker, "write_worker_heartbeat", lambda: calls.append("beat"))
    monkeypatch.setattr(worker, "load_dotenv", lambda _env_file: None)
    monkeypatch.setattr(worker, "check_env_vars", lambda: None)
    monkeypatch.setattr(worker, "init_db", lambda: None)
    monkeypatch.setattr(worker, "initialize_worker_runtime", lambda: {})
    monkeypatch.setattr(worker, "process_next_job", lambda: False)
    monkeypatch.setattr(worker, "process_due_analytics_snapshot", lambda: False)
    monkeypatch.setattr(worker.time, "sleep", lambda _seconds: (_ for _ in ()).throw(KeyboardInterrupt))

    try:
        worker.main()
    except KeyboardInterrupt:
        pass

    assert calls


def test_process_next_job_routes_youtube_repurpose_jobs(monkeypatch, session_factory):
    with session_factory() as session:
        job = create_job(
            session,
            payload={
                "mode": "youtube_repurpose",
                "youtubeUrl": "https://www.youtube.com/watch?v=abc123",
            },
        )

    monkeypatch.setattr(worker, "SessionLocal", session_factory)
    _disable_cleanup(monkeypatch)

    def fake_topic_pipeline(*_args, **_kwargs):
        raise AssertionError("topic pipeline should not run")

    def fake_repurpose_pipeline(
        data,
        job_id,
        is_cancelled,
        on_log,
        on_clip_rendered,
        on_clip_updated,
    ):
        assert data["youtubeUrl"] == "https://www.youtube.com/watch?v=abc123"
        assert job_id == job.id
        assert is_cancelled() is False
        on_log("repurpose started", "info")
        artifact_id = on_clip_rendered(
            "temp/Creator/job/clip_001.mp4",
            {"title": "Clip", "uploadStatus": "not_requested"},
        )
        on_clip_updated(artifact_id, {"title": "Updated clip"})
        return "temp/Creator/clip_001.mp4"

    monkeypatch.setattr(worker, "run_generation_pipeline", fake_topic_pipeline)
    monkeypatch.setattr(worker, "run_youtube_repurpose_pipeline", fake_repurpose_pipeline)

    assert worker.process_next_job() is True

    with session_factory() as session:
        updated_job = get_job(session, job.id)
        assert updated_job is not None
        assert updated_job.status == "completed"
        assert updated_job.result_path == "temp/Creator/clip_001.mp4"
        from repository import list_clip_artifacts

        clips, total = list_clip_artifacts(session)
        assert total == 1
        assert clips[0].metadata_json["title"] == "Updated clip"


def test_repurpose_job_continues_when_omniroute_recovery_fails(
    monkeypatch,
    session_factory,
):
    with session_factory() as session:
        job = create_job(
            session,
            payload={
                "mode": "youtube_repurpose",
                "youtubeUrl": "https://www.youtube.com/watch?v=abc123",
            },
        )

    monkeypatch.setattr(worker, "SessionLocal", session_factory)
    _disable_cleanup(monkeypatch)
    monkeypatch.setattr(
        worker,
        "ensure_omniroute_available",
        lambda: SimpleNamespace(
            ready=False,
            state="unavailable",
            message="OmniRoute unavailable. Continuing with fallback clipping.",
        ),
    )
    pipeline_calls = []
    monkeypatch.setattr(
        worker,
        "run_youtube_repurpose_pipeline",
        lambda **kwargs: pipeline_calls.append(kwargs) or "temp/fallback-clip.mp4",
    )

    assert worker.process_next_job() is True
    assert len(pipeline_calls) == 1

    with session_factory() as session:
        updated = get_job(session, job.id)
        assert updated.status == "completed"
        events = list_job_events(session, job.id)
        warnings = [event.message for event in events if event.level == "warning"]
        assert "OmniRoute unavailable. Continuing with fallback clipping." in warnings


def test_topic_job_does_not_check_omniroute(monkeypatch, session_factory):
    with session_factory() as session:
        create_job(session, payload={"videoSubject": "topic job"})

    monkeypatch.setattr(worker, "SessionLocal", session_factory)
    _disable_cleanup(monkeypatch)
    monkeypatch.setattr(
        worker,
        "ensure_omniroute_available",
        lambda: (_ for _ in ()).throw(
            AssertionError("topic jobs must not check OmniRoute")
        ),
    )
    monkeypatch.setattr(
        worker,
        "run_generation_pipeline",
        lambda **kwargs: "temp/topic.mp4",
    )

    assert worker.process_next_job() is True


def test_process_next_job_routes_manual_clip_upload(monkeypatch, session_factory):
    with session_factory() as session:
        job = create_job(
            session,
            payload={"mode": "youtube_upload", "artifactId": 42},
        )

    monkeypatch.setattr(worker, "SessionLocal", session_factory)
    _disable_cleanup(monkeypatch)
    calls = []

    monkeypatch.setattr(
        worker,
        "run_clip_upload_job",
        lambda data, session_factory, on_log: calls.append(
            (data, session_factory, on_log)
        )
        or "temp/clip.mp4",
    )

    assert worker.process_next_job() is True
    assert calls[0][0] == {"mode": "youtube_upload", "artifactId": 42}
    assert calls[0][1] is session_factory

    with session_factory() as session:
        updated = get_job(session, job.id)
        assert updated.status == "completed"
        assert updated.result_path == "temp/clip.mp4"


def test_process_next_job_marks_cancelled_on_pipeline_cancelled(
    monkeypatch, session_factory
):
    with session_factory() as session:
        job = create_job(session, payload={"videoSubject": "worker cancelled"})

    monkeypatch.setattr(worker, "SessionLocal", session_factory)
    _disable_cleanup(monkeypatch)

    def fake_pipeline(*_args, **_kwargs):
        raise worker.PipelineCancelled("cancelled by user")

    monkeypatch.setattr(worker, "run_generation_pipeline", fake_pipeline)

    assert worker.process_next_job() is True

    with session_factory() as session:
        updated_job = get_job(session, job.id)
        assert updated_job is not None
        assert updated_job.status == "cancelled"

        events = list_job_events(session, job.id)
        assert events[-1].event_type == "cancelled"
        assert events[-1].message == "cancelled by user"


def test_process_next_job_marks_failed_on_pipeline_error(monkeypatch, session_factory):
    with session_factory() as session:
        job = create_job(session, payload={"videoSubject": "worker failure"})

    monkeypatch.setattr(worker, "SessionLocal", session_factory)
    _disable_cleanup(monkeypatch)

    def fake_pipeline(*_args, **_kwargs):
        raise RuntimeError("pipeline exploded")

    monkeypatch.setattr(worker, "run_generation_pipeline", fake_pipeline)

    assert worker.process_next_job() is True

    with session_factory() as session:
        updated_job = get_job(session, job.id)
        assert updated_job is not None
        assert updated_job.status == "failed"
        assert updated_job.error_message == "pipeline exploded"

        events = list_job_events(session, job.id)
        assert events[-1].event_type == "error"
        assert events[-1].message == "pipeline exploded"


def test_job_cancelled_helper_returns_true_for_missing_job(
    monkeypatch, session_factory
):
    monkeypatch.setattr(worker, "SessionLocal", session_factory)

    assert worker._job_cancelled("missing-job-id") is True


def test_job_cancelled_helper_reflects_cancel_flag(monkeypatch, session_factory):
    with session_factory() as session:
        job = create_job(session, payload={"videoSubject": "cancel-check"})

    monkeypatch.setattr(worker, "SessionLocal", session_factory)

    assert worker._job_cancelled(job.id) is False

    with session_factory() as session:
        job_to_update = get_job(session, job.id)
        assert job_to_update is not None
        job_to_update.cancel_requested = True
        session.commit()

    assert worker._job_cancelled(job.id) is True


def test_log_event_helper_persists_log_event(monkeypatch, session_factory):
    with session_factory() as session:
        job = create_job(session, payload={"videoSubject": "log-check"})

    monkeypatch.setattr(worker, "SessionLocal", session_factory)

    worker._log_event(job.id, "hello event", "warning")

    with session_factory() as session:
        events = list_job_events(session, job.id)
        assert events[-1].event_type == "log"
        assert events[-1].level == "warning"
        assert events[-1].message == "hello event"


def test_process_due_analytics_snapshot_fetches_and_completes(
    monkeypatch,
    session_factory,
):
    uploaded_at = datetime.now(timezone.utc) - timedelta(hours=25)
    with session_factory() as session:
        job = create_job(session, payload={"mode": "youtube_repurpose"})
        artifact = create_clip_artifact(
            session,
            job_id=job.id,
            path="/tmp/kids.mp4",
            metadata={
                "contentProfile": "kids",
                "youtubeVideoId": "video-123",
                "uploadedAt": uploaded_at.isoformat(),
            },
        )
        schedule_analytics_snapshots(session, artifact.id, uploaded_at)
        artifact_id = artifact.id

    monkeypatch.setattr(worker, "SessionLocal", session_factory)
    calls = []
    monkeypatch.setattr(
        worker,
        "fetch_video_metrics",
        lambda video_id, start, checkpoint: calls.append(
            (video_id, start, checkpoint)
        )
        or {"views": 123, "averageViewPercentage": 78.0},
    )
    monkeypatch.setattr(worker, "create_kids_recommendation", lambda session: None)

    assert worker.process_due_analytics_snapshot() is True
    assert calls[0][0] == "video-123"
    assert calls[0][2] == 24
    with session_factory() as session:
        snapshots = list_snapshots_for_clip(session, artifact_id)
        assert snapshots[0].status == "completed"
        assert snapshots[0].metrics_json["views"] == 123


def test_analytics_failure_retries_without_failing_generation_queue(
    monkeypatch,
    session_factory,
):
    uploaded_at = datetime.now(timezone.utc) - timedelta(hours=25)
    with session_factory() as session:
        job = create_job(session, payload={"mode": "youtube_repurpose"})
        artifact = create_clip_artifact(
            session,
            job_id=job.id,
            path="/tmp/kids.mp4",
            metadata={
                "contentProfile": "kids",
                "youtubeVideoId": "video-123",
                "uploadedAt": uploaded_at.isoformat(),
            },
        )
        schedule_analytics_snapshots(session, artifact.id, uploaded_at)
        artifact_id = artifact.id

    monkeypatch.setattr(worker, "SessionLocal", session_factory)
    monkeypatch.setattr(
        worker,
        "fetch_video_metrics",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("analytics unavailable")),
    )

    assert worker.process_due_analytics_snapshot() is True
    with session_factory() as session:
        snapshot = list_snapshots_for_clip(session, artifact_id)[0]
        assert snapshot.status == "pending"
        assert snapshot.attempts == 1
        assert snapshot.last_error == "analytics unavailable"


def test_initialize_worker_runtime_recovers_dependencies_and_persisted_state(
    monkeypatch,
    session_factory,
):
    monkeypatch.setattr(worker, "SessionLocal", session_factory)
    monkeypatch.setenv("JOB_STALE_AFTER_SECONDS", "3600")
    calls = []
    monkeypatch.setattr(
        worker,
        "ensure_omniroute_available",
        lambda: calls.append("omniroute")
        or SimpleNamespace(ready=True, state="ready", message="ready"),
    )
    monkeypatch.setattr(
        worker,
        "reconcile_stale_running_jobs",
        lambda _session, stale_after_seconds: calls.append(
            ("reconcile", stale_after_seconds)
        )
        or 3,
    )
    monkeypatch.setattr(
        worker,
        "backfill_uploaded_clip_snapshots",
        lambda _session: calls.append("backfill") or 2,
    )

    result = worker.initialize_worker_runtime()

    assert result == {
        "omnirouteReady": True,
        "reconciledJobs": 3,
        "backfilledClips": 2,
    }
    assert calls == ["omniroute", ("reconcile", 3600), "backfill"]
