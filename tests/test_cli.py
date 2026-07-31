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


def test_cli_main_loads_env_file_before_resolving_channel_url(
    monkeypatch, tmp_path, capsys
):
    env_file = tmp_path / ".env"
    env_file.write_text("YOUTUBE_COOKIES_MODE=off\n", encoding="utf-8")
    seen = {}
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

    def fake_list_channel_video_urls(url, limit=1):
        import youtube_cookies

        seen["mode"] = youtube_cookies.youtube_cookies_mode()
        return ["https://www.youtube.com/watch?v=latest-video"]

    monkeypatch.delenv("YOUTUBE_COOKIES_MODE", raising=False)
    monkeypatch.setattr(cli, "ENV_FILE", env_file)
    monkeypatch.setattr(cli, "list_channel_video_urls", fake_list_channel_video_urls)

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
    assert seen["mode"] == "off"
    assert '"resolvedVideoUrl": "https://www.youtube.com/watch?v=latest-video"' in capsys.readouterr().out


def test_cli_preflight_channel_url_tries_next_video_when_latest_is_unavailable(
    monkeypatch, capsys
):
    api = FakeApi(
        [
            {
                "status": "success",
                "preflight": {
                    "ready": False,
                    "source": None,
                    "blockers": ["source_available"],
                    "warnings": [],
                    "checks": [],
                },
            },
            {
                "status": "success",
                "preflight": {
                    "ready": True,
                    "source": {"sourceVideoId": "second-video"},
                    "blockers": [],
                    "warnings": [],
                    "checks": [],
                },
            },
        ]
    )
    monkeypatch.setattr(
        cli,
        "list_channel_video_urls",
        lambda url, limit=1: [
            "https://www.youtube.com/watch?v=latest-video",
            "https://www.youtube.com/watch?v=second-video",
        ],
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
    assert api.calls[1][2]["youtubeUrl"] == (
        "https://www.youtube.com/watch?v=second-video"
    )
    assert '"resolvedVideoUrl": "https://www.youtube.com/watch?v=second-video"' in capsys.readouterr().out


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
            {"status": "success", "run": {"id": 9, "status": "running"}},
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
            {"status": "success", "run": {"id": 9, "status": "running"}},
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


def test_schedule_run_records_generation_progress_before_waiting(capsys):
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
            {"status": "success", "run": {"id": 9, "status": "running"}},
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
            {"status": "success", "run": {"id": 9, "status": "running"}},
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
    assert '"generationJobId": "generation-job"' in capsys.readouterr().out
    assert api.calls[4] == (
        "PATCH",
        "/api/automation/runs/9",
        {
            "status": "running",
            "sourceVideoId": "src-1",
            "generationJobId": "generation-job",
            "result": {
                "status": "running",
                "runId": 9,
                "sourceInputUrl": "https://www.youtube.com/watch?v=source",
                "sourceInputType": "video",
                "sourceUrl": "https://www.youtube.com/watch?v=source",
                "sourceVideoId": "src-1",
                "generationJobId": "generation-job",
                "selectedClipId": None,
                "uploadJobId": None,
                "youtubeUrl": None,
                "qaStatus": None,
                "analyticsScheduleCreated": False,
                "error": None,
            },
        },
    )
    assert api.calls[8] == (
        "PATCH",
        "/api/automation/runs/9",
        {
            "status": "running",
            "sourceVideoId": "src-1",
            "generationJobId": "generation-job",
            "selectedClipId": 10,
            "uploadJobId": "upload-job",
            "result": {
                "status": "running",
                "runId": 9,
                "sourceInputUrl": "https://www.youtube.com/watch?v=source",
                "sourceInputType": "video",
                "sourceUrl": "https://www.youtube.com/watch?v=source",
                "sourceVideoId": "src-1",
                "generationJobId": "generation-job",
                "selectedClipId": 10,
                "uploadJobId": "upload-job",
                "youtubeUrl": None,
                "qaStatus": "passed",
                "analyticsScheduleCreated": False,
                "error": None,
            },
        },
    )


def test_schedule_run_ranks_channel_candidates_by_trend_signals(monkeypatch, capsys):
    api = FakeApi(
        [
            {
                "status": "success",
                "sources": [
                    {
                        "id": 4,
                        "sourceUrl": "https://www.youtube.com/@channel",
                        "lastSourceVideoId": None,
                    }
                ],
            },
            {"status": "success", "run": {"id": 9}},
            {"status": "success", "preflight": {"ready": True, "source": {"sourceVideoId": "trending"}, "warnings": []}},
            {"status": "success", "message": "queued", "jobId": "generation-job"},
            {"status": "success", "run": {"id": 9, "status": "running"}},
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
            {"status": "success", "run": {"id": 9, "status": "running"}},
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
    monkeypatch.setattr(
        cli,
        "list_channel_video_candidates",
        lambda url, limit=10: [
            {
                "url": "https://www.youtube.com/watch?v=latest-low",
                "id": "latest-low",
                "viewCount": 100,
                "uploadDate": "20260730",
                "duration": 180,
            },
            {
                "url": "https://www.youtube.com/watch?v=trending",
                "id": "trending",
                "viewCount": 250000,
                "uploadDate": "20260729",
                "duration": 180,
            },
        ],
        raising=False,
    )

    code = cli.main(
        ["schedule-run", "--preset", "kids-auto", "--json"],
        api=api,
        runtime=cli.NoopRuntime(),
    )

    assert code == 0
    assert api.calls[2][2]["youtubeUrl"] == (
        "https://www.youtube.com/watch?v=trending"
    )
    assert api.calls[3][2]["youtubeUrl"] == (
        "https://www.youtube.com/watch?v=trending"
    )
    assert '"sourceVideoId": "trending"' in capsys.readouterr().out


def test_schedule_run_resumes_completed_generation_into_upload(capsys):
    api = FakeApi(
        [
            {
                "status": "success",
                "sources": [
                    {
                        "id": 4,
                        "sourceUrl": "https://www.youtube.com/@channel",
                        "status": "running",
                        "lastSourceVideoId": "old",
                    }
                ],
            },
            {
                "status": "success",
                "runs": [
                    {
                        "id": 12,
                        "status": "running",
                        "sourceVideoId": "src-2",
                        "sourceUrl": "https://www.youtube.com/@channel",
                        "generationJobId": "generation-job",
                        "selectedClipId": None,
                        "uploadJobId": None,
                        "youtubeUrl": None,
                        "error": None,
                        "result": {
                            "status": "running",
                            "runId": 12,
                            "sourceInputUrl": "https://www.youtube.com/@channel",
                            "sourceInputType": "channel",
                            "sourceUrl": "https://www.youtube.com/watch?v=src-2",
                            "sourceVideoId": "src-2",
                            "generationJobId": "generation-job",
                            "selectedClipId": None,
                            "uploadJobId": None,
                            "youtubeUrl": None,
                            "qaStatus": None,
                            "analyticsScheduleCreated": False,
                            "error": None,
                        },
                    }
                ],
            },
            {"status": "success", "job": {"id": "generation-job", "state": "completed"}},
            {
                "status": "success",
                "clips": [
                    {
                        "id": 21,
                        "uploadStatus": "not_requested",
                        "reviewStatus": "review_pending",
                        "qaStatus": "passed",
                        "qualityScore": 88,
                        "clipNumber": 1,
                        "mediaUrl": "/api/clips/21/media",
                    }
                ],
            },
            {"status": "success", "message": "upload queued", "jobId": "upload-job", "clip": {"id": 21}},
            {"status": "success", "run": {"id": 12, "status": "running"}},
            {"status": "success", "job": {"id": "upload-job", "state": "completed"}},
            {
                "status": "success",
                "clip": {
                    "id": 21,
                    "uploadStatus": "uploaded",
                    "youtubeUrl": "https://www.youtube.com/watch?v=uploaded-2",
                    "analyticsScheduleCreated": True,
                    "qaStatus": "passed",
                },
            },
            {"status": "success", "run": {"id": 12, "status": "completed"}},
        ]
    )

    code = cli.main(
        ["schedule-run", "--preset", "kids-auto", "--json"],
        api=api,
        runtime=cli.NoopRuntime(),
    )

    assert code == 0
    output = capsys.readouterr().out
    assert '"runId": 12' in output
    assert '"youtubeUrl": "https://www.youtube.com/watch?v=uploaded-2"' in output
    assert ("POST", "/api/automation/runs", {"preset": "kids-auto", "sourceId": 4}) not in api.calls
    assert api.calls[2] == ("GET", "/api/jobs/generation-job", None)
    assert api.calls[4] == ("POST", "/api/clips/21/upload", None)


def test_schedule_run_marks_stale_unstarted_run_failed_and_reuses_source(capsys):
    api = FakeApi(
        [
            {
                "status": "success",
                "sources": [
                    {
                        "id": 4,
                        "sourceUrl": "https://www.youtube.com/watch?v=fresh",
                        "status": "running",
                        "lastSourceVideoId": None,
                    }
                ],
            },
            {
                "status": "success",
                "runs": [
                    {
                        "id": 11,
                        "status": "queued",
                        "sourceId": 4,
                        "sourceUrl": "https://www.youtube.com/watch?v=fresh",
                        "generationJobId": None,
                        "uploadJobId": None,
                        "error": None,
                    }
                ],
            },
            {"status": "success", "run": {"id": 11, "status": "failed"}},
            {"status": "success", "run": {"id": 12}},
            {"status": "success", "preflight": {"ready": True, "source": {"sourceVideoId": "fresh"}, "warnings": []}},
            {"status": "success", "message": "queued", "jobId": "generation-job"},
            {"status": "success", "run": {"id": 12, "status": "running"}},
            {"status": "success", "job": {"id": "generation-job", "state": "completed"}},
            {
                "status": "success",
                "clips": [
                    {
                        "id": 22,
                        "uploadStatus": "not_requested",
                        "reviewStatus": "review_pending",
                        "qaStatus": "passed",
                        "qualityScore": 80,
                        "clipNumber": 1,
                        "mediaUrl": "/api/clips/22/media",
                    }
                ],
            },
            {"status": "success", "message": "upload queued", "jobId": "upload-job", "clip": {"id": 22}},
            {"status": "success", "run": {"id": 12, "status": "running"}},
            {"status": "success", "job": {"id": "upload-job", "state": "completed"}},
            {
                "status": "success",
                "clip": {
                    "id": 22,
                    "uploadStatus": "uploaded",
                    "youtubeUrl": "https://www.youtube.com/watch?v=uploaded-3",
                    "analyticsScheduleCreated": True,
                    "qaStatus": "passed",
                },
            },
            {"status": "success", "run": {"id": 12, "status": "completed"}},
        ]
    )

    code = cli.main(
        ["schedule-run", "--preset", "kids-auto", "--json"],
        api=api,
        runtime=cli.NoopRuntime(),
    )

    assert code == 0
    assert '"runId": 12' in capsys.readouterr().out
    assert api.calls[2] == (
        "PATCH",
        "/api/automation/runs/11",
        {
            "status": "failed",
            "error": "stale automation run without generation job",
            "result": {
                "status": "error",
                "runId": 11,
                "sourceInputUrl": "https://www.youtube.com/watch?v=fresh",
                "sourceInputType": "auto",
                "sourceUrl": "https://www.youtube.com/watch?v=fresh",
                "sourceVideoId": None,
                "generationJobId": None,
                "selectedClipId": None,
                "uploadJobId": None,
                "youtubeUrl": None,
                "qaStatus": None,
                "analyticsScheduleCreated": False,
                "error": "stale automation run without generation job",
            },
        },
    )
    assert api.calls[3] == (
        "POST",
        "/api/automation/runs",
        {"preset": "kids-auto", "sourceId": 4},
    )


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
            {"status": "success", "runs": [{"sourceVideoId": "src-1"}]},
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


def test_schedule_run_tries_next_channel_candidate_when_latest_was_uploaded(
    monkeypatch, capsys
):
    api = FakeApi(
        [
            {
                "status": "success",
                "sources": [
                    {
                        "id": 4,
                        "sourceUrl": "https://www.youtube.com/@channel",
                        "lastSourceVideoId": "already-uploaded",
                    }
                ],
            },
            {
                "status": "success",
                "runs": [
                    {"sourceVideoId": "already-uploaded"},
                ],
            },
            {"status": "success", "run": {"id": 9}},
            {
                "status": "success",
                "preflight": {
                    "ready": True,
                    "source": {"sourceVideoId": "already-uploaded"},
                    "warnings": [],
                    "checks": [],
                },
            },
            {
                "status": "success",
                "preflight": {
                    "ready": True,
                    "source": {"sourceVideoId": "fresh-video"},
                    "warnings": [],
                    "checks": [],
                },
            },
            {"status": "success", "message": "queued", "jobId": "generation-job"},
            {"status": "success", "run": {"id": 9, "status": "running"}},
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
            {"status": "success", "run": {"id": 9, "status": "running"}},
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
    monkeypatch.setattr(
        cli,
        "list_channel_video_urls",
        lambda url, limit=1: [
            "https://www.youtube.com/watch?v=already-uploaded",
            "https://www.youtube.com/watch?v=fresh-video",
        ],
    )

    code = cli.main(
        ["schedule-run", "--preset", "kids-auto", "--json"],
        api=api,
        runtime=cli.NoopRuntime(),
    )

    assert code == 0
    assert api.calls[3][2]["youtubeUrl"] == (
        "https://www.youtube.com/watch?v=already-uploaded"
    )
    assert api.calls[4][2]["youtubeUrl"] == (
        "https://www.youtube.com/watch?v=fresh-video"
    )
    assert api.calls[5][2]["youtubeUrl"] == (
        "https://www.youtube.com/watch?v=fresh-video"
    )
    assert '"sourceVideoId": "fresh-video"' in capsys.readouterr().out


def test_schedule_run_records_failed_run_when_channel_candidates_are_unavailable(
    capsys,
):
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
            {
                "status": "success",
                "preflight": {
                    "ready": False,
                    "source": None,
                    "blockers": ["source_available"],
                    "warnings": [],
                    "checks": [],
                },
                "resolvedVideoUrl": "https://www.youtube.com/watch?v=source",
            },
            {"status": "success", "run": {"id": 9, "status": "failed"}},
        ]
    )

    code = cli.main(
        ["schedule-run", "--preset", "kids-auto", "--json"],
        api=api,
        runtime=cli.NoopRuntime(),
    )

    assert code == 2
    assert '"preflight blocked"' in capsys.readouterr().out
    assert api.calls[-1] == (
        "PATCH",
        "/api/automation/runs/9",
        {
            "status": "failed",
            "sourceVideoId": None,
            "generationJobId": None,
            "selectedClipId": None,
            "uploadJobId": None,
            "youtubeUrl": None,
            "error": "preflight blocked",
            "result": {
                "status": "error",
                "runId": 9,
                "sourceInputUrl": "https://www.youtube.com/watch?v=source",
                "sourceInputType": "video",
                "sourceUrl": "https://www.youtube.com/watch?v=source",
                "sourceVideoId": None,
                "generationJobId": None,
                "selectedClipId": None,
                "uploadJobId": None,
                "youtubeUrl": None,
                "qaStatus": None,
                "analyticsScheduleCreated": False,
                "error": "preflight blocked",
            },
        },
    )


def test_schedule_run_records_failed_run_when_source_resolution_fails(
    monkeypatch, capsys
):
    api = FakeApi(
        [
            {
                "status": "success",
                "sources": [
                    {
                        "id": 4,
                        "sourceUrl": "https://www.youtube.com/@channel",
                        "lastSourceVideoId": None,
                    }
                ],
            },
            {"status": "success", "run": {"id": 9}},
            {"status": "success", "run": {"id": 9, "status": "failed"}},
        ]
    )
    monkeypatch.setattr(
        cli,
        "resolve_source_url",
        lambda source_url, source_type="auto": (_ for _ in ()).throw(
            cli.ApiError("Could not copy Chrome cookie database")
        ),
    )

    code = cli.main(
        ["schedule-run", "--preset", "kids-auto", "--json"],
        api=api,
        runtime=cli.NoopRuntime(),
    )

    assert code == 2
    assert '"Could not copy Chrome cookie database"' in capsys.readouterr().out
    assert api.calls[1] == (
        "POST",
        "/api/automation/runs",
        {"preset": "kids-auto", "sourceId": 4},
    )
    assert api.calls[2] == (
        "PATCH",
        "/api/automation/runs/9",
        {
            "status": "failed",
            "error": "Could not copy Chrome cookie database",
            "result": {
                "status": "error",
                "runId": 9,
                "sourceInputUrl": "https://www.youtube.com/@channel",
                "sourceInputType": "auto",
                "sourceUrl": None,
                "sourceVideoId": None,
                "generationJobId": None,
                "selectedClipId": None,
                "uploadJobId": None,
                "youtubeUrl": None,
                "qaStatus": None,
                "analyticsScheduleCreated": False,
                "error": "Could not copy Chrome cookie database",
            },
        },
    )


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
