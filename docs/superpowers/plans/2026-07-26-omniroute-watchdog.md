# OmniRoute Watchdog Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Automatically recover the local OmniRoute service before YouTube repurpose processing without blocking jobs when recovery fails.

**Architecture:** Add a standalone watchdog that checks the OpenAI-compatible models endpoint, starts the OmniRoute CLI as a detached process, and returns a structured readiness result after bounded polling. Integrate it at the worker job boundary and preserve the current deterministic clipping fallback.

**Tech Stack:** Python 3.11+, requests, subprocess, pytest, Flask job events

## Global Constraints

- Never block a job indefinitely.
- Do not add an external dependency.
- Run the watchdog only for YouTube repurpose jobs.
- Preserve existing API payloads and deterministic fallback behavior.

---

### Task 1: OmniRoute Watchdog

**Files:**
- Create: `Backend/omniroute_watchdog.py`
- Create: `tests/test_omniroute_watchdog.py`

**Interfaces:**
- Produces: `OmniRouteStatus(ready: bool, state: str, message: str)`
- Produces: `ensure_omniroute_available() -> OmniRouteStatus`

- [ ] **Step 1: Write failing watchdog tests**

Cover a healthy endpoint, successful launch followed by health, launch timeout,
disabled autostart, and cooldown suppression using injected clock, sleep,
request, and process behavior.

- [ ] **Step 2: Verify the tests fail**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_omniroute_watchdog.py -q`

Expected: collection fails because `omniroute_watchdog` does not exist.

- [ ] **Step 3: Implement the watchdog**

Create the immutable result type, authenticated health request, detached
cross-platform process launch, bounded polling loop, and module-level cooldown.
Return warning results for every startup failure instead of raising.

- [ ] **Step 4: Verify watchdog tests pass**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_omniroute_watchdog.py -q`

Expected: all watchdog tests pass.

### Task 2: Worker Integration

**Files:**
- Modify: `Backend/worker.py`
- Modify: `tests/test_worker.py`

**Interfaces:**
- Consumes: `ensure_omniroute_available() -> OmniRouteStatus`

- [ ] **Step 1: Write failing worker tests**

Assert repurpose jobs call the watchdog, persist its status message, and still
run the repurpose pipeline when `ready` is false. Assert non-repurpose jobs do
not call it.

- [ ] **Step 2: Verify the worker tests fail**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_worker.py -q`

Expected: the watchdog call assertions fail.

- [ ] **Step 3: Add the worker preflight hook**

Invoke the watchdog after selecting `run_youtube_repurpose_pipeline`, log an
`info` event when ready and a `warning` event when unavailable, then continue
to the existing pipeline call in both cases.

- [ ] **Step 4: Verify worker tests pass**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_worker.py -q`

Expected: all worker tests pass.

### Task 3: Configuration and Runtime Verification

**Files:**
- Modify: `.env.example`
- Modify: `docs/configuration.md`
- Modify: `docs/troubleshooting.md`

**Interfaces:**
- Documents the six watchdog environment variables and non-blocking fallback.

- [ ] **Step 1: Add configuration defaults and operational documentation**

Document autostart controls, the hidden `--no-open` launch, timeout behavior,
and the warning shown when fallback clipping is used.

- [ ] **Step 2: Run regression checks**

Run:

```powershell
.\.venv\Scripts\python.exe -m compileall Backend
.\.venv\Scripts\python.exe -m pytest -q
```

Expected: compilation succeeds and the full suite passes.

- [ ] **Step 3: Restart the worker and verify readiness**

Restart `Backend/worker.py`, stop OmniRoute once, and exercise the watchdog
directly. Confirm it launches OmniRoute, reports `ready`, and keeps the worker
alive.
