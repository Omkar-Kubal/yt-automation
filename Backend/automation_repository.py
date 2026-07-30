from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import AutomationRun, AutomationSource


SOURCE_STATUSES = {"ready", "running", "completed", "failed", "disabled"}
RUN_STATUSES = {"queued", "running", "completed", "failed"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def create_automation_source(
    session: Session,
    *,
    source_url: str,
    label: Optional[str] = None,
    enabled: bool = True,
) -> AutomationSource:
    source = AutomationSource(
        source_url=str(source_url).strip(),
        label=str(label).strip() if label else None,
        enabled=bool(enabled),
        status="ready" if enabled else "disabled",
        last_error=None,
    )
    session.add(source)
    session.commit()
    session.refresh(source)
    return source


def get_automation_source(
    session: Session,
    source_id: int,
) -> Optional[AutomationSource]:
    return session.get(AutomationSource, source_id)


def list_automation_sources(session: Session) -> list[AutomationSource]:
    stmt = select(AutomationSource).order_by(
        AutomationSource.created_at.asc(),
        AutomationSource.id.asc(),
    )
    return list(session.scalars(stmt).all())


def get_next_enabled_source(session: Session) -> Optional[AutomationSource]:
    stmt = (
        select(AutomationSource)
        .where(
            AutomationSource.enabled.is_(True),
            AutomationSource.status != "running",
        )
        .order_by(AutomationSource.updated_at.asc(), AutomationSource.id.asc())
        .limit(1)
    )
    return session.scalars(stmt).first()


def delete_automation_source(session: Session, source_id: int) -> bool:
    source = get_automation_source(session, source_id)
    if not source:
        return False
    source.enabled = False
    source.status = "disabled"
    source.updated_at = utcnow()
    session.commit()
    session.refresh(source)
    return True


def mark_source_running(session: Session, source_id: int) -> Optional[AutomationSource]:
    source = get_automation_source(session, source_id)
    if not source:
        return None
    source.status = "running"
    source.last_error = None
    source.updated_at = utcnow()
    session.commit()
    session.refresh(source)
    return source


def mark_source_completed(
    session: Session,
    source_id: int,
    *,
    source_video_id: str,
    youtube_url: Optional[str] = None,
) -> Optional[AutomationSource]:
    source = get_automation_source(session, source_id)
    if not source:
        return None
    source.status = "completed"
    source.last_source_video_id = source_video_id
    source.last_youtube_url = youtube_url
    source.last_error = None
    source.updated_at = utcnow()
    session.commit()
    session.refresh(source)
    return source


def mark_source_failed(
    session: Session,
    source_id: int,
    *,
    error: str,
) -> Optional[AutomationSource]:
    source = get_automation_source(session, source_id)
    if not source:
        return None
    source.status = "failed"
    source.last_error = error
    source.updated_at = utcnow()
    session.commit()
    session.refresh(source)
    return source


def create_automation_run(
    session: Session,
    *,
    preset: str,
    source: AutomationSource,
) -> AutomationRun:
    run = AutomationRun(
        source_id=source.id,
        preset=preset,
        source_url=source.source_url,
        status="queued",
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def get_automation_run(session: Session, run_id: int) -> Optional[AutomationRun]:
    return session.get(AutomationRun, run_id)


def list_automation_runs(
    session: Session,
    *,
    limit: int = 50,
) -> list[AutomationRun]:
    stmt = (
        select(AutomationRun)
        .order_by(AutomationRun.created_at.desc(), AutomationRun.id.desc())
        .limit(max(1, min(int(limit), 100)))
    )
    return list(session.scalars(stmt).all())


def update_automation_run(
    session: Session,
    run_id: int,
    *,
    status: Optional[str] = None,
    source_video_id: Optional[str] = None,
    generation_job_id: Optional[str] = None,
    selected_clip_id: Optional[int] = None,
    upload_job_id: Optional[str] = None,
    youtube_url: Optional[str] = None,
    error: Optional[str] = None,
    result: Optional[dict] = None,
) -> Optional[AutomationRun]:
    run = get_automation_run(session, run_id)
    if not run:
        return None

    now = utcnow()
    if status is not None:
        if status not in RUN_STATUSES:
            raise ValueError("status must be queued, running, completed, or failed.")
        run.status = status
        if status == "running" and run.started_at is None:
            run.started_at = now
        if status in {"completed", "failed"}:
            run.completed_at = now
    if source_video_id is not None:
        run.source_video_id = source_video_id
    if generation_job_id is not None:
        run.generation_job_id = generation_job_id
    if selected_clip_id is not None:
        run.selected_clip_id = int(selected_clip_id)
    if upload_job_id is not None:
        run.upload_job_id = upload_job_id
    if youtube_url is not None:
        run.youtube_url = youtube_url
    if error is not None:
        run.error = error
    if result is not None:
        run.result_json = result
    run.updated_at = now
    session.commit()
    session.refresh(run)
    return run
