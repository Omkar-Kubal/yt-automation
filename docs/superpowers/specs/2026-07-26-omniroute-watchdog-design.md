# OmniRoute Watchdog Design

## Goal

Keep YouTube repurpose jobs moving while automatically restoring OmniRoute when
the local API is unavailable.

## Behavior

- The worker checks OmniRoute immediately before each YouTube repurpose job.
- A healthy `/v1/models` response allows the job to continue with AI selection.
- When unhealthy, the worker starts `omniroute --no-open` as a detached,
  background process and waits for a bounded startup period.
- When startup succeeds, processing continues with AI selection.
- When startup fails or times out, processing continues with the existing
  deterministic clip-window fallback.
- The job event stream states whether OmniRoute was ready, recovered, or
  unavailable. The worker never leaves a job blocked indefinitely.
- A cooldown prevents repeated process launches when several jobs arrive while
  OmniRoute remains unavailable.

## Architecture

`Backend/omniroute_watchdog.py` owns health checks, process startup, timeout
polling, and cooldown state. It exposes one function returning a structured
result and does not depend on the job database.

`Backend/worker.py` calls the watchdog only for YouTube repurpose jobs and maps
the result to persisted job events. Existing AI-call fallback behavior remains
the final protection if OmniRoute fails after the preflight check.

## Configuration

- `OMNIROUTE_AUTOSTART=true`
- `OMNIROUTE_COMMAND=omniroute`
- `OMNIROUTE_STARTUP_TIMEOUT=60`
- `OMNIROUTE_HEALTH_TIMEOUT=3`
- `OMNIROUTE_STARTUP_POLL_SECONDS=1`
- `OMNIROUTE_RESTART_COOLDOWN=60`

The health URL derives from `OMNIROUTE_BASE_URL` and uses
`OMNIROUTE_API_KEY` when configured.

## Error Handling

Missing commands, launch errors, HTTP errors, and startup timeouts become
warning results rather than worker exceptions. Disabling autostart performs a
health check but never launches a process. Topic-generation and manual-upload
jobs do not invoke the watchdog.

## Verification

Tests cover an already healthy gateway, successful recovery, timeout,
cooldown, disabled autostart, and worker continuation when recovery fails.
Backend compilation and the complete pytest suite provide regression coverage.
