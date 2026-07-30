import subprocess

import omniroute_watchdog


class FakeResponse:
    def __init__(self, status_code: int):
        self.status_code = status_code


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeProcess:
    def poll(self):
        return None


def _configure(monkeypatch) -> None:
    monkeypatch.setenv("AI_PROVIDER", "omniroute")
    monkeypatch.setenv("OMNIROUTE_AUTOSTART", "true")
    monkeypatch.setenv("OMNIROUTE_BASE_URL", "http://localhost:20128/v1")
    monkeypatch.setenv("OMNIROUTE_STARTUP_TIMEOUT", "2")
    monkeypatch.setenv("OMNIROUTE_HEALTH_TIMEOUT", "1")
    monkeypatch.setenv("OMNIROUTE_STARTUP_POLL_SECONDS", "1")
    monkeypatch.setenv("OMNIROUTE_RESTART_COOLDOWN", "60")
    omniroute_watchdog.reset_watchdog_state()


def test_returns_ready_without_starting_when_omniroute_is_healthy(monkeypatch):
    _configure(monkeypatch)
    launches = []
    monkeypatch.setattr(
        omniroute_watchdog.requests,
        "get",
        lambda *args, **kwargs: FakeResponse(200),
    )
    monkeypatch.setattr(
        omniroute_watchdog.subprocess,
        "Popen",
        lambda *args, **kwargs: launches.append((args, kwargs)),
    )

    status = omniroute_watchdog.ensure_omniroute_available()

    assert status.ready is True
    assert status.state == "ready"
    assert status.message == "OmniRoute server is ready."
    assert launches == []


def test_starts_omniroute_and_waits_for_health(monkeypatch):
    _configure(monkeypatch)
    clock = FakeClock()
    health_results = iter([ConnectionError("offline"), FakeResponse(503), FakeResponse(200)])
    launches = []

    def fake_get(*args, **kwargs):
        result = next(health_results)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(omniroute_watchdog.requests, "get", fake_get)
    monkeypatch.setattr(omniroute_watchdog.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(omniroute_watchdog.time, "sleep", clock.sleep)
    monkeypatch.setattr(
        omniroute_watchdog.shutil,
        "which",
        lambda command: "C:\\Tools\\omniroute.cmd",
    )

    def fake_popen(args, **kwargs):
        launches.append((args, kwargs))
        return FakeProcess()

    monkeypatch.setattr(omniroute_watchdog.subprocess, "Popen", fake_popen)

    status = omniroute_watchdog.ensure_omniroute_available()

    assert status.ready is True
    assert status.state == "recovered"
    assert status.message == "OmniRoute server was started automatically."
    assert len(launches) == 1
    assert "--no-open" in launches[0][0]
    assert launches[0][1]["stdout"] is subprocess.DEVNULL
    assert launches[0][1]["stderr"] is subprocess.DEVNULL


def test_timeout_returns_warning_instead_of_raising(monkeypatch):
    _configure(monkeypatch)
    clock = FakeClock()
    monkeypatch.setenv("OMNIROUTE_STARTUP_TIMEOUT", "1")
    monkeypatch.setattr(
        omniroute_watchdog.requests,
        "get",
        lambda *args, **kwargs: (_ for _ in ()).throw(ConnectionError("offline")),
    )
    monkeypatch.setattr(omniroute_watchdog.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(omniroute_watchdog.time, "sleep", clock.sleep)
    monkeypatch.setattr(
        omniroute_watchdog.shutil,
        "which",
        lambda command: "C:\\Tools\\omniroute.cmd",
    )
    monkeypatch.setattr(
        omniroute_watchdog.subprocess,
        "Popen",
        lambda *args, **kwargs: FakeProcess(),
    )

    status = omniroute_watchdog.ensure_omniroute_available()

    assert status.ready is False
    assert status.state == "unavailable"
    assert "fallback clipping" in status.message.lower()


def test_disabled_autostart_never_launches_process(monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setenv("OMNIROUTE_AUTOSTART", "false")
    monkeypatch.setattr(
        omniroute_watchdog.requests,
        "get",
        lambda *args, **kwargs: (_ for _ in ()).throw(ConnectionError("offline")),
    )
    launches = []
    monkeypatch.setattr(
        omniroute_watchdog.subprocess,
        "Popen",
        lambda *args, **kwargs: launches.append((args, kwargs)),
    )

    status = omniroute_watchdog.ensure_omniroute_available()

    assert status.ready is False
    assert status.state == "disabled"
    assert launches == []


def test_cooldown_prevents_repeated_launches(monkeypatch):
    _configure(monkeypatch)
    clock = FakeClock()
    monkeypatch.setenv("OMNIROUTE_STARTUP_TIMEOUT", "0")
    monkeypatch.setattr(
        omniroute_watchdog.requests,
        "get",
        lambda *args, **kwargs: (_ for _ in ()).throw(ConnectionError("offline")),
    )
    monkeypatch.setattr(omniroute_watchdog.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(omniroute_watchdog.time, "sleep", clock.sleep)
    monkeypatch.setattr(
        omniroute_watchdog.shutil,
        "which",
        lambda command: "C:\\Tools\\omniroute.cmd",
    )
    launches = []
    monkeypatch.setattr(
        omniroute_watchdog.subprocess,
        "Popen",
        lambda *args, **kwargs: launches.append((args, kwargs)) or FakeProcess(),
    )

    first = omniroute_watchdog.ensure_omniroute_available()
    second = omniroute_watchdog.ensure_omniroute_available()

    assert first.state == "unavailable"
    assert second.state == "cooldown"
    assert len(launches) == 1
