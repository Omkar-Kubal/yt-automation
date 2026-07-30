from datetime import datetime, timedelta, timezone

import pytest

from models import (
    Artifact,
    ClipAnalyticsSnapshot,
    GenerationJob,
    OptimizationProfile,
)
from optimization_service import (
    create_kids_recommendation,
    summarize_completed_snapshots,
    summarize_latest_snapshots,
)


SCORE_KEYS = (
    "openingClarity",
    "visualEnergy",
    "characterFocus",
    "narrativeCompleteness",
    "loopability",
    "cropSafety",
)


def _add_clip(
    session,
    *,
    index,
    profile_version=1,
    checkpoint_hours=72,
    duration=30,
    retention=70.0,
    score=50.0,
    status="completed",
):
    job = GenerationJob(
        id=f"optimization-job-{profile_version}-{index}-{checkpoint_hours}",
        status="completed",
        payload={"mode": "youtube_repurpose"},
    )
    session.add(job)
    session.flush()
    duration_band = "short" if duration <= 25 else "medium" if duration <= 37 else "long"
    artifact = Artifact(
        job_id=job.id,
        artifact_type="youtube_clip",
        path=f"/tmp/clip-{index}.mp4",
        metadata_json={
            "contentProfile": "kids",
            "profileVersion": profile_version,
            "durationSeconds": duration,
            "durationBand": duration_band,
            "scoreBreakdown": {key: score for key in SCORE_KEYS},
        },
    )
    session.add(artifact)
    session.flush()
    snapshot = ClipAnalyticsSnapshot(
        artifact_id=artifact.id,
        checkpoint_hours=checkpoint_hours,
        status=status,
        due_at=datetime(2026, 7, 1, tzinfo=timezone.utc)
        + timedelta(hours=checkpoint_hours),
        captured_at=datetime(2026, 7, 1, tzinfo=timezone.utc)
        + timedelta(hours=checkpoint_hours, minutes=2),
        metrics_json={
            "views": index * 100,
            "engagedViews": index * 80,
            "estimatedMinutesWatched": index * 20.0,
            "averageViewDuration": duration * retention / 100,
            "averageViewPercentage": retention,
            "likes": index * 3,
            "shares": index,
            "subscribersGained": index,
            "subscribersLost": 0,
        },
    )
    session.add(snapshot)
    session.commit()
    return artifact


def _add_active_profile(session, version=1):
    profile = OptimizationProfile(
        profile_name="kids",
        version=version,
        active=True,
        config_json={
            "durationMin": 20,
            "durationMax": 45,
            "scoreWeights": {key: 1 / 6 for key in SCORE_KEYS},
        },
    )
    session.add(profile)
    session.commit()
    return profile


def test_summarize_completed_snapshots_groups_equal_age_profile_and_duration_band(
    session,
):
    _add_clip(session, index=1, checkpoint_hours=72, duration=22, retention=60)
    _add_clip(session, index=2, checkpoint_hours=72, duration=24, retention=80)
    _add_clip(session, index=3, checkpoint_hours=24, duration=24, retention=95)
    _add_clip(
        session,
        index=4,
        checkpoint_hours=72,
        duration=24,
        retention=99,
        status="failed",
    )
    _add_clip(
        session,
        index=5,
        profile_version=2,
        checkpoint_hours=72,
        duration=24,
        retention=90,
    )

    summaries = summarize_completed_snapshots(session)

    assert summaries == [
        {
            "profileName": "kids",
            "profileVersion": 1,
            "checkpointHours": 24,
            "durationBand": "short",
            "clipCount": 1,
            "metrics": {
                "views": 300,
                "engagedViews": 240,
                "estimatedMinutesWatched": 60.0,
                "averageViewDuration": 22.8,
                "averageViewPercentage": 95.0,
                "likes": 9,
                "shares": 3,
                "subscribersGained": 3,
                "subscribersLost": 0,
            },
        },
        {
            "profileName": "kids",
            "profileVersion": 1,
            "checkpointHours": 72,
            "durationBand": "short",
            "clipCount": 2,
            "metrics": {
                "views": 150.0,
                "engagedViews": 120.0,
                "estimatedMinutesWatched": 30.0,
                "averageViewDuration": 16.2,
                "averageViewPercentage": 70.0,
                "likes": 4.5,
                "shares": 1.5,
                "subscribersGained": 1.5,
                "subscribersLost": 0.0,
            },
        },
        {
            "profileName": "kids",
            "profileVersion": 2,
            "checkpointHours": 72,
            "durationBand": "short",
            "clipCount": 1,
            "metrics": {
                "views": 500,
                "engagedViews": 400,
                "estimatedMinutesWatched": 100.0,
                "averageViewDuration": 21.6,
                "averageViewPercentage": 90.0,
                "likes": 15,
                "shares": 5,
                "subscribersGained": 5,
                "subscribersLost": 0,
            },
        },
    ]


def test_summarize_latest_snapshots_returns_dashboard_totals(session):
    _add_clip(session, index=1, checkpoint_hours=24, retention=60)
    _add_clip(session, index=2, checkpoint_hours=72, retention=80)

    totals = summarize_latest_snapshots(session)

    assert totals == {
        "measuredClips": 2,
        "views": 300,
        "averageViewPercentage": 70.0,
        "subscribersGained": 3,
        "subscribersLost": 0,
    }


def test_recommendation_requires_twelve_distinct_completed_72_hour_kids_clips(
    session,
):
    _add_active_profile(session)
    for index in range(1, 12):
        _add_clip(session, index=index, retention=50 + index)
    _add_clip(session, index=99, checkpoint_hours=24, retention=99)

    assert create_kids_recommendation(session) is None


def test_recommendation_uses_performance_direction_and_stays_pending(session):
    profile = _add_active_profile(session)
    for index in range(1, 7):
        _add_clip(
            session,
            index=index,
            duration=22,
            retention=40 + index,
            score=30,
        )
    for index in range(7, 13):
        _add_clip(
            session,
            index=index,
            duration=42,
            retention=80 + index,
            score=90,
        )

    recommendation = create_kids_recommendation(session)

    assert recommendation is not None
    assert recommendation.status == "pending"
    assert recommendation.profile_name == "kids"
    assert recommendation.based_on_version == profile.version
    assert recommendation.recommendation_json["durationMin"] == 25
    assert recommendation.recommendation_json["durationMax"] == 50
    assert set(recommendation.recommendation_json["scoreWeights"]) == set(SCORE_KEYS)
    assert all(
        weight == pytest.approx((1 / 6) * 1.1)
        for weight in recommendation.recommendation_json["scoreWeights"].values()
    )
    assert recommendation.evidence_json["clipCount"] == 12
    assert recommendation.evidence_json["checkpointHours"] == 72
    assert recommendation.evidence_json["performanceMetric"] == (
        "averageViewPercentage"
    )


def test_recommendation_does_not_duplicate_pending_active_profile_version(session):
    _add_active_profile(session)
    for index in range(1, 13):
        _add_clip(session, index=index, retention=50 + index, score=40 + index)

    first = create_kids_recommendation(session)
    second = create_kids_recommendation(session)

    assert first is not None
    assert second.id == first.id


def test_recommendation_ignores_legacy_and_other_profile_versions(session):
    _add_active_profile(session, version=2)
    for index in range(1, 13):
        _add_clip(session, index=index, profile_version=1, retention=80)

    assert create_kids_recommendation(session) is None
