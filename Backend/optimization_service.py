from collections import defaultdict
from statistics import median
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from analytics_repository import (
    create_recommendation,
    get_active_profile,
    list_recommendations,
)
from models import (
    Artifact,
    ClipAnalyticsSnapshot,
    OptimizationRecommendation,
)
from youtube_analytics import METRIC_NAMES


KIDS_PROFILE_NAME = "kids"
SCORE_KEYS = (
    "openingClarity",
    "visualEnergy",
    "characterFocus",
    "narrativeCompleteness",
    "loopability",
    "cropSafety",
)
CHARACTER_SCORE_ALIASES = ("characterFocus", "characterActionFocus")


def _duration_band(metadata: dict) -> str:
    explicit = str(metadata.get("durationBand") or "").strip().lower()
    if explicit in {"short", "medium", "long"}:
        return explicit
    duration = float(metadata.get("durationSeconds") or 0)
    if duration <= 25:
        return "short"
    if duration <= 37:
        return "medium"
    return "long"


def _completed_rows(
    session: Session,
    *,
    profile_name: str,
) -> list[tuple[ClipAnalyticsSnapshot, Artifact, dict]]:
    stmt = (
        select(ClipAnalyticsSnapshot, Artifact)
        .join(Artifact, Artifact.id == ClipAnalyticsSnapshot.artifact_id)
        .where(ClipAnalyticsSnapshot.status == "completed")
    )
    rows = []
    for snapshot, artifact in session.execute(stmt).all():
        metadata = dict(artifact.metadata_json or {})
        if metadata.get("contentProfile") != profile_name:
            continue
        rows.append((snapshot, artifact, metadata))
    return rows


def summarize_completed_snapshots(
    session: Session,
    *,
    profile_name: str = KIDS_PROFILE_NAME,
) -> list[dict]:
    grouped: dict[tuple[int, int, str], list[dict]] = defaultdict(list)
    for snapshot, _artifact, metadata in _completed_rows(
        session,
        profile_name=profile_name,
    ):
        try:
            profile_version = int(metadata.get("profileVersion"))
        except (TypeError, ValueError):
            continue
        key = (
            snapshot.checkpoint_hours,
            profile_version,
            _duration_band(metadata),
        )
        grouped[key].append(dict(snapshot.metrics_json or {}))

    summaries = []
    for checkpoint, version, duration_band in sorted(grouped):
        metric_rows = grouped[(checkpoint, version, duration_band)]
        metrics = {
            name: median(
                float(row.get(name) or 0) for row in metric_rows
            )
            for name in METRIC_NAMES
        }
        metrics = {
            name: int(value) if float(value).is_integer() else value
            for name, value in metrics.items()
        }
        summaries.append(
            {
                "profileName": profile_name,
                "profileVersion": version,
                "checkpointHours": checkpoint,
                "durationBand": duration_band,
                "clipCount": len(metric_rows),
                "metrics": metrics,
            }
        )
    return summaries


def summarize_latest_snapshots(
    session: Session,
    *,
    profile_name: str = KIDS_PROFILE_NAME,
) -> dict:
    latest_by_artifact: dict[int, ClipAnalyticsSnapshot] = {}
    for snapshot, artifact, _metadata in _completed_rows(
        session,
        profile_name=profile_name,
    ):
        current = latest_by_artifact.get(artifact.id)
        if current is None or snapshot.checkpoint_hours > current.checkpoint_hours:
            latest_by_artifact[artifact.id] = snapshot

    snapshots = list(latest_by_artifact.values())
    if not snapshots:
        return {
            "measuredClips": 0,
            "views": 0,
            "averageViewPercentage": 0,
            "subscribersGained": 0,
            "subscribersLost": 0,
        }
    metrics = [dict(snapshot.metrics_json or {}) for snapshot in snapshots]
    return {
        "measuredClips": len(snapshots),
        "views": int(sum(float(item.get("views") or 0) for item in metrics)),
        "averageViewPercentage": float(
            median(float(item.get("averageViewPercentage") or 0) for item in metrics)
        ),
        "subscribersGained": int(
            sum(float(item.get("subscribersGained") or 0) for item in metrics)
        ),
        "subscribersLost": int(
            sum(float(item.get("subscribersLost") or 0) for item in metrics)
        ),
    }


def _score_value(breakdown: dict, key: str) -> float:
    if key == "characterFocus":
        for alias in CHARACTER_SCORE_ALIASES:
            if alias in breakdown:
                return float(breakdown[alias])
        return 0.0
    return float(breakdown.get(key) or 0)


def _weight_feature_key(weight_key: str) -> str:
    if weight_key == "characterActionFocus":
        return "characterFocus"
    return weight_key


def create_kids_recommendation(
    session: Session,
) -> Optional[OptimizationRecommendation]:
    active = get_active_profile(session, KIDS_PROFILE_NAME)
    if active is None:
        return None

    pending = [
        item
        for item in list_recommendations(
            session,
            profile_name=KIDS_PROFILE_NAME,
            status="pending",
        )
        if item.based_on_version == active.version
    ]
    if pending:
        return pending[0]

    eligible = []
    seen_artifacts = set()
    for snapshot, artifact, metadata in _completed_rows(
        session,
        profile_name=KIDS_PROFILE_NAME,
    ):
        if snapshot.checkpoint_hours != 72:
            continue
        try:
            version = int(metadata.get("profileVersion"))
        except (TypeError, ValueError):
            continue
        if version != active.version or artifact.id in seen_artifacts:
            continue
        seen_artifacts.add(artifact.id)
        eligible.append((snapshot, artifact, metadata))

    if len(eligible) < 12:
        return None

    performance_values = [
        float((snapshot.metrics_json or {}).get("averageViewPercentage") or 0)
        for snapshot, _artifact, _metadata in eligible
    ]
    performance_median = float(median(performance_values))
    above = [
        row
        for row, performance in zip(eligible, performance_values)
        if performance > performance_median
    ]
    below = [
        row
        for row, performance in zip(eligible, performance_values)
        if performance < performance_median
    ]
    if not above or not below:
        above = [
            row
            for row, performance in zip(eligible, performance_values)
            if performance >= performance_median
        ]
        below = [
            row
            for row, performance in zip(eligible, performance_values)
            if performance <= performance_median
        ]

    config = dict(active.config_json or {})
    current_weights = dict(config.get("scoreWeights") or {})
    recommended_weights = {}
    score_evidence = {}
    for weight_key, current_value in current_weights.items():
        feature_key = _weight_feature_key(weight_key)
        above_score = float(
            median(
                _score_value(dict(row[2].get("scoreBreakdown") or {}), feature_key)
                for row in above
            )
        )
        below_score = float(
            median(
                _score_value(dict(row[2].get("scoreBreakdown") or {}), feature_key)
                for row in below
            )
        )
        direction = 1.1 if above_score > below_score else 0.9 if above_score < below_score else 1.0
        recommended_weights[weight_key] = float(current_value) * direction
        score_evidence[weight_key] = {
            "aboveMedian": above_score,
            "belowMedian": below_score,
        }

    above_duration = float(
        median(float(row[2].get("durationSeconds") or 0) for row in above)
    )
    below_duration = float(
        median(float(row[2].get("durationSeconds") or 0) for row in below)
    )
    duration_direction = (
        5 if above_duration > below_duration else -5 if above_duration < below_duration else 0
    )
    recommendation = {
        "durationMin": int(config.get("durationMin", 20)) + duration_direction,
        "durationMax": int(config.get("durationMax", 45)) + duration_direction,
        "scoreWeights": recommended_weights,
    }
    evidence = {
        "clipCount": len(eligible),
        "checkpointHours": 72,
        "performanceMetric": "averageViewPercentage",
        "performanceMedian": performance_median,
        "aboveMedianClipCount": len(above),
        "belowMedianClipCount": len(below),
        "durationMedian": {
            "aboveMedian": above_duration,
            "belowMedian": below_duration,
        },
        "scoreMedians": score_evidence,
        "summaries": [
            summary
            for summary in summarize_completed_snapshots(session)
            if summary["profileVersion"] == active.version
            and summary["checkpointHours"] == 72
        ],
    }
    return create_recommendation(
        session,
        profile_name=KIDS_PROFILE_NAME,
        based_on_version=active.version,
        recommendation=recommendation,
        evidence=evidence,
    )
