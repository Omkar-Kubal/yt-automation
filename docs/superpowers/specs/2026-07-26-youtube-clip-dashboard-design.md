# YouTube Clip Dashboard Design

Date: 2026-07-26

## Goal

Turn MoneyPrinter's existing YouTube repurposing pipeline into a clickable,
operator-controlled application with:

1. A main dashboard that lists every generated clip.
2. A dedicated YouTube creation page with optional automatic public upload.
3. A reserved automation page for scheduled source discovery and processing in
   a later phase.

The first release supports one connected YouTube channel and keeps rendered MP4
files on the local filesystem. Postgres remains the source of truth for jobs,
clip metadata, and upload state.

## Navigation and Layout

Use a quiet application shell with a persistent left sidebar on desktop and a
compact navigation bar on mobile.

### Dashboard

The Dashboard is the default page. It contains:

- Summary counters for total clips, ready clips, uploaded clips, active jobs,
  and failed clips.
- Filters for status, source creator, and creation date.
- A searchable clip library ordered newest first.
- A responsive table on desktop and compact clip rows on mobile.
- A video preview drawer or modal.

Each clip displays:

- Thumbnail or video preview frame.
- Generated title and source creator.
- Duration, creation time, and source-video link.
- Processing/upload status.
- YouTube video link after upload.

Each clip supports:

- Preview.
- Edit title, description, tags, and audience setting.
- Download.
- Upload Public when the clip is ready.
- Retry upload when an upload failed.
- Delete after an explicit confirmation.

Deleting a clip removes its database record and local media file. A clip being
processed cannot be deleted until its job is cancelled or completed.

### Create Clips

The Create Clips page contains the existing YouTube workflow, separated into
clear groups:

- Source: YouTube video URL.
- Clip settings: clip count and target duration.
- Presentation: face framing, captions, original audio, and optional background
  music.
- Publishing: Made for Kids and Auto Upload Public.

Face framing, captions, and original audio default to enabled. Background music
defaults to disabled. Auto Upload defaults to disabled so generated clips first
enter the reviewable Ready state. Made for Kids defaults to enabled for the
initial kids-content workflow but remains an explicit operator setting.

Submitting creates one queued generation job. The page shows the current stage,
live persisted events, cancellation, and a link back to the resulting clips.
Refreshing the browser must not lose the active job state.

When Auto Upload is enabled, each successfully rendered clip is uploaded
independently. One failed upload must not discard other rendered clips or stop
remaining uploads.

### Automation

The Automation page is present but clearly marked as not active in the first
release. It reserves the future controls for:

- Source channels or playlists.
- Fetch schedule and lookback window.
- Per-run clip and upload limits.
- Reuse prevention.
- Default presentation and publishing settings.
- Last-run status, next-run time, and error history.

No scheduler or unattended channel fetching is included in this release.

## Data Model

Reuse the existing `Artifact` table as the persisted clip library. Every
rendered clip creates one artifact with `artifact_type = "youtube_clip"`.

The artifact metadata stores:

- `sourceUrl`, `sourceVideoId`, `sourceTitle`, and `sourceCreator`.
- `clipNumber`, `startSeconds`, `endSeconds`, and `durationSeconds`.
- `title`, `description`, `tags`, and `madeForKids`.
- `cropMethod`, subtitle status, and music status.
- `uploadStatus`: `not_requested`, `queued`, `uploading`, `uploaded`, or
  `failed`.
- `youtubeVideoId`, `youtubeUrl`, `uploadError`, and `uploadedAt`.
- A stable thumbnail URL served by the backend.

The MP4 remains at `temp/<sanitized-creator>/<job-id>/clip_<number>.mp4`.
Job-specific directories prevent later runs for the same creator from
overwriting earlier clips.

Database rows are created immediately after each clip renders, before upload is
attempted. This guarantees that a completed render remains available even if
metadata generation or YouTube upload fails.

## Backend Interfaces

### Existing Generation Endpoint

`POST /api/generate` continues to queue work and accepts:

```json
{
  "mode": "youtube_repurpose",
  "youtubeUrl": "https://www.youtube.com/watch?v=...",
  "clipCount": 3,
  "clipDuration": 30,
  "faceFraming": true,
  "captions": true,
  "useOriginalAudio": true,
  "useMusic": false,
  "madeForKids": true,
  "automateYoutubeUpload": false
}
```

The response remains backward compatible and returns `status`, `message`, and
`jobId`.

### Clip Library Endpoints

- `GET /api/clips` lists clips with pagination, search, status, creator, and
  date filters.
- `GET /api/clips/<artifact_id>` returns full clip metadata.
- `GET /api/clips/<artifact_id>/media` streams the MP4 with range support.
- `GET /api/clips/<artifact_id>/thumbnail` returns a generated preview image.
- `PATCH /api/clips/<artifact_id>` updates editable upload metadata.
- `POST /api/clips/<artifact_id>/upload` queues or performs one YouTube upload
  through the worker.
- `DELETE /api/clips/<artifact_id>` removes the record and file after path
  validation.

Responses follow the existing `{"status": "success|error", ...}` convention.
Media paths are never accepted from frontend payloads.

## Pipeline and Upload Behaviour

The worker preserves the current download, AI moment selection, clipping, face
framing, subtitle, music, and upload stages. It additionally:

1. Creates a job-specific output directory.
2. Emits structured stage events with clip numbers.
3. Persists an artifact for each rendered clip.
4. Generates and stores editable upload metadata.
5. Uploads only when Auto Upload is enabled.
6. Updates artifact upload state and YouTube identifiers after every attempt.

The YouTube uploader receives `madeForKids` and
`selfDeclaredMadeForKids` from the clip setting instead of hardcoding them.
Uploads requested by this workflow use `privacyStatus = "public"`.

Manual Upload Public uses the same uploader and metadata path as auto upload.
Repeated clicks are idempotent: an uploaded clip is not uploaded again unless a
future explicit re-upload feature is introduced.

## Error Handling

- Download, render, subtitle, metadata, and upload failures are distinguished in
  job events and artifact state.
- If AI moment selection fails, the current deterministic window fallback is
  retained and reported.
- If subtitle generation fails, the clip remains usable and records subtitles
  as failed.
- If upload credentials are missing or expired, the clip remains Ready or
  Upload Failed with a retry action.
- File serving and deletion resolve paths and reject anything outside the
  configured output root.
- Missing local files are reported as Missing File without deleting historical
  metadata automatically.

## Testing and Acceptance

Backend tests cover:

- Artifact creation for every rendered clip.
- Unique job-specific output directories.
- Clip listing, filtering, metadata editing, media access, and safe deletion.
- Upload-state transitions and idempotency.
- Independent handling of partial render and upload failures.
- Correct public and Made for Kids YouTube payloads.
- Existing job and generation API compatibility.

Frontend checks cover:

- Desktop and mobile navigation.
- Empty, loading, populated, and error states.
- Clip preview and metadata editing.
- Manual Upload Public and retry behaviour.
- Create-job progress recovery after refresh.
- Responsive text and controls without overlap.

Acceptance requires an end-to-end local run that:

1. Generates multiple clips from one YouTube URL.
2. Shows each clip on the Dashboard immediately after rendering.
3. Plays and downloads a stored clip.
4. Edits metadata and manually uploads one clip publicly.
5. Runs a second job with Auto Upload enabled.
6. Displays YouTube links and accurate upload status for successful uploads.

## Deferred Automation

The final automation phase will build on the persisted clip library and add
scheduled channel/playlist ingestion, duplicate-source detection, retry and
rate-limit policy, upload cadence, and run history. It is intentionally excluded
from the clickable dashboard release so the manual workflow can be validated
before unattended publishing is enabled.
