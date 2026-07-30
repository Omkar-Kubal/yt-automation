from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from models import (
    Artifact,
    ClipAnalyticsSnapshot,
    OptimizationProfile,
    OptimizationRecommendation,
)


KIDS_PROFILE_NAME = "kids"
ANALYTICS_CHECKPOINT_HOURS = (24, 72, 168)
DEFAULT_SCORE_WEIGHTS = {
    "openingClarity": 1.0,
    "visualEnergy": 1.0,
    "characterFocus": 1.0,
    "narrativeCompleteness": 1.0,
    "loopability": 1.0,
    "cropSafety": 1.0,
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_weights(weights: dict[str, float]) -> dict[str, float]:
    positive_weights = {
        name: max(0.0, float(value)) for name, value in weights.items()
    }
    total = sum(positive_weights.values())
    if total <= 0:
        count = len(positive_weights)
        if count == 0:
            raise ValueError("At least one score weight is required.")
        return {name: 1.0 / count for name in positive_weights}
    return {name: value / total for name, value in positive_weights.items()}


def default_kids_profile_config() -> dict:
    return {
        "candidatePoolSize": 8,
        "renderCount": 4,
        "durationMin": 20,
        "durationMax": 45,
        "scoreWeights": _normalize_weights(DEFAULT_SCORE_WEIGHTS),
    }


def get_active_profile(
    session: Session,
    profile_name: str = KIDS_PROFILE_NAME,
) -> Optional[OptimizationProfile]:
    stmt = (
        select(OptimizationProfile)
        .where(
            OptimizationProfile.profile_name == profile_name,
            OptimizationProfile.active.is_(True),
        )
        .order_by(OptimizationProfile.version.desc())
        .limit(1)
    )
    return session.scalars(stmt).first()


def ensure_active_profile(
    session: Session,
    profile_name: str = KIDS_PROFILE_NAME,
) -> OptimizationProfile:
    existing = get_active_profile(session, profile_name)
    if existing:
        return existing

    latest_version = session.scalar(
        select(func.max(OptimizationProfile.version)).where(
            OptimizationProfile.profile_name == profile_name
        )
    )
    profile = OptimizationProfile(
        profile_name=profile_name,
        version=int(latest_version or 0) + 1,
        active=True,
        config_json=default_kids_profile_config(),
    )
    session.add(profile)
    session.commit()
    session.refresh(profile)
    return profile


def schedule_analytics_snapshots(
    session: Session,
    artifact_id: int,
    uploaded_at: Optional[datetime] = None,
) -> list[ClipAnalyticsSnapshot]:
    if session.get(Artifact, artifact_id) is None:
        raise ValueError(f"Artifact {artifact_id} does not exist.")

    upload_time = uploaded_at or utcnow()
    existing = {
        snapshot.checkpoint_hours: snapshot
        for snapshot in session.scalars(
            select(ClipAnalyticsSnapshot).where(
                ClipAnalyticsSnapshot.artifact_id == artifact_id
            )
        ).all()
    }
    for checkpoint_hours in ANALYTICS_CHECKPOINT_HOURS:
        if checkpoint_hours not in existing:
            snapshot = ClipAnalyticsSnapshot(
                artifact_id=artifact_id,
                checkpoint_hours=checkpoint_hours,
                status="pending",
                due_at=upload_time + timedelta(hours=checkpoint_hours),
                attempts=0,
            )
            session.add(snapshot)
            existing[checkpoint_hours] = snapshot

    session.commit()
    return [existing[hours] for hours in ANALYTICS_CHECKPOINT_HOURS]


def claim_due_snapshot(
    session: Session,
    now: Optional[datetime] = None,
) -> Optional[ClipAnalyticsSnapshot]:
    claim_time = now or utcnow()
    stmt = (
        select(ClipAnalyticsSnapshot)
        .where(
            ClipAnalyticsSnapshot.status == "pending",
            ClipAnalyticsSnapshot.due_at <= claim_time,
        )
        .order_by(
            ClipAnalyticsSnapshot.due_at.asc(),
            ClipAnalyticsSnapshot.id.asc(),
        )
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    snapshot = session.scalars(stmt).first()
    if snapshot is None:
        return None

    snapshot.status = "running"
    snapshot.attempts += 1
    snapshot.last_error = None
    session.commit()
    return snapshot


def complete_snapshot(
    session: Session,
    snapshot_id: int,
    metrics: dict,
    captured_at: Optional[datetime] = None,
) -> ClipAnalyticsSnapshot:
    snapshot = session.get(ClipAnalyticsSnapshot, snapshot_id)
    if snapshot is None:
        raise ValueError(f"Analytics snapshot {snapshot_id} does not exist.")
    if snapshot.status != "running":
        raise ValueError("Only a running analytics snapshot can be completed.")

    snapshot.status = "completed"
    snapshot.metrics_json = metrics
    snapshot.captured_at = captured_at or utcnow()
    snapshot.last_error = None
    session.commit()
    return snapshot


def fail_snapshot(
    session: Session,
    snapshot_id: int,
    error: str,
    *,
    now: Optional[datetime] = None,
    max_attempts: int = 3,
    base_backoff_seconds: int = 300,
) -> ClipAnalyticsSnapshot:
    snapshot = session.get(ClipAnalyticsSnapshot, snapshot_id)
    if snapshot is None:
        raise ValueError(f"Analytics snapshot {snapshot_id} does not exist.")
    if snapshot.status != "running":
        raise ValueError("Only a running analytics snapshot can be failed.")
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1.")

    failed_at = now or utcnow()
    snapshot.last_error = error
    if snapshot.attempts >= max_attempts:
        snapshot.status = "failed"
    else:
        snapshot.status = "pending"
        delay = base_backoff_seconds * (2 ** max(0, snapshot.attempts - 1))
        snapshot.due_at = failed_at + timedelta(seconds=delay)
    session.commit()
    return snapshot


def list_snapshots_for_clip(
    session: Session,
    artifact_id: int,
) -> list[ClipAnalyticsSnapshot]:
    stmt = (
        select(ClipAnalyticsSnapshot)
        .where(ClipAnalyticsSnapshot.artifact_id == artifact_id)
        .order_by(ClipAnalyticsSnapshot.checkpoint_hours.asc())
    )
    return list(session.scalars(stmt).all())


def backfill_uploaded_clip_snapshots(session: Session) -> int:
    artifacts = list(
        session.scalars(
            select(Artifact).where(Artifact.artifact_type == "youtube_clip")
        ).all()
    )
    backfilled = 0
    for artifact in artifacts:
        metadata = dict(artifact.metadata_json or {})
        if (
            metadata.get("uploadStatus") != "uploaded"
            or not str(metadata.get("youtubeVideoId") or "").strip()
            or not str(metadata.get("uploadedAt") or "").strip()
        ):
            continue
        existing = list_snapshots_for_clip(session, artifact.id)
        if len(existing) == len(ANALYTICS_CHECKPOINT_HOURS):
            continue
        try:
            uploaded_at = datetime.fromisoformat(
                str(metadata["uploadedAt"]).replace("Z", "+00:00")
            )
        except (TypeError, ValueError):
            continue
        schedule_analytics_snapshots(session, artifact.id, uploaded_at)
        backfilled += 1
    return backfilled


def queue_manual_analytics_sync(
    session: Session,
    *,
    now: Optional[datetime] = None,
) -> int:
    sync_time = now or utcnow()
    snapshots = list(
        session.scalars(
            select(ClipAnalyticsSnapshot).where(
                or_(
                    (
                        (ClipAnalyticsSnapshot.status == "pending")
                        & (ClipAnalyticsSnapshot.due_at <= sync_time)
                    ),
                    ClipAnalyticsSnapshot.status == "failed",
                )
            )
        ).all()
    )
    for snapshot in snapshots:
        snapshot.status = "pending"
        snapshot.due_at = sync_time
        snapshot.last_error = None
    session.commit()
    return len(snapshots)


def create_recommendation(
    session: Session,
    *,
    profile_name: str,
    based_on_version: int,
    recommendation: dict,
    evidence: dict,
) -> OptimizationRecommendation:
    item = OptimizationRecommendation(
        profile_name=profile_name,
        based_on_version=based_on_version,
        status="pending",
        recommendation_json=recommendation,
        evidence_json=evidence,
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def list_recommendations(
    session: Session,
    *,
    profile_name: Optional[str] = None,
    status: Optional[str] = None,
) -> list[OptimizationRecommendation]:
    stmt = select(OptimizationRecommendation)
    if profile_name:
        stmt = stmt.where(
            OptimizationRecommendation.profile_name == profile_name
        )
    if status:
        stmt = stmt.where(OptimizationRecommendation.status == status)
    stmt = stmt.order_by(
        OptimizationRecommendation.created_at.desc(),
        OptimizationRecommendation.id.desc(),
    )
    return list(session.scalars(stmt).all())


def _bounded_profile_config(
    current_config: dict,
    recommendation: dict,
) -> dict:
    config = deepcopy(current_config)
    current_weights = {
        name: float(value)
        for name, value in config.get("scoreWeights", {}).items()
    }
    requested_weights = recommendation.get("scoreWeights", {})
    bounded_weights = {}
    for name, current_value in current_weights.items():
        requested_value = float(requested_weights.get(name, current_value))
        bounded_weights[name] = min(
            max(requested_value, current_value * 0.9),
            current_value * 1.1,
        )
    config["scoreWeights"] = _normalize_weights(bounded_weights)

    for key in ("durationMin", "durationMax"):
        current_value = int(config[key])
        requested_value = int(recommendation.get(key, current_value))
        config[key] = min(max(requested_value, current_value - 5), current_value + 5)
    return config


def apply_recommendation(
    session: Session,
    recommendation_id: int,
) -> OptimizationRecommendation:
    recommendation = session.get(
        OptimizationRecommendation,
        recommendation_id,
    )
    if recommendation is None:
        raise ValueError(
            f"Optimization recommendation {recommendation_id} does not exist."
        )
    if recommendation.status != "pending":
        raise ValueError("Only a pending recommendation can be applied.")

    current = get_active_profile(session, recommendation.profile_name)
    if current is None or current.version != recommendation.based_on_version:
        raise ValueError(
            "Recommendation does not match the active profile version."
        )

    next_config = _bounded_profile_config(
        current.config_json,
        recommendation.recommendation_json,
    )
    current.active = False
    next_profile = OptimizationProfile(
        profile_name=current.profile_name,
        version=current.version + 1,
        active=True,
        config_json=next_config,
    )
    session.add(next_profile)
    session.flush()

    recommendation.status = "applied"
    recommendation.resulting_version = next_profile.version
    session.commit()
    return recommendation
