from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from analytics_repository import (
    apply_recommendation,
    backfill_uploaded_clip_snapshots,
    claim_due_snapshot,
    complete_snapshot,
    create_recommendation,
    ensure_active_profile,
    fail_snapshot,
    get_active_profile,
    list_recommendations,
    list_snapshots_for_clip,
    queue_manual_analytics_sync,
    schedule_analytics_snapshots,
)
from models import Artifact, GenerationJob, OptimizationProfile


def _create_artifact(session) -> Artifact:
    job = GenerationJob(
        id="analytics-job",
        status="completed",
        payload={"mode": "youtube_repurpose"},
    )
    session.add(job)
    session.flush()
    artifact = Artifact(
        job_id=job.id,
        artifact_type="youtube_clip",
        path="/tmp/clip.mp4",
        metadata_json={"youtubeVideoId": "video-id", "uploadStatus": "uploaded"},
    )
    session.add(artifact)
    session.commit()
    session.refresh(artifact)
    return artifact


def test_ensure_active_kids_profile_creates_normalized_defaults(session):
    profile = ensure_active_profile(session)

    assert profile.profile_name == "kids"
    assert profile.version == 1
    assert profile.active is True
    assert profile.config_json["candidatePoolSize"] == 8
    assert profile.config_json["renderCount"] == 4
    assert profile.config_json["durationMin"] == 20
    assert profile.config_json["durationMax"] == 45
    assert set(profile.config_json["scoreWeights"]) == {
        "openingClarity",
        "visualEnergy",
        "characterFocus",
        "narrativeCompleteness",
        "loopability",
        "cropSafety",
    }
    assert sum(profile.config_json["scoreWeights"].values()) == pytest.approx(1.0)
    assert ensure_active_profile(session).id == profile.id
    assert get_active_profile(session).id == profile.id


def test_schedule_snapshots_is_idempotent_and_uses_three_checkpoints(session):
    artifact = _create_artifact(session)
    uploaded_at = datetime(2026, 7, 26, 8, 0, tzinfo=timezone.utc)

    first = schedule_analytics_snapshots(session, artifact.id, uploaded_at)
    second = schedule_analytics_snapshots(session, artifact.id, uploaded_at)

    assert [snapshot.checkpoint_hours for snapshot in first] == [24, 72, 168]
    assert [snapshot.due_at for snapshot in first] == [
        uploaded_at + timedelta(hours=24),
        uploaded_at + timedelta(hours=72),
        uploaded_at + timedelta(hours=168),
    ]
    assert [snapshot.id for snapshot in second] == [snapshot.id for snapshot in first]
    assert all(snapshot.status == "pending" for snapshot in first)


def test_claim_due_snapshot_claims_oldest_due_and_increments_attempts(session):
    artifact = _create_artifact(session)
    uploaded_at = datetime(2026, 7, 20, 8, 0, tzinfo=timezone.utc)
    snapshots = schedule_analytics_snapshots(session, artifact.id, uploaded_at)

    claimed = claim_due_snapshot(
        session,
        now=uploaded_at + timedelta(hours=73),
    )

    assert claimed is not None
    assert claimed.id == snapshots[0].id
    assert claimed.status == "running"
    assert claimed.attempts == 1


def test_complete_snapshot_records_metrics_and_capture_time(session):
    artifact = _create_artifact(session)
    uploaded_at = datetime(2026, 7, 20, 8, 0, tzinfo=timezone.utc)
    schedule_analytics_snapshots(session, artifact.id, uploaded_at)
    claimed = claim_due_snapshot(session, now=uploaded_at + timedelta(hours=25))
    captured_at = uploaded_at + timedelta(hours=25, minutes=2)

    completed = complete_snapshot(
        session,
        claimed.id,
        metrics={"views": 123, "averageViewPercentage": 81.5},
        captured_at=captured_at,
    )

    assert completed.status == "completed"
    assert completed.metrics_json["views"] == 123
    assert completed.captured_at == captured_at
    assert completed.last_error is None


def test_fail_snapshot_retries_with_backoff_then_stops(session):
    artifact = _create_artifact(session)
    uploaded_at = datetime(2026, 7, 20, 8, 0, tzinfo=timezone.utc)
    schedule_analytics_snapshots(session, artifact.id, uploaded_at)
    failure_time = uploaded_at + timedelta(hours=25)

    first_claim = claim_due_snapshot(session, now=failure_time)
    retry = fail_snapshot(
        session,
        first_claim.id,
        "quota unavailable",
        now=failure_time,
        max_attempts=2,
        base_backoff_seconds=60,
    )

    assert retry.status == "pending"
    assert retry.due_at == failure_time + timedelta(seconds=60)
    assert retry.last_error == "quota unavailable"

    second_claim = claim_due_snapshot(
        session,
        now=failure_time + timedelta(seconds=61),
    )
    failed = fail_snapshot(
        session,
        second_claim.id,
        "quota still unavailable",
        now=failure_time + timedelta(seconds=61),
        max_attempts=2,
        base_backoff_seconds=60,
    )

    assert failed.status == "failed"
    assert failed.attempts == 2
    assert failed.last_error == "quota still unavailable"


def test_list_snapshots_for_clip_orders_by_checkpoint(session):
    artifact = _create_artifact(session)
    uploaded_at = datetime(2026, 7, 20, 8, 0, tzinfo=timezone.utc)
    schedule_analytics_snapshots(session, artifact.id, uploaded_at)

    assert [
        snapshot.checkpoint_hours
        for snapshot in list_snapshots_for_clip(session, artifact.id)
    ] == [24, 72, 168]


def test_backfill_uploaded_clip_snapshots_is_idempotent(session):
    artifact = _create_artifact(session)
    uploaded_at = datetime(2026, 7, 20, 8, 0, tzinfo=timezone.utc)
    artifact.metadata_json = {
        **artifact.metadata_json,
        "uploadedAt": uploaded_at.isoformat(),
        "youtubeVideoId": "video-id",
    }
    session.commit()

    first = backfill_uploaded_clip_snapshots(session)
    second = backfill_uploaded_clip_snapshots(session)

    assert first == 1
    assert second == 0
    assert [
        snapshot.checkpoint_hours
        for snapshot in list_snapshots_for_clip(session, artifact.id)
    ] == [24, 72, 168]


def test_manual_sync_only_queues_checkpoints_that_have_reached_video_age(session):
    artifact = _create_artifact(session)
    uploaded_at = datetime(2026, 7, 20, 8, 0, tzinfo=timezone.utc)
    schedule_analytics_snapshots(session, artifact.id, uploaded_at)

    queued = queue_manual_analytics_sync(
        session,
        now=uploaded_at + timedelta(hours=25),
    )

    assert queued == 1
    snapshots = list_snapshots_for_clip(session, artifact.id)
    due_times = [
        snapshot.due_at.replace(tzinfo=timezone.utc) for snapshot in snapshots
    ]
    assert due_times[0] == uploaded_at + timedelta(hours=25)
    assert due_times[1] == uploaded_at + timedelta(hours=72)
    assert due_times[2] == uploaded_at + timedelta(hours=168)


def test_create_and_list_recommendations(session):
    profile = ensure_active_profile(session)
    recommendation = create_recommendation(
        session,
        profile_name="kids",
        based_on_version=profile.version,
        recommendation={
            "scoreWeights": {"loopability": 0.5},
            "durationMin": 30,
        },
        evidence={"clipCount": 12, "medianRetention": 82.0},
    )

    stored = list_recommendations(session, profile_name="kids")

    assert stored == [recommendation]
    assert stored[0].status == "pending"
    assert stored[0].evidence_json["clipCount"] == 12


def test_apply_recommendation_bounds_changes_and_creates_active_version(session):
    current = ensure_active_profile(session)
    recommendation = create_recommendation(
        session,
        profile_name="kids",
        based_on_version=current.version,
        recommendation={
            "scoreWeights": {
                "openingClarity": 0.99,
                "visualEnergy": 0.01,
                "loopability": 0.99,
            },
            "durationMin": 40,
            "durationMax": 20,
        },
        evidence={"clipCount": 12},
    )

    applied = apply_recommendation(session, recommendation.id)
    active = get_active_profile(session)

    assert applied.status == "applied"
    assert applied.resulting_version == 2
    assert active.version == 2
    assert active.active is True
    assert current.active is False
    assert active.config_json["durationMin"] == 25
    assert active.config_json["durationMax"] == 40
    assert sum(active.config_json["scoreWeights"].values()) == pytest.approx(1.0)

    old_weights = current.config_json["scoreWeights"]
    requested = recommendation.recommendation_json["scoreWeights"]
    bounded = {
        name: min(
            max(requested.get(name, value), value * 0.9),
            value * 1.1,
        )
        for name, value in old_weights.items()
    }
    bounded_total = sum(bounded.values())
    expected = {name: value / bounded_total for name, value in bounded.items()}
    assert active.config_json["scoreWeights"] == pytest.approx(expected)

    profiles = list(
        session.scalars(
            select(OptimizationProfile).order_by(OptimizationProfile.version)
        )
    )
    assert [profile.version for profile in profiles] == [1, 2]
    assert [profile.active for profile in profiles] == [False, True]


def test_apply_recommendation_rejects_stale_or_already_applied_entries(session):
    current = ensure_active_profile(session)
    recommendation = create_recommendation(
        session,
        profile_name="kids",
        based_on_version=current.version,
        recommendation={},
        evidence={},
    )
    apply_recommendation(session, recommendation.id)

    with pytest.raises(ValueError, match="pending"):
        apply_recommendation(session, recommendation.id)

    stale = create_recommendation(
        session,
        profile_name="kids",
        based_on_version=1,
        recommendation={},
        evidence={},
    )
    with pytest.raises(ValueError, match="active profile version"):
        apply_recommendation(session, stale.id)
