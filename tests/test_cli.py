from types import SimpleNamespace

import pytest

import cli


class FakeApi:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if not self.responses:
            raise AssertionError(f"Unexpected API call: {method} {path}")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def test_cli_health_prints_json_and_success_exit(capsys):
    api = FakeApi(
        [
            {
                "status": "success",
                "health": {
                    "status": "ok",
                    "checks": {
                        "backend": {"status": "ok"},
                        "worker": {"status": "ok"},
                    },
                },
            }
        ]
    )

    code = cli.main(["health", "--json"], api=api, runtime=cli.NoopRuntime())

    assert code == 0
    assert '"status": "success"' in capsys.readouterr().out
    assert api.calls == [("GET", "/api/system/health", None)]


def test_cli_preflight_maps_blockers_to_exit_code_2(capsys):
    api = FakeApi(
        [
            {
                "status": "success",
                "preflight": {
                    "ready": False,
                    "blockers": ["source_available"],
                    "warnings": [],
                    "source": None,
                    "checks": [],
                },
            }
        ]
    )

    code = cli.main(
        ["preflight", "--url", "https://www.youtube.com/watch?v=source", "--json"],
        api=api,
        runtime=cli.NoopRuntime(),
    )

    assert code == 2
    assert '"source_available"' in capsys.readouterr().out


def test_cli_preflight_channel_url_resolves_latest_video(monkeypatch, capsys):
    api = FakeApi(
        [
            {
                "status": "success",
                "preflight": {
                    "ready": True,
                    "source": {"sourceVideoId": "latest-video"},
                    "warnings": [],
                    "checks": [],
                },
            }
        ]
    )
    monkeypatch.setattr(
        cli,
        "list_channel_video_urls",
        lambda url, limit=1: ["https://www.youtube.com/watch?v=latest-video"],
    )

    code = cli.main(
        [
            "preflight",
            "--channel-url",
            "https://www.youtube.com/@channel",
            "--json",
        ],
        api=api,
        runtime=cli.NoopRuntime(),
    )

    assert code == 0
    assert api.calls[0][2]["youtubeUrl"] == (
        "https://www.youtube.com/watch?v=latest-video"
    )
    assert '"resolvedVideoUrl": "https://www.youtube.com/watch?v=latest-video"' in capsys.readouterr().out


def test_cli_run_accepts_explicit_video_url_flag(capsys):
    api = FakeApi(
        [
            {"status": "success", "preflight": {"ready": True, "source": {"sourceVideoId": "src-1"}, "warnings": []}},
            {"status": "success", "message": "queued", "jobId": "generation-job"},
            {"status": "success", "job": {"id": "generation-job", "state": "completed"}},
            {
                "status": "success",
                "clips": [
                    {
                        "id": 10,
                        "uploadStatus": "not_requested",
                        "reviewStatus": "review_pending",
                        "qaStatus": "passed",
                        "qualityScore": 75,
                        "clipNumber": 1,
                        "mediaUrl": "/api/clips/10/media",
                    }
                ],
            },
        ]
    )

    code = cli.main(
        [
            "run",
            "--video-url",
            "https://www.youtube.com/watch?v=source",
            "--wait",
            "--json",
        ],
        api=api,
        runtime=cli.NoopRuntime(),
    )

    assert code == 0
    assert api.calls[0][2]["youtubeUrl"] == "https://www.youtube.com/watch?v=source"
    assert '"selectedClipId": 10' in capsys.readouterr().out


def test_select_upload_candidate_prefers_highest_score_passed_clip():
    clips = [
        {
            "id": 1,
            "uploadStatus": "not_requested",
            "reviewStatus": "review_pending",
            "qaStatus": "failed",
            "qualityScore": 99,
            "mediaUrl": "/api/clips/1/media",
        },
        {
            "id": 2,
            "uploadStatus": "not_requested",
            "reviewStatus": "review_pending",
            "qaStatus": "warning",
            "qaWarnings": ["Crop confidence is low."],
            "qualityScore": 90,
            "clipNumber": 2,
            "mediaUrl": "/api/clips/2/media",
        },
        {
            "id": 3,
            "uploadStatus": "not_requested",
            "reviewStatus": "review_pending",
            "qaStatus": "passed",
            "qualityScore": 80,
            "clipNumber": 1,
            "mediaUrl": "/api/clips/3/media",
        },
    ]

    assert cli.select_upload_candidate(clips)["id"] == 3


def test_cli_run_generates_selects_one_clip_and_uploads(capsys):
    api = FakeApi(
        [
            {"status": "success", "preflight": {"ready": True, "source": {"sourceVideoId": "src-1"}, "warnings": []}},
            {"status": "success", "message": "queued", "jobId": "generation-job"},
            {"status": "success", "job": {"id": "generation-job", "state": "completed"}},
            {
                "status": "success",
                "clips": [
                    {
                        "id": 10,
                        "uploadStatus": "not_requested",
                        "reviewStatus": "review_pending",
                        "qaStatus": "passed",
                        "qualityScore": 75,
                        "clipNumber": 1,
                        "mediaUrl": "/api/clips/10/media",
                    }
                ],
            },
            {"status": "success", "message": "upload queued", "jobId": "upload-job", "clip": {"id": 10}},
            {"status": "success", "job": {"id": "upload-job", "state": "completed"}},
            {
                "status": "success",
                "clip": {
                    "id": 10,
                    "uploadStatus": "uploaded",
                    "youtubeUrl": "https://www.youtube.com/watch?v=uploaded",
                    "analyticsScheduleCreated": True,
                    "qaStatus": "passed",
                },
            },
        ]
    )

    code = cli.main(
        [
            "run",
            "--url",
            "https://www.youtube.com/watch?v=source",
            "--profile",
            "kids",
            "--auto-upload",
            "--upload-limit",
            "1",
            "--wait",
            "--json",
        ],
        api=api,
        runtime=cli.NoopRuntime(),
    )

    output = capsys.readouterr().out
    assert code == 0
    assert '"selectedClipId": 10' in output
    assert '"uploadJobId": "upload-job"' in output
    assert '"youtubeUrl": "https://www.youtube.com/watch?v=uploaded"' in output
    assert api.calls[0][1] == "/api/preflight/youtube"
    assert api.calls[3] == ("GET", "/api/jobs/generation-job/clips", None)
    assert api.calls[4] == ("POST", "/api/clips/10/upload", None)


def test_schedule_run_uses_next_source_and_records_run(capsys):
    api = FakeApi(
        [
            {
                "status": "success",
                "sources": [
                    {
                        "id": 4,
                        "sourceUrl": "https://www.youtube.com/watch?v=source",
                        "lastSourceVideoId": None,
                    }
                ],
            },
            {"status": "success", "run": {"id": 9}},
            {"status": "success", "preflight": {"ready": True, "source": {"sourceVideoId": "src-1"}, "warnings": []}},
            {"status": "success", "message": "queued", "jobId": "generation-job"},
            {"status": "success", "job": {"id": "generation-job", "state": "completed"}},
            {
                "status": "success",
                "clips": [
                    {
                        "id": 10,
                        "uploadStatus": "not_requested",
                        "reviewStatus": "review_pending",
                        "qaStatus": "passed",
                        "qualityScore": 75,
                        "clipNumber": 1,
                        "mediaUrl": "/api/clips/10/media",
                    }
                ],
            },
            {"status": "success", "message": "upload queued", "jobId": "upload-job", "clip": {"id": 10}},
            {"status": "success", "job": {"id": "upload-job", "state": "completed"}},
            {
                "status": "success",
                "clip": {
                    "id": 10,
                    "uploadStatus": "uploaded",
                    "youtubeUrl": "https://www.youtube.com/watch?v=uploaded",
                    "analyticsScheduleCreated": True,
                    "qaStatus": "passed",
                },
            },
            {"status": "success", "run": {"id": 9, "status": "completed"}},
        ]
    )

    code = cli.main(
        ["schedule-run", "--preset", "kids-auto", "--json"],
        api=api,
        runtime=cli.NoopRuntime(),
    )

    assert code == 0
    assert '"runId": 9' in capsys.readouterr().out
    assert api.calls[0] == ("GET", "/api/automation/sources", None)
    assert api.calls[1] == (
        "POST",
        "/api/automation/runs",
        {"preset": "kids-auto", "sourceId": 4},
    )
    assert api.calls[-1][0:2] == ("PATCH", "/api/automation/runs/9")


def test_schedule_run_skips_duplicate_source_video(capsys):
    api = FakeApi(
        [
            {
                "status": "success",
                "sources": [
                    {
                        "id": 4,
                        "sourceUrl": "https://www.youtube.com/watch?v=source",
                        "lastSourceVideoId": "src-1",
                    }
                ],
            },
            {"status": "success", "run": {"id": 9}},
            {"status": "success", "preflight": {"ready": True, "source": {"sourceVideoId": "src-1"}, "warnings": []}},
            {"status": "success", "run": {"id": 9, "status": "failed"}},
        ]
    )

    code = cli.main(
        ["schedule-run", "--preset", "kids-auto", "--json"],
        api=api,
        runtime=cli.NoopRuntime(),
    )

    assert code == 2
    assert '"duplicate source video"' in capsys.readouterr().out


def test_sources_add_list_remove_call_api(capsys):
    api = FakeApi(
        [
            {"status": "success", "source": {"id": 1, "sourceUrl": "https://youtu.be/a"}},
            {"status": "success", "sources": [{"id": 1, "sourceUrl": "https://youtu.be/a"}]},
            {"status": "success", "source": {"id": 1, "enabled": False}},
        ]
    )

    add_code = cli.main(
        ["sources", "add", "--url", "https://youtu.be/a", "--label", "A", "--json"],
        api=api,
        runtime=cli.NoopRuntime(),
    )
    list_code = cli.main(["sources", "list", "--json"], api=api, runtime=cli.NoopRuntime())
    remove_code = cli.main(["sources", "remove", "--id", "1", "--json"], api=api, runtime=cli.NoopRuntime())

    assert (add_code, list_code, remove_code) == (0, 0, 0)
    assert api.calls == [
        ("POST", "/api/automation/sources", {"sourceUrl": "https://youtu.be/a", "label": "A"}),
        ("GET", "/api/automation/sources", None),
        ("DELETE", "/api/automation/sources/1", None),
    ]


def test_sources_add_accepts_channel_url_flag(capsys):
    api = FakeApi(
        [
            {
                "status": "success",
                "source": {
                    "id": 1,
                    "sourceUrl": "https://www.youtube.com/@channel",
                },
            },
        ]
    )

    code = cli.main(
        [
            "sources",
            "add",
            "--channel-url",
            "https://www.youtube.com/@channel",
            "--label",
            "Channel",
            "--json",
        ],
        api=api,
        runtime=cli.NoopRuntime(),
    )

    assert code == 0
    assert api.calls == [
        (
            "POST",
            "/api/automation/sources",
            {
                "sourceUrl": "https://www.youtube.com/@channel",
                "label": "Channel",
            },
        )
    ]
