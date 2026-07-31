# Durable Channel Automation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make a YouTube channel URL enough for scheduled automation to choose a viable trending source video, survive interrupted scheduler processes, and continue completed generation into upload.

**Architecture:** Keep orchestration in `Backend/cli.py`, because the current Codex cron invokes `schedule-run` there. Add resumable run helpers that patch durable run progress immediately after generation/upload jobs are created. Add channel candidate metadata extraction in `Backend/source_download.py` and rank candidates before preflight.

**Tech Stack:** Python 3.11+, Flask API, SQLAlchemy-backed job queue, yt-dlp, pytest.

## Global Constraints

- Keep API response shapes compatible with existing `{"status": "success|error", ...}` payloads.
- Use existing backend worker jobs for generation and upload.
- Do not add new frameworks or external services.
- Use TDD: add failing tests before production code changes.

---

### Task 1: Channel Candidate Ranking

**Files:**
- Modify: `Backend/source_download.py`
- Modify: `Backend/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Produces: `rank_channel_candidates(candidates: list[dict]) -> list[dict]`
- Produces: `resolve_source_url(..., candidate_lister: Optional[Callable] = None) -> dict`

- [ ] Add a failing test proving a channel source tries a higher-view viable candidate before a lower-view latest candidate.
- [ ] Run the single test and confirm it fails because ranking is missing.
- [ ] Add candidate metadata extraction and ranking by view count, recency, duration suitability, and original order.
- [ ] Run the single test and confirm it passes.

### Task 2: Durable Run Progress

**Files:**
- Modify: `Backend/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Produces: `run_once(..., progress_callback: Optional[Callable[[dict], None]] = None) -> tuple[int, dict]`

- [ ] Add a failing test proving `schedule-run` patches `status=running`, `sourceVideoId`, and `generationJobId` immediately after `/api/generate`.
- [ ] Run the single test and confirm it fails because the patch currently happens only at the end.
- [ ] Add progress callback patching after generation job creation and upload job creation.
- [ ] Run the single test and confirm it passes.

### Task 3: Resume Incomplete Runs

**Files:**
- Modify: `Backend/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Produces: `resume_incomplete_run(api: object, run: dict) -> Optional[tuple[int, dict]]`

- [ ] Add a failing test proving a queued/running run with completed generation and QA-passed clips queues upload instead of creating a new run.
- [ ] Run the single test and confirm it fails because resume is missing.
- [ ] Add lookup of recent incomplete runs before new source selection.
- [ ] Add resume logic for completed generation, clip selection, upload job creation, upload wait, and final durable patch.
- [ ] Run the single test and confirm it passes.

### Task 4: Stale Source Recovery

**Files:**
- Modify: `Backend/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `resume_incomplete_run(api, run)`

- [ ] Add a failing test proving a source marked `running` is still considered when it has an incomplete run that can be resumed.
- [ ] Run the single test and confirm it fails because running sources are skipped.
- [ ] Fetch recent runs before filtering sources and prefer resumable runs.
- [ ] Run the single test and confirm it passes.

### Task 5: Verification

**Files:**
- Test: `tests/test_cli.py`
- Test: `tests/test_youtube_download.py`
- Test: `tests/test_youtube_preflight.py`

- [ ] Run focused tests: `.\.venv\Scripts\python.exe -m pytest tests\test_cli.py tests\test_youtube_download.py tests\test_youtube_preflight.py`
- [ ] Run backend compile check: `.\.venv\Scripts\python.exe -m compileall Backend`
- [ ] Report exact results and any remaining runtime reconciliation needed.
