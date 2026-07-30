import os
from datetime import datetime, timezone

import pytest


os.environ.setdefault("PEXELS_API_KEY", "test-key")
os.environ.setdefault("IMAGEMAGICK_BINARY", "/bin/echo")
os.environ.setdefault("FFMPEG_BINARY", "/bin/echo")
os.environ.setdefault("DATABASE_URL", "sqlite:///moneyprinter_api_analytics_bootstrap.db")

import main
from analytics_repository import (
    create_recommendation,
    ensure_active_profile,
    schedule_analytics_snapshots,
)
from repository import create_clip_artifact, create_job


@pytest.fixture
def analytics_client(monkeypatch, session_factory):
    monkeypatch.setattr(main, "SessionLocal", session_factory)
    return main.app.test_client()


def _uploaded_clip(session_factory) -> int:
    with session_factory() as session:
        job = create_job(
            session,
            payload={"mode": "youtube_repurpose", "contentProfile": "kids"},
        )
        artifact = create_clip_artifact(
            session,
            job_id=job.id,
            path="/tmp/clip.mp4",
            metadata={
                "contentProfile": "kids",
                "profileVersion": 1,
                "durationBand": "medium",
                "youtubeVideoId": "video-123",
                "uploadedAt": "2026-07-01T00:00:00+00:00",
            },
        )
        schedule_analytics_snapshots(
            session,
            artifact.id,
            datetime(2026, 7, 1, tzinfo=timezone.utc),
        )
        return artifact.id


def test_analytics_status_and_authorization_url_are_exposed(
    analytics_client,
    monkeypatch,
):
    monkeypatch.setattr(
        main,
        "analytics_oauth_status",
        lambda: {"status": "ready", "hasAnalyticsReadonlyScope": True},
    )
    monkeypatch.setattr(
        main,
        "create_oauth_authorization_url",
        lambda: "https://accounts.google.test/consent",
    )

    status = analytics_client.get("/api/analytics/status")
    authorize = analytics_client.get("/api/youtube/oauth/authorize")

    assert status.status_code == 200
    assert status.get_json()["connected"] is True
    assert authorize.get_json()["authorizationUrl"] == (
        "https://accounts.google.test/consent"
    )


def test_clip_analytics_and_manual_sync_are_available(
    analytics_client,
    session_factory,
):
    artifact_id = _uploaded_clip(session_factory)

    detail = analytics_client.get(f"/api/clips/{artifact_id}/analytics")
    clip = analytics_client.get(f"/api/clips/{artifact_id}")
    sync = analytics_client.post("/api/analytics/sync")

    assert detail.status_code == 200
    assert [item["checkpointHours"] for item in detail.get_json()["snapshots"]] == [
        24,
        72,
        168,
    ]
    assert clip.get_json()["clip"]["analyticsSummary"]["checkpoints"] == {
        "24": "pending",
        "72": "pending",
        "168": "pending",
    }
    assert clip.get_json()["clip"]["analyticsSummary"]["snapshotStates"] == [
        {
            "checkpointHours": 24,
            "status": "pending",
            "dueAt": clip.get_json()["clip"]["analyticsSummary"]["snapshots"][0]["dueAt"],
            "attempts": 0,
            "lastError": None,
        },
        {
            "checkpointHours": 72,
            "status": "pending",
            "dueAt": clip.get_json()["clip"]["analyticsSummary"]["snapshots"][1]["dueAt"],
            "attempts": 0,
            "lastError": None,
        },
        {
            "checkpointHours": 168,
            "status": "pending",
            "dueAt": clip.get_json()["clip"]["analyticsSummary"]["snapshots"][2]["dueAt"],
            "attempts": 0,
            "lastError": None,
        },
    ]
    assert clip.get_json()["clip"]["analyticsSummary"]["pendingCount"] == 3
    assert clip.get_json()["clip"]["analyticsSummary"]["completedCount"] == 0
    assert clip.get_json()["clip"]["analyticsSummary"]["nextDueAt"]
    assert sync.status_code == 202
    assert sync.get_json()["queued"] == 3
    assert sync.get_json()["message"] == "Analytics sync queued for 3 snapshot(s)."


def test_analytics_summary_and_recommendation_apply(
    analytics_client,
    session_factory,
    monkeypatch,
):
    monkeypatch.setattr(
        main,
        "summarize_completed_snapshots",
        lambda _session: [{"profileVersion": 1, "checkpointHours": 72}],
    )
    with session_factory() as session:
        profile = ensure_active_profile(session)
        recommendation = create_recommendation(
            session,
            profile_name="kids",
            based_on_version=profile.version,
            recommendation={"durationMin": 25, "durationMax": 40},
            evidence={"clipCount": 12},
        )
        recommendation_id = recommendation.id

    summary = analytics_client.get("/api/analytics/summary")
    listed = analytics_client.get("/api/optimization/recommendations")
    applied = analytics_client.post(
        f"/api/optimization/recommendations/{recommendation_id}/apply"
    )

    assert summary.status_code == 200
    assert summary.get_json()["groups"][0]["checkpointHours"] == 72
    assert listed.get_json()["recommendations"][0]["id"] == recommendation_id
    assert applied.status_code == 200
    assert applied.get_json()["recommendation"]["status"] == "applied"
