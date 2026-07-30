from datetime import datetime, timedelta, timezone

import runtime_health


def test_worker_heartbeat_records_fresh_liveness(monkeypatch, tmp_path):
    heartbeat_path = tmp_path / "runtime" / "worker-heartbeat.json"
    monkeypatch.setattr(runtime_health, "HEARTBEAT_PATH", heartbeat_path)

    written = runtime_health.write_worker_heartbeat(
        now=datetime(2026, 7, 28, 12, 0, tzinfo=timezone.utc)
    )
    state = runtime_health.read_worker_heartbeat(
        max_age_seconds=10,
        now=datetime(2026, 7, 28, 12, 0, 5, tzinfo=timezone.utc),
    )

    assert written == heartbeat_path
    assert state["status"] == "ok"
    assert state["fresh"] is True
    assert state["ageSeconds"] == 5


def test_worker_heartbeat_reports_stale_or_missing(monkeypatch, tmp_path):
    heartbeat_path = tmp_path / "runtime" / "worker-heartbeat.json"
    monkeypatch.setattr(runtime_health, "HEARTBEAT_PATH", heartbeat_path)

    missing = runtime_health.read_worker_heartbeat()
    assert missing["status"] == "missing"
    assert missing["fresh"] is False

    runtime_health.write_worker_heartbeat(
        now=datetime(2026, 7, 28, 12, 0, tzinfo=timezone.utc)
    )
    stale = runtime_health.read_worker_heartbeat(
        max_age_seconds=10,
        now=datetime(2026, 7, 28, 12, 0, 30, tzinfo=timezone.utc),
    )

    assert stale["status"] == "stale"
    assert stale["fresh"] is False
    assert stale["ageSeconds"] == 30
