# Architecture

MoneyPrinter now uses a database-backed queue architecture designed for reliability, restart safety, and future scaling.

## Overview

- `CLI` is the primary control surface for Codex remote scheduling.
- `Frontend` is an analysis dashboard for health, clips, QA, logs, and analytics.
- `API (Flask)` validates input and enqueues jobs in Postgres.
- `Worker` claims queued jobs and runs the generation pipeline.
- `Postgres` is the source of truth for job state, progress events, and artifacts.

```mermaid
flowchart LR
    C[Codex Remote\nscheduled CLI command] --> CLI[Backend/cli.py]
    CLI -->|health / preflight / generate / upload| A[API\nBackend/main.py]
    U[User] --> F[Frontend\nanalysis dashboard]
    F -->|POST /api/generate| A[API\nBackend/main.py]
    F -->|GET /api/jobs/:id| A
    F -->|GET /api/jobs/:id/events| A
    F -->|POST /api/jobs/:id/cancel| A

    A -->|insert job| DB[(Postgres)]
    A -->|read status/events| DB

    W[Worker\nBackend/worker.py] -->|claim queued job| DB
    W -->|write logs/events| DB
    W -->|update final state| DB
    W --> P[Pipeline\nBackend/pipeline.py]
    P --> FS[(temp/subtitles/output files)]
```

## Runtime Services (Docker)

```mermaid
flowchart TB
    subgraph Compose
      FE[frontend]
      API[backend]
      WK[worker]
      PG[(postgres)]
    end

    FE --> API
    API --> PG
    WK --> PG
    WK --> API
```

## Generation Lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running: worker claims job
    queued --> cancelled: cancel before claim
    running --> completed: success
    running --> failed: unrecoverable error
    running --> cancelled: cancellation requested
    completed --> [*]
    failed --> [*]
    cancelled --> [*]
```

## API + Worker Sequence

```mermaid
sequenceDiagram
    participant UI as Frontend
    participant API as Flask API
    participant DB as Postgres
    participant WK as Worker
    participant PL as Pipeline

    UI->>API: POST /api/generate
    API->>DB: INSERT generation_jobs(status=queued)
    API-->>UI: { status: success, jobId }

    loop Polling
      UI->>API: GET /api/jobs/:id
      API->>DB: SELECT job
      API-->>UI: job state
      UI->>API: GET /api/jobs/:id/events?after=n
      API->>DB: SELECT events > n
      API-->>UI: event list
    end

    WK->>DB: claim queued job
    WK->>DB: UPDATE status=running + INSERT event
    WK->>PL: run generation pipeline
    PL-->>WK: result path OR error
    WK->>DB: UPDATE status + INSERT terminal event

    UI->>API: POST /api/jobs/:id/cancel
    API->>DB: set cancel_requested=true
    WK->>DB: observes cancel and marks cancelled
```

## Data Model (Current Core)

```mermaid
erDiagram
    projects ||--o{ generation_jobs : contains
    generation_jobs ||--o{ generation_events : has
    generation_jobs ||--o{ scripts : produces
    generation_jobs ||--o{ artifacts : produces

    projects {
      int id PK
      string name
      datetime created_at
    }

    generation_jobs {
      string id PK
      int project_id FK
      string status
      json payload
      boolean cancel_requested
      int attempt_count
      int max_attempts
      string result_path
      text error_message
      datetime created_at
      datetime started_at
      datetime completed_at
      datetime updated_at
    }

    generation_events {
      int id PK
      string job_id FK
      string event_type
      string level
      text message
      json payload
      datetime created_at
    }

    scripts {
      int id PK
      string job_id FK
      string model_name
      text content
      datetime created_at
    }

    artifacts {
      int id PK
      string job_id FK
      string artifact_type
      string path
      json metadata_json
      datetime created_at
    }
```

## Clip Library

YouTube repurpose jobs create one `youtube_clip` artifact per rendered file.
The MP4 is written to `temp/<creator>/<job-id>/`, while `metadata_json` stores
source information, editable upload metadata, processing choices, and upload
state.

The dashboard consumes:

- `GET /api/clips` for searchable clip inventory and summary counts.
- `GET /api/clips/:id/media` and `/thumbnail` for preview assets.
- `PATCH /api/clips/:id` for title, description, tags, and audience.
- `POST /api/clips/:id/upload` for a DB-backed manual upload job.
- `DELETE /api/clips/:id` for validated local deletion.

In analysis mode, the dashboard hides normal creation, editing, deletion,
reject/restore, and manual approval controls. The CLI owns operation. The
dashboard keeps preview, download, YouTube links, QA status, analytics state,
OAuth connect, analytics sync, and failed-upload retry.

## CLI Automation

`Backend/cli.py` is the Codex-compatible operator. It can self-start the local
API and worker, then run health checks, YouTube preflight, generation, candidate
selection, upload, and analytics-schedule confirmation.

`schedule-run --preset kids-auto` reads `automation_sources`, creates an
`automation_runs` row, blocks duplicate source video IDs, generates Kids
candidates, uploads the single best QA-passing clip, and records the final
YouTube URL. Codex remote owns the recurring cadence; MoneyPrinter stores source
queue and run history.

Manual and automatic uploads use the same public YouTube uploader and state
transitions: `not_requested`, `queued`, `uploading`, `uploaded`, or `failed`.
An upload failure preserves the rendered artifact for retry.

## Kids Candidate And Learning Pipeline

Kids jobs move through Analyze, Rank, Render, Review, Upload, and Measure.
Source-level signals and caption timings are extracted once. Eight candidate
windows are deduplicated and hybrid-ranked; four diverse candidates receive
one final 1080x1920 encode and begin as `review_pending`.

Public upload atomically marks an approved candidate and schedules relational
analytics snapshots at 24, 72, and 168 hours. The worker processes those
snapshots only when no generation/upload job is waiting. Failed analytics calls
retry with backoff and cannot change the upload or render state.

`optimization_profiles` stores versioned Kids settings,
`clip_analytics_snapshots` stores equal-age time-series measurements, and
`optimization_recommendations` stores reviewable tuning proposals. Applying a
proposal activates a new profile version while retaining previous versions for
rollback.

## Current Guarantees

- API is fast and non-blocking for generation requests.
- Job state and logs survive API/worker restarts.
- Cancellation is job-scoped (`cancel_requested`) and checked during processing.
- Frontend can recover progress after refresh by polling persisted events.
- Codex remote can operate the pipeline through CLI commands that return JSON
  and stable exit codes.

## Planned Next Hardening

- Add migration tool (Alembic) for schema versioning.
- Add retries/backoff with `next_retry_at` and dead-letter semantics.
- Add artifact metadata population and checksum tracking.
- Add worker concurrency controls and queue metrics endpoints.
