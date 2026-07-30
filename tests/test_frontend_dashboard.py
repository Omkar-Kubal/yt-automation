from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INDEX = (ROOT / "Frontend" / "index.html").read_text(encoding="utf-8")
APP = (ROOT / "Frontend" / "app.js").read_text(encoding="utf-8")


def test_dashboard_has_three_application_views():
    assert 'data-view-target="dashboard"' in INDEX
    assert 'data-view-target="create"' in INDEX
    assert 'data-view-target="automation"' in INDEX
    assert 'id="dashboardView"' in INDEX
    assert 'id="createView"' in INDEX
    assert 'id="automationView"' in INDEX


def test_dashboard_exposes_clip_library_controls():
    for element_id in (
        "clipSearch",
        "statusFilter",
        "creatorFilter",
        "clipsTableBody",
        "clipPreviewModal",
        "clipEditForm",
    ):
        assert f'id="{element_id}"' in INDEX


def test_create_view_contains_required_pipeline_controls():
    for element_id in (
        "youtubeSourceUrl",
        "contentProfileSelect",
        "clipCount",
        "clipDuration",
        "candidatePoolSize",
        "renderCount",
        "durationMin",
        "durationMax",
        "faceFramingToggle",
        "captionsToggle",
        "originalAudioToggle",
        "useMusicToggle",
        "madeForKidsToggle",
        "autoUploadToggle",
    ):
        assert f'id="{element_id}"' in INDEX


def test_frontend_calls_clip_library_endpoints():
    assert 'apiRequest("/api/clips' in APP
    assert "/upload`" in APP
    assert 'method: "PATCH"' in APP
    assert 'method: "DELETE"' in APP


def test_dashboard_has_candidate_and_performance_tabs():
    for element_id in (
        "libraryCandidatesTab",
        "libraryPerformanceTab",
        "candidateLibraryPanel",
        "performancePanel",
        "analyticsOauthStatus",
        "analyticsConnectButton",
        "analyticsSyncButton",
        "recommendationsList",
    ):
        assert f'id="{element_id}"' in INDEX


def test_frontend_calls_analytics_and_recommendation_endpoints():
    assert 'apiRequest("/api/analytics/status"' in APP
    assert 'apiRequest("/api/analytics/summary"' in APP
    assert 'apiRequest("/api/optimization/recommendations"' in APP
    assert "/apply`" in APP


def test_job_stage_list_matches_optimized_pipeline():
    for label in ("Fetch", "Analyze", "AI Rank", "Render", "Caption QA", "Review", "Upload", "Measure"):
        assert f"<span>{label}</span>" in INDEX


def test_dashboard_exposes_run_quality_controls():
    for element_id in (
        "systemHealthPanel",
        "systemHealthChecks",
        "preflightPanel",
        "preflightChecks",
        "analyticsSnapshotState",
    ):
        assert f'id="{element_id}"' in INDEX


def test_frontend_calls_run_quality_endpoints_and_prefers_stage_payload():
    assert 'apiRequest("/api/system/health"' in APP
    assert 'apiRequest("/api/preflight/youtube"' in APP
    assert "event.payload" in APP
    assert "qaWarnings" in APP
    assert "snapshotStates" in APP


def test_dashboard_defaults_to_analysis_mode():
    assert 'id="analysisModeBanner"' in INDEX
    assert 'id="automationSourcesList"' in INDEX
    assert 'id="automationRunsList"' in INDEX
    assert "analysisModeEnabled" in APP
    assert 'data-clip-action="delete"' not in APP
    assert 'data-clip-action="reject"' not in APP
    assert 'data-clip-action="restore"' not in APP
    assert 'actionButton("rotate-cw", "Retry upload", "upload", clip.id)' in APP
    assert 'status === "failed"' in APP
