import os
import time
from datetime import datetime

from dotenv import load_dotenv

from analytics_repository import (
    backfill_uploaded_clip_snapshots,
    claim_due_snapshot,
    complete_snapshot,
    ensure_active_profile,
    fail_snapshot,
)
from clip_upload import run_clip_upload_job
from db import SessionLocal, init_db
from omniroute_watchdog import ensure_omniroute_available
from optimization_service import create_kids_recommendation
from pipeline import PipelineCancelled, run_generation_pipeline
from progress import infer_stage_payload, stage_payload
from repository import (
    append_event,
    claim_next_queued_job,
    create_clip_artifact,
    get_job,
    mark_cancelled,
    mark_completed,
    mark_failed,
    update_clip_artifact_metadata,
    reconcile_stale_running_jobs,
)
from runtime_health import write_worker_heartbeat
from utils import ENV_FILE, SUBTITLES_DIR, TEMP_DIR, check_env_vars, clean_dir
from youtube_repurpose import run_youtube_repurpose_pipeline
from youtube_analytics import fetch_video_metrics


POLL_SECONDS = 1.0


def _job_cancelled(job_id: str) -> bool:
    with SessionLocal() as session:
        job = get_job(session, job_id)
        if not job:
            return True
        return bool(job.cancel_requested or job.status == "cancelled")


def _log_event(job_id: str, message: str, level: str) -> None:
    payload = infer_stage_payload(str(message))
    with SessionLocal() as session:
        append_event(session, job_id, "log", level, str(message), payload=payload)
        session.commit()


def _persist_clip(job_id: str, path: str, metadata: dict) -> int:
    with SessionLocal() as session:
        artifact = create_clip_artifact(
            session,
            job_id=job_id,
            path=str(path),
            metadata=metadata,
        )
        return artifact.id


def _update_clip(artifact_id: int, updates: dict) -> None:
    with SessionLocal() as session:
        update_clip_artifact_metadata(session, artifact_id, updates)


def process_next_job() -> bool:
    with SessionLocal() as session:
        job = claim_next_queued_job(session)

    if not job:
        return False

    job_id = job.id

    clean_dir(str(SUBTITLES_DIR))
    if job.payload.get("mode") not in {"youtube_repurpose", "youtube_upload"}:
        clean_dir(str(TEMP_DIR))

    try:
        pipeline_runner = run_generation_pipeline
        if job.payload.get("mode") == "youtube_upload":
            with SessionLocal() as session:
                append_event(
                    session,
                    job_id,
                    "stage",
                    "info",
                    "Upload started.",
                    payload=stage_payload("upload"),
                )
                session.commit()
            result_path = run_clip_upload_job(
                job.payload,
                session_factory=SessionLocal,
                on_log=lambda message, level: _log_event(job_id, message, level),
            )
            with SessionLocal() as session:
                mark_completed(session, job_id, result_path)
            return True
        if job.payload.get("mode") == "youtube_repurpose" or job.payload.get("youtubeUrl"):
            pipeline_runner = run_youtube_repurpose_pipeline

        if (
            pipeline_runner is run_youtube_repurpose_pipeline
            and job.payload.get("contentProfile") == "kids"
        ):
            with SessionLocal() as session:
                profile = ensure_active_profile(session)
                profile_config = dict(profile.config_json or {})
            job.payload = {
                **job.payload,
                "profileVersion": profile.version,
                "scoreWeights": dict(profile_config.get("scoreWeights") or {}),
            }

        if pipeline_runner is run_youtube_repurpose_pipeline:
            try:
                with SessionLocal() as session:
                    append_event(
                        session,
                        job_id,
                        "stage",
                        "info",
                        "Fetch started.",
                        payload=stage_payload("fetch"),
                    )
                    session.commit()
                omniroute_status = ensure_omniroute_available()
                event_level = (
                    "info"
                    if omniroute_status.ready
                    or omniroute_status.state == "not_configured"
                    else "warning"
                )
                _log_event(job_id, omniroute_status.message, event_level)
            except Exception as err:
                _log_event(
                    job_id,
                    (
                        f"OmniRoute preflight failed: {err} "
                        "Continuing with fallback clipping."
                    ),
                    "warning",
                )

        pipeline_kwargs = {
            "data": job.payload,
            "is_cancelled": lambda: _job_cancelled(job_id),
            "on_log": lambda message, level: _log_event(job_id, message, level),
        }
        if pipeline_runner is run_youtube_repurpose_pipeline:
            pipeline_kwargs.update(
                {
                    "job_id": job_id,
                    "on_clip_rendered": lambda path, metadata: _persist_clip(
                        job_id, str(path), metadata
                    ),
                    "on_clip_updated": _update_clip,
                }
            )
        result_path = pipeline_runner(**pipeline_kwargs)
        with SessionLocal() as session:
            mark_completed(session, job_id, result_path)
    except PipelineCancelled as err:
        with SessionLocal() as session:
            mark_cancelled(session, job_id, str(err))
    except Exception as err:
        with SessionLocal() as session:
            mark_failed(session, job_id, str(err))

    return True


def process_due_analytics_snapshot() -> bool:
    with SessionLocal() as session:
        snapshot = claim_due_snapshot(session)
        if snapshot is None:
            return False
        snapshot_id = snapshot.id
        checkpoint_hours = snapshot.checkpoint_hours
        artifact = snapshot.artifact
        metadata = dict(artifact.metadata_json or {})

    try:
        video_id = str(metadata.get("youtubeVideoId") or "").strip()
        uploaded_at_raw = str(metadata.get("uploadedAt") or "").strip()
        if not video_id or not uploaded_at_raw:
            raise ValueError("Uploaded clip is missing YouTube analytics metadata.")
        uploaded_at = datetime.fromisoformat(uploaded_at_raw.replace("Z", "+00:00"))
        metrics = fetch_video_metrics(video_id, uploaded_at, checkpoint_hours)
        with SessionLocal() as session:
            complete_snapshot(session, snapshot_id, metrics)
            create_kids_recommendation(session)
    except Exception as err:
        with SessionLocal() as session:
            fail_snapshot(session, snapshot_id, str(err))
    return True


def initialize_worker_runtime() -> dict:
    omniroute_status = ensure_omniroute_available()
    stale_after_seconds = int(
        os.getenv("JOB_STALE_AFTER_SECONDS", "21600")
    )
    with SessionLocal() as session:
        reconciled_jobs = reconcile_stale_running_jobs(
            session,
            stale_after_seconds=stale_after_seconds,
        )
        backfilled_clips = backfill_uploaded_clip_snapshots(session)
    return {
        "omnirouteReady": bool(omniroute_status.ready),
        "reconciledJobs": reconciled_jobs,
        "backfilledClips": backfilled_clips,
    }


def main() -> None:
    load_dotenv(ENV_FILE)
    check_env_vars()
    init_db()
    initialize_worker_runtime()

    while True:
        write_worker_heartbeat()
        processed = process_next_job()
        if not processed:
            processed = process_due_analytics_snapshot()
        if not processed:
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
