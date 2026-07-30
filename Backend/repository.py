from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import uuid4

from sqlalchemy import String, and_, cast, func, or_, select, text
from sqlalchemy.orm import Session

from models import Artifact, GenerationEvent, GenerationJob


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def create_job(session: Session, payload: dict, max_attempts: int = 1) -> GenerationJob:
    job = GenerationJob(
        id=str(uuid4()),
        status="queued",
        payload=payload,
        max_attempts=max_attempts,
        cancel_requested=False,
    )
    session.add(job)
    session.flush()
    append_event(session, job.id, "queued", "info", "Job queued.")
    session.commit()
    session.refresh(job)
    return job


def create_clip_artifact(
    session: Session,
    job_id: str,
    path: str,
    metadata: dict,
) -> Artifact:
    artifact = Artifact(
        job_id=job_id,
        artifact_type="youtube_clip",
        path=path,
        metadata_json=metadata,
    )
    session.add(artifact)
    session.commit()
    session.refresh(artifact)
    return artifact


def get_clip_artifact(session: Session, artifact_id: int) -> Optional[Artifact]:
    stmt = select(Artifact).where(
        and_(
            Artifact.id == artifact_id,
            Artifact.artifact_type == "youtube_clip",
        )
    )
    return session.scalars(stmt).first()


def update_clip_artifact_metadata(
    session: Session,
    artifact_id: int,
    updates: dict,
) -> Optional[Artifact]:
    artifact = get_clip_artifact(session, artifact_id)
    if not artifact:
        return None
    artifact.metadata_json = {**(artifact.metadata_json or {}), **updates}
    session.commit()
    session.refresh(artifact)
    return artifact


def delete_clip_artifact(session: Session, artifact_id: int) -> bool:
    artifact = get_clip_artifact(session, artifact_id)
    if not artifact:
        return False
    session.delete(artifact)
    session.commit()
    return True


def list_clip_artifacts(
    session: Session,
    *,
    search: str = "",
    status: str = "",
    creator: str = "",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Artifact], int]:
    filters = [Artifact.artifact_type == "youtube_clip"]
    metadata = Artifact.metadata_json

    if status:
        filters.append(metadata["uploadStatus"].as_string() == status)
    if creator:
        filters.append(
            func.lower(metadata["sourceCreator"].as_string()) == creator.lower()
        )
    if search:
        search_pattern = f"%{search.lower()}%"
        filters.append(
            or_(
                func.lower(metadata["title"].as_string()).like(search_pattern),
                func.lower(metadata["sourceTitle"].as_string()).like(search_pattern),
                func.lower(metadata["sourceCreator"].as_string()).like(search_pattern),
                func.lower(cast(Artifact.path, String)).like(search_pattern),
            )
        )

    count_stmt = select(func.count(Artifact.id)).where(and_(*filters))
    total = int(session.scalar(count_stmt) or 0)
    stmt = (
        select(Artifact)
        .where(and_(*filters))
        .order_by(Artifact.created_at.desc(), Artifact.id.desc())
        .offset(max(0, offset))
        .limit(max(1, min(limit, 100)))
    )
    return list(session.scalars(stmt).all()), total


def list_clip_artifacts_for_job(
    session: Session,
    job_id: str,
) -> list[Artifact]:
    stmt = (
        select(Artifact)
        .where(
            and_(
                Artifact.artifact_type == "youtube_clip",
                Artifact.job_id == job_id,
            )
        )
        .order_by(Artifact.created_at.asc(), Artifact.id.asc())
    )
    return list(session.scalars(stmt).all())


def summarize_clip_artifacts(session: Session) -> dict:
    stmt = select(Artifact.metadata_json).where(
        Artifact.artifact_type == "youtube_clip"
    )
    statuses = [
        (metadata or {}).get("uploadStatus", "not_requested")
        for metadata in session.scalars(stmt).all()
    ]
    return {
        "total": len(statuses),
        "ready": statuses.count("not_requested"),
        "uploaded": statuses.count("uploaded"),
        "active": statuses.count("queued") + statuses.count("uploading"),
        "failed": statuses.count("failed"),
    }


def append_event(
    session: Session,
    job_id: str,
    event_type: str,
    level: str,
    message: str,
    payload: Optional[dict] = None,
) -> GenerationEvent:
    event = GenerationEvent(
        job_id=job_id,
        event_type=event_type,
        level=level,
        message=message,
        payload=payload,
    )
    session.add(event)
    session.flush()
    return event


def get_job(session: Session, job_id: str) -> Optional[GenerationJob]:
    return session.get(GenerationJob, job_id)


def list_job_events(
    session: Session, job_id: str, after_id: int = 0, limit: int = 200
) -> list[GenerationEvent]:
    stmt = (
        select(GenerationEvent)
        .where(
            and_(
                GenerationEvent.job_id == job_id,
                GenerationEvent.id > after_id,
            )
        )
        .order_by(GenerationEvent.id.asc())
        .limit(limit)
    )
    return list(session.scalars(stmt).all())


def request_cancel(session: Session, job_id: str) -> bool:
    job = get_job(session, job_id)
    if not job:
        return False

    if job.status in ("completed", "failed", "cancelled"):
        return True

    job.cancel_requested = True
    job.updated_at = utcnow()
    append_event(
        session, job.id, "cancel_requested", "warning", "Cancellation requested."
    )

    if job.status == "queued":
        job.status = "cancelled"
        job.completed_at = utcnow()
        append_event(
            session, job.id, "cancelled", "warning", "Job cancelled before execution."
        )

    session.commit()
    return True


def claim_next_queued_job(session: Session) -> Optional[GenerationJob]:
    dialect = session.bind.dialect.name if session.bind else ""

    if dialect == "postgresql":
        row = session.execute(
            text(
                """
                SELECT id
                FROM generation_jobs
                WHERE status = 'queued' AND cancel_requested = false
                ORDER BY created_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
                """
            )
        ).first()
        if not row:
            return None
        job = get_job(session, row[0])
    else:
        stmt = (
            select(GenerationJob)
            .where(
                and_(
                    GenerationJob.status == "queued",
                    GenerationJob.cancel_requested.is_(False),
                )
            )
            .order_by(GenerationJob.created_at.asc())
            .limit(1)
        )
        job = session.scalars(stmt).first()

    if not job:
        return None

    job.status = "running"
    job.attempt_count = (job.attempt_count or 0) + 1
    job.started_at = utcnow()
    job.updated_at = utcnow()
    append_event(session, job.id, "running", "info", "Job started.")
    session.commit()
    session.refresh(job)
    return job


def reconcile_stale_running_jobs(
    session: Session,
    *,
    stale_after_seconds: int = 21600,
    now: Optional[datetime] = None,
) -> int:
    recovery_time = now or utcnow()
    cutoff = recovery_time - timedelta(
        seconds=max(60, int(stale_after_seconds))
    )
    jobs = list(
        session.scalars(
            select(GenerationJob).where(
                GenerationJob.status == "running",
                GenerationJob.started_at.is_not(None),
                GenerationJob.started_at <= cutoff,
            )
        ).all()
    )
    for job in jobs:
        message = (
            "Job was interrupted by a worker shutdown and exceeded the "
            "startup recovery window."
        )
        job.status = "failed"
        job.error_message = message
        job.completed_at = recovery_time
        job.updated_at = recovery_time
        append_event(session, job.id, "error", "error", message)
    session.commit()
    return len(jobs)


def mark_completed(session: Session, job_id: str, result_path: str) -> None:
    job = get_job(session, job_id)
    if not job:
        return
    job.status = "completed"
    job.result_path = result_path
    job.error_message = None
    job.completed_at = utcnow()
    job.updated_at = utcnow()
    append_event(
        session,
        job.id,
        "complete",
        "success",
        "Video generated successfully.",
        {"path": result_path},
    )
    session.commit()


def mark_cancelled(
    session: Session, job_id: str, reason: str = "Job cancelled."
) -> None:
    job = get_job(session, job_id)
    if not job:
        return
    job.status = "cancelled"
    job.completed_at = utcnow()
    job.updated_at = utcnow()
    append_event(session, job.id, "cancelled", "warning", reason)
    session.commit()


def mark_failed(session: Session, job_id: str, error_message: str) -> None:
    job = get_job(session, job_id)
    if not job:
        return
    job.status = "failed"
    job.error_message = error_message
    job.completed_at = utcnow()
    job.updated_at = utcnow()
    append_event(session, job.id, "error", "error", error_message)
    session.commit()
