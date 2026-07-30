# YouTube Clip Dashboard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a persistent clip dashboard, a dedicated clickable YouTube creation workflow, and reliable manual or automatic public upload.

**Architecture:** Keep MP4 files under job-specific `temp/<creator>/<job-id>/` directories and persist each rendered clip as an existing SQLAlchemy `Artifact`. Add focused clip repository/service functions and Flask endpoints, then replace the single-form frontend with a responsive three-view application shell.

**Tech Stack:** Python 3.11, Flask, SQLAlchemy, Postgres/SQLite tests, yt-dlp, FFmpeg, vanilla HTML/CSS/JavaScript, pytest.

## Global Constraints

- Preserve the existing DB-backed job queue and `{"status": "success|error"}` API shape.
- Keep one connected YouTube account and public uploads for this release.
- Default face framing, captions, original audio, and Made for Kids to enabled.
- Default background music and Auto Upload Public to disabled.
- Do not overwrite clips from earlier runs for the same creator.
- Never accept filesystem paths from frontend clip actions.
- Do not add scheduled or unattended source fetching in this release.
- Preserve existing uncommitted repository work.

---

### Task 1: Persistent Clip Artifacts

**Files:**
- Modify: `Backend/repository.py`
- Modify: `Backend/youtube_repurpose.py`
- Modify: `Backend/worker.py`
- Test: `tests/test_repository.py`
- Test: `tests/test_youtube_repurpose.py`

**Interfaces:**
- Produces: `create_clip_artifact(session, job_id, path, metadata) -> Artifact`
- Produces: `list_clip_artifacts(session, *, search, status, creator, limit, offset) -> tuple[list[Artifact], int]`
- Produces: `get_clip_artifact(session, artifact_id) -> Optional[Artifact]`
- Produces: job-specific output path `temp/<creator>/<job-id>/clip_NNN.mp4`

- [ ] Write repository tests proving clip artifacts retain metadata and can be filtered by status, creator, and search.
- [ ] Run `uv run pytest tests/test_repository.py -v` and confirm the new tests fail.
- [ ] Add typed artifact repository helpers using SQLAlchemy expressions and stable newest-first ordering.
- [ ] Update the repurpose pipeline to receive `job_id` and an artifact persistence callback from the worker.
- [ ] Persist each clip immediately after rendering and before optional upload; use a job-specific output directory.
- [ ] Run `uv run pytest tests/test_repository.py tests/test_youtube_repurpose.py tests/test_worker.py -v`.

### Task 2: Upload State and Audience Metadata

**Files:**
- Modify: `Backend/youtube.py`
- Modify: `Backend/youtube_repurpose.py`
- Modify: `Backend/worker.py`
- Test: `tests/test_youtube_oauth.py`
- Test: `tests/test_youtube_repurpose.py`

**Interfaces:**
- Modify: `upload_video(..., made_for_kids: bool = False) -> dict`
- Produces artifact states: `not_requested`, `queued`, `uploading`, `uploaded`, `failed`
- Stores: `youtubeVideoId`, `youtubeUrl`, `uploadError`, `uploadedAt`

- [ ] Write tests for public visibility, both YouTube Made for Kids fields, successful artifact upload metadata, and failed upload preservation.
- [ ] Run the focused tests and verify the assertions fail against the hardcoded uploader.
- [ ] Pass `madeForKids` through generation payload, generated metadata, and `upload_video`.
- [ ] Update artifacts around every upload attempt without removing rendered media on failure.
- [ ] Ensure independently failed clip uploads do not stop later clips.
- [ ] Run `uv run pytest tests/test_youtube_oauth.py tests/test_youtube_repurpose.py -v`.

### Task 3: Clip Library API

**Files:**
- Create: `Backend/clip_library.py`
- Modify: `Backend/main.py`
- Test: `tests/test_api_clips.py`

**Interfaces:**
- `GET /api/clips?search=&status=&creator=&limit=50&offset=0`
- `GET /api/clips/<id>`
- `GET /api/clips/<id>/media`
- `GET /api/clips/<id>/thumbnail`
- `PATCH /api/clips/<id>` with `title`, `description`, `tags`, `madeForKids`
- `POST /api/clips/<id>/upload`
- `DELETE /api/clips/<id>`

- [ ] Write API tests for listing, filters, detail, editable-field validation, byte-range media responses, upload idempotency, and path-safe deletion.
- [ ] Run `uv run pytest tests/test_api_clips.py -v` and confirm endpoint-not-found failures.
- [ ] Implement serialization and safe path resolution under `TEMP_DIR`.
- [ ] Implement thumbnail generation through the configured FFmpeg binary with a deterministic cache path.
- [ ] Add Flask endpoints and queue manual upload as a dedicated `youtube_upload` job referencing only the artifact ID.
- [ ] Route `youtube_upload` jobs in the worker and update artifact states through the shared uploader.
- [ ] Run `uv run pytest tests/test_api_clips.py tests/test_api_jobs.py tests/test_worker.py -v`.

### Task 4: Three-View Dashboard

**Files:**
- Modify: `Frontend/index.html`
- Modify: `Frontend/app.js`

**Interfaces:**
- Views: `dashboard`, `create`, `automation`
- Consumes the Task 3 clip API and existing job/event APIs.

- [ ] Replace the centered form with a responsive application shell and icon-based navigation.
- [ ] Build Dashboard summary counts, filters, loading/empty/error states, and clip rows with Preview, Download, Edit, Upload, Retry, and Delete actions.
- [ ] Add a preview/metadata modal that updates only editable fields through `PATCH`.
- [ ] Move the existing generation form into Create Clips and add duration, face framing, captions, original audio, music, Made for Kids, and Auto Upload Public controls.
- [ ] Preserve live logs, cancellation, job polling, local preferences, and refresh recovery via the active job ID in localStorage.
- [ ] Add the reserved Automation view with inactive source, schedule, limit, and run-health controls.
- [ ] Run a browser syntax/load check and inspect desktop and mobile layouts for overflow and overlap.

### Task 5: Integration Verification and Documentation

**Files:**
- Modify: `docs/architecture.md`
- Modify: `docs/quickstart.md`
- Modify: `docs/configuration.md`

**Interfaces:**
- Documents the clip lifecycle, endpoints, output layout, OAuth requirement, and current automation boundary.

- [ ] Add documentation for dashboard startup, generation settings, manual upload, Auto Upload Public, Made for Kids, and clip storage.
- [ ] Run `uv run python -m compileall Backend`.
- [ ] Run `uv run pytest`.
- [ ] Start backend, worker, and frontend; verify `GET /api/clips` and `GET /api/models`.
- [ ] Use browser screenshots at desktop and mobile widths to verify all three views, clip preview, and controls.
- [ ] Run one local generation without upload and confirm the artifact appears and streams.
- [ ] Run or reuse a small clip for one manual public upload only when valid OAuth and a suitable test source are available.
