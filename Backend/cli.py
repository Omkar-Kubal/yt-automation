import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional

import requests
from dotenv import load_dotenv

from source_download import (
    is_supported_youtube_channel_url,
    list_channel_video_candidates as _list_channel_video_candidates,
    list_channel_video_urls,
)
from utils import ENV_FILE


PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUNTIME_DIR = PROJECT_ROOT / "temp" / ".runtime"
DEFAULT_API_BASE = "http://localhost:8080"

EXIT_OK = 0
EXIT_PREFLIGHT = 2
EXIT_GENERATION = 3
EXIT_NO_CLIP = 4
EXIT_UPLOAD = 5

KIDS_AUTO_PAYLOAD = {
    "mode": "youtube_repurpose",
    "contentProfile": "kids",
    "candidatePoolSize": 8,
    "renderCount": 4,
    "durationMin": 20,
    "durationMax": 45,
    "captions": True,
    "faceFraming": True,
    "useOriginalAudio": True,
    "useMusic": False,
    "madeForKids": True,
    "automateYoutubeUpload": False,
}

FATAL_WARNING_MARKERS = (
    "missing",
    "no audio",
    "not 1080x1920",
    "black frame",
    "outside",
)

_ORIGINAL_LIST_CHANNEL_VIDEO_URLS = list_channel_video_urls


class ApiError(RuntimeError):
    pass


class ApiClient:
    def __init__(self, base_url: str = DEFAULT_API_BASE):
        self.base_url = base_url.rstrip("/")

    def request(self, method: str, path: str, payload: Optional[dict] = None) -> dict:
        url = f"{self.base_url}{path}"
        try:
            response = requests.request(
                method,
                url,
                json=payload,
                headers={"Accept": "application/json"},
                timeout=30,
            )
        except Exception as err:
            raise ApiError(str(err)) from err

        try:
            body = response.json()
        except ValueError as err:
            raise ApiError(f"{method} {path} returned non-JSON HTTP {response.status_code}") from err
        if not response.ok:
            raise ApiError(str(body.get("message") or f"HTTP {response.status_code}"))
        return body


class NoopRuntime:
    def ensure(self, _api: object) -> None:
        return None


class LocalRuntime:
    def __init__(self, timeout_seconds: int = 45):
        self.timeout_seconds = timeout_seconds

    def ensure(self, api: ApiClient) -> None:
        health = self._get_health(api)
        if health is None:
            self._start_service(
                "backend",
                [self._python(), "Backend\\main.py"],
            )
            health = self._wait_for_health(api)
        worker = ((health or {}).get("health") or {}).get("checks", {}).get("worker", {})
        if worker.get("status") != "ok":
            self._start_service(
                "worker",
                [self._python(), "Backend\\worker.py"],
            )
            self._wait_for_worker(api)

    def _python(self) -> str:
        venv_python = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
        return str(venv_python) if venv_python.exists() else sys.executable

    def _get_health(self, api: ApiClient) -> Optional[dict]:
        try:
            return api.request("GET", "/api/system/health")
        except Exception:
            return None

    def _wait_for_health(self, api: ApiClient) -> dict:
        deadline = time.time() + self.timeout_seconds
        while time.time() < deadline:
            health = self._get_health(api)
            if health:
                return health
            time.sleep(1)
        raise ApiError("Backend did not become healthy in time.")

    def _wait_for_worker(self, api: ApiClient) -> None:
        deadline = time.time() + self.timeout_seconds
        while time.time() < deadline:
            health = self._get_health(api)
            worker = ((health or {}).get("health") or {}).get("checks", {}).get("worker", {})
            if worker.get("status") == "ok":
                return
            time.sleep(1)
        raise ApiError("Worker heartbeat did not become healthy in time.")

    def _start_service(self, name: str, command: list[str]) -> None:
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        log_path = RUNTIME_DIR / f"{name}.log"
        pid_path = RUNTIME_DIR / f"{name}.pid"
        log_handle = log_path.open("a", encoding="utf-8")
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        process = subprocess.Popen(
            command,
            cwd=PROJECT_ROOT,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        pid_path.write_text(str(process.pid), encoding="utf-8")


def write_output(payload: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=False))
    else:
        print(payload.get("message") or payload.get("status") or payload)


def add_source_url_group(parser: argparse.ArgumentParser, *, required: bool = True) -> None:
    group = parser.add_mutually_exclusive_group(required=required)
    group.add_argument("--url", dest="url", help="YouTube video or channel URL; channel URLs resolve to latest video.")
    group.add_argument("--video-url", dest="video_url", help="Specific YouTube video URL.")
    group.add_argument("--channel-url", dest="channel_url", help="YouTube channel URL; resolves to latest video at runtime.")


def source_input_from_args(args: argparse.Namespace) -> tuple[str, str]:
    if getattr(args, "video_url", None):
        return args.video_url, "video"
    if getattr(args, "channel_url", None):
        return args.channel_url, "channel"
    return args.url, "auto"


def _candidate_url(candidate: object) -> Optional[str]:
    if isinstance(candidate, str):
        return candidate
    if isinstance(candidate, dict):
        value = candidate.get("url") or candidate.get("webpage_url")
        if isinstance(value, str) and value.strip():
            return value.strip()
        video_id = candidate.get("id")
        if video_id:
            return f"https://www.youtube.com/watch?v={video_id}"
    return None


def _candidate_int(candidate: dict, *keys: str) -> int:
    for key in keys:
        value = candidate.get(key)
        if value in (None, ""):
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return 0


def _duration_suitability(candidate: dict) -> int:
    duration = _candidate_int(candidate, "duration", "durationSeconds")
    if duration <= 0:
        return 1
    if 60 <= duration <= 1800:
        return 2
    if 20 <= duration <= 3600:
        return 1
    return 0


def list_channel_video_candidates(channel_url: str, limit: int = 10) -> list[dict]:
    if list_channel_video_urls is not _ORIGINAL_LIST_CHANNEL_VIDEO_URLS:
        return [
            {"url": url, "rankIndex": index}
            for index, url in enumerate(list_channel_video_urls(channel_url, limit=limit))
        ]
    return _list_channel_video_candidates(channel_url, limit=limit)


def rank_channel_candidates(candidates: list[dict]) -> list[dict]:
    normalized = []
    for index, candidate in enumerate(candidates):
        if isinstance(candidate, str):
            candidate = {"url": candidate}
        if not isinstance(candidate, dict):
            continue
        url = _candidate_url(candidate)
        if not url:
            continue
        item = dict(candidate)
        item["url"] = url
        item.setdefault("rankIndex", index)
        normalized.append(item)
    return sorted(
        normalized,
        key=lambda candidate: (
            _duration_suitability(candidate),
            _candidate_int(candidate, "viewCount", "view_count", "views"),
            _candidate_int(candidate, "uploadDate", "upload_date"),
            -_candidate_int(candidate, "rankIndex"),
        ),
        reverse=True,
    )


def resolve_source_url(source_url: str, source_type: str = "auto") -> dict:
    input_url = str(source_url or "").strip()
    if not input_url:
        raise ApiError("A YouTube URL is required.")
    if source_type == "channel" or (
        source_type == "auto" and is_supported_youtube_channel_url(input_url)
    ):
        try:
            candidates = rank_channel_candidates(
                list_channel_video_candidates(input_url, limit=10)
            )
        except Exception as err:
            raise ApiError(str(err)) from err
        video_urls = [candidate["url"] for candidate in candidates if candidate.get("url")]
        if not video_urls:
            raise ApiError("No videos found for this YouTube channel.")
        return {
            "inputUrl": input_url,
            "inputType": "channel",
            "resolvedVideoUrl": video_urls[0],
            "candidateVideoUrls": video_urls,
        }
    return {
        "inputUrl": input_url,
        "inputType": "video",
        "resolvedVideoUrl": input_url,
        "candidateVideoUrls": [input_url],
    }


def wait_for_job(api: object, job_id: str, *, timeout_seconds: int = 3600) -> dict:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        result = api.request("GET", f"/api/jobs/{job_id}")
        job = result.get("job") or {}
        if job.get("state") in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(2)
    raise ApiError(f"Job {job_id} did not finish in time.")


def _warning_is_nonfatal(warning: str) -> bool:
    text = str(warning or "").lower()
    return not any(marker in text for marker in FATAL_WARNING_MARKERS)


def _clip_is_uploadable(clip: dict) -> bool:
    if clip.get("uploadStatus", "not_requested") != "not_requested":
        return False
    if clip.get("reviewStatus") == "rejected":
        return False
    if not clip.get("mediaUrl"):
        return False
    if clip.get("qaStatus") == "passed":
        return True
    if clip.get("qaStatus") == "warning":
        return all(_warning_is_nonfatal(warning) for warning in clip.get("qaWarnings") or [])
    return False


def select_upload_candidate(clips: list[dict]) -> Optional[dict]:
    uploadable = [clip for clip in clips if _clip_is_uploadable(clip)]
    passed = [clip for clip in uploadable if clip.get("qaStatus") == "passed"]
    candidates = passed or uploadable
    if not candidates:
        return None
    return sorted(
        candidates,
        key=lambda clip: (
            -float(clip.get("qualityScore") or 0),
            int(clip.get("clipNumber") or 999999),
        ),
    )[0]


def preflight(api: object, url: str, *, as_json: bool, source_type: str = "auto") -> int:
    resolution = resolve_source_url(url, source_type)
    result = preflight_resolution(
        api,
        resolution,
        profile="kids",
        captions=True,
        use_music=False,
        made_for_kids=True,
    )
    write_output(result, as_json)
    return EXIT_OK if (result.get("preflight") or {}).get("ready") else EXIT_PREFLIGHT


def request_youtube_preflight(
    api: object,
    youtube_url: str,
    *,
    profile: str,
    captions: bool,
    use_music: bool,
    made_for_kids: bool,
) -> dict:
    return api.request(
        "POST",
        "/api/preflight/youtube",
        {
            "youtubeUrl": youtube_url,
            "contentProfile": profile,
            "captions": captions,
            "useMusic": use_music,
            "madeForKids": made_for_kids,
        },
    )


def preflight_resolution(
    api: object,
    resolution: dict,
    *,
    profile: str,
    captions: bool,
    use_music: bool,
    made_for_kids: bool,
    excluded_source_video_ids: Optional[set[str]] = None,
) -> dict:
    candidates = list(resolution.get("candidateVideoUrls") or [])
    if not candidates:
        candidates = [resolution["resolvedVideoUrl"]]
    excluded = {str(value) for value in (excluded_source_video_ids or set()) if value}
    last_result = None
    for candidate_url in candidates:
        result = request_youtube_preflight(
            api,
            candidate_url,
            profile=profile,
            captions=captions,
            use_music=use_music,
            made_for_kids=made_for_kids,
        )
        result.update(
            {
                "inputUrl": resolution["inputUrl"],
                "inputType": resolution["inputType"],
                "resolvedVideoUrl": candidate_url,
            }
        )
        last_result = result
        preflight_state = result.get("preflight") or {}
        source_video_id = (preflight_state.get("source") or {}).get("sourceVideoId")
        if preflight_state.get("ready") and source_video_id in excluded:
            continue
        if preflight_state.get("ready") or "source_available" not in (
            preflight_state.get("blockers") or []
        ):
            return result
    return last_result or {**resolution, "status": "error", "error": "No videos found."}


def run_once(
    api: object,
    *,
    url: str,
    profile: str = "kids",
    auto_upload: bool = True,
    upload_limit: int = 1,
    wait: bool = True,
    as_json: bool = True,
    run_id: Optional[int] = None,
    preflight_result: Optional[dict] = None,
    source_type: str = "auto",
    progress_callback: Optional[Callable[[dict], None]] = None,
) -> tuple[int, dict]:
    resolution = resolve_source_url(url, source_type)
    result = {
        "status": "running",
        "runId": run_id,
        "sourceInputUrl": resolution["inputUrl"],
        "sourceInputType": resolution["inputType"],
        "sourceUrl": resolution["resolvedVideoUrl"],
        "sourceVideoId": None,
        "generationJobId": None,
        "selectedClipId": None,
        "uploadJobId": None,
        "youtubeUrl": None,
        "qaStatus": None,
        "analyticsScheduleCreated": False,
        "error": None,
    }

    preflight_payload = preflight_result or preflight_resolution(
        api,
        resolution,
        profile=profile,
        captions=True,
        use_music=False,
        made_for_kids=True,
    )
    selected_source_url = preflight_payload.get("resolvedVideoUrl") or resolution[
        "resolvedVideoUrl"
    ]
    result["sourceUrl"] = selected_source_url
    preflight_state = preflight_payload.get("preflight") or {}
    result["sourceVideoId"] = (preflight_state.get("source") or {}).get("sourceVideoId")
    if not preflight_state.get("ready"):
        result.update({"status": "error", "error": "preflight blocked"})
        return EXIT_PREFLIGHT, result

    generate_payload = {
        **KIDS_AUTO_PAYLOAD,
        "youtubeUrl": selected_source_url,
        "contentProfile": profile,
    }
    generated = api.request("POST", "/api/generate", generate_payload)
    generation_job_id = generated.get("jobId")
    result["generationJobId"] = generation_job_id
    if progress_callback:
        progress_callback(dict(result))
    generation_job = wait_for_job(api, generation_job_id) if wait else {"state": "queued"}
    if generation_job.get("state") != "completed":
        result.update(
            {
                "status": "error",
                "error": generation_job.get("errorMessage") or "generation failed",
            }
        )
        return EXIT_GENERATION, result

    clips_response = api.request("GET", f"/api/jobs/{generation_job_id}/clips")
    candidate = select_upload_candidate(clips_response.get("clips") or [])
    if not candidate:
        result.update({"status": "error", "error": "no uploadable QA-passing clip"})
        return EXIT_NO_CLIP, result
    result["selectedClipId"] = candidate.get("id")
    result["qaStatus"] = candidate.get("qaStatus")

    if not auto_upload or int(upload_limit) < 1:
        result.update({"status": "success"})
        return EXIT_OK, result

    upload_response = api.request("POST", f"/api/clips/{candidate['id']}/upload")
    upload_job_id = upload_response.get("jobId")
    result["uploadJobId"] = upload_job_id
    if progress_callback:
        progress_callback(dict(result))
    upload_job = wait_for_job(api, upload_job_id) if wait else {"state": "queued"}
    if upload_job.get("state") != "completed":
        result.update(
            {
                "status": "error",
                "error": upload_job.get("errorMessage") or "upload failed",
            }
        )
        return EXIT_UPLOAD, result

    clip_response = api.request("GET", f"/api/clips/{candidate['id']}")
    uploaded_clip = clip_response.get("clip") or {}
    result.update(
        {
            "youtubeUrl": uploaded_clip.get("youtubeUrl"),
            "qaStatus": uploaded_clip.get("qaStatus") or result["qaStatus"],
            "analyticsScheduleCreated": bool(uploaded_clip.get("analyticsScheduleCreated")),
        }
    )
    if (
        uploaded_clip.get("uploadStatus") != "uploaded"
        or not uploaded_clip.get("youtubeUrl")
        or not uploaded_clip.get("analyticsScheduleCreated")
    ):
        result.update({"status": "error", "error": "upload confirmation incomplete"})
        return EXIT_UPLOAD, result

    result.update({"status": "success", "error": None})
    return EXIT_OK, result


def _patch_run(api: object, run_id: int, payload: dict) -> None:
    api.request("PATCH", f"/api/automation/runs/{run_id}", payload)


def _progress_patch_payload(progress: dict) -> dict:
    payload = {"status": "running", "result": dict(progress)}
    for source_key, target_key in (
        ("sourceVideoId", "sourceVideoId"),
        ("generationJobId", "generationJobId"),
        ("selectedClipId", "selectedClipId"),
        ("uploadJobId", "uploadJobId"),
    ):
        value = progress.get(source_key)
        if value is not None:
            payload[target_key] = value
    return payload


def _patch_run_progress(api: object, run_id: Optional[int], progress: dict) -> None:
    if run_id:
        _patch_run(api, run_id, _progress_patch_payload(progress))


def _result_from_run(run: dict) -> dict:
    stored = dict(run.get("result") or {})
    run_id = run.get("id") or stored.get("runId")
    source_url = run.get("sourceUrl") or stored.get("sourceInputUrl")
    result = {
        "status": stored.get("status") or run.get("status") or "running",
        "runId": run_id,
        "sourceInputUrl": stored.get("sourceInputUrl") or source_url,
        "sourceInputType": stored.get("sourceInputType") or "auto",
        "sourceUrl": stored.get("sourceUrl") or source_url,
        "sourceVideoId": run.get("sourceVideoId") or stored.get("sourceVideoId"),
        "generationJobId": run.get("generationJobId") or stored.get("generationJobId"),
        "selectedClipId": run.get("selectedClipId") or stored.get("selectedClipId"),
        "uploadJobId": run.get("uploadJobId") or stored.get("uploadJobId"),
        "youtubeUrl": run.get("youtubeUrl") or stored.get("youtubeUrl"),
        "qaStatus": stored.get("qaStatus"),
        "analyticsScheduleCreated": bool(stored.get("analyticsScheduleCreated")),
        "error": run.get("error") or stored.get("error"),
    }
    return result


def _finalize_upload_result(
    api: object,
    *,
    result: dict,
    selected_clip_id: int,
) -> tuple[int, dict]:
    clip_response = api.request("GET", f"/api/clips/{selected_clip_id}")
    uploaded_clip = clip_response.get("clip") or {}
    result.update(
        {
            "youtubeUrl": uploaded_clip.get("youtubeUrl"),
            "qaStatus": uploaded_clip.get("qaStatus") or result.get("qaStatus"),
            "analyticsScheduleCreated": bool(
                uploaded_clip.get("analyticsScheduleCreated")
            ),
        }
    )
    if (
        uploaded_clip.get("uploadStatus") != "uploaded"
        or not uploaded_clip.get("youtubeUrl")
        or not uploaded_clip.get("analyticsScheduleCreated")
    ):
        result.update({"status": "error", "error": "upload confirmation incomplete"})
        return EXIT_UPLOAD, result
    result.update({"status": "success", "error": None})
    return EXIT_OK, result


def _queue_upload_for_generation(
    api: object,
    *,
    result: dict,
    generation_job_id: str,
    run_id: Optional[int],
) -> tuple[int, dict]:
    clips_response = api.request("GET", f"/api/jobs/{generation_job_id}/clips")
    candidate = select_upload_candidate(clips_response.get("clips") or [])
    if not candidate:
        result.update({"status": "error", "error": "no uploadable QA-passing clip"})
        return EXIT_NO_CLIP, result
    result["selectedClipId"] = candidate.get("id")
    result["qaStatus"] = candidate.get("qaStatus")

    upload_response = api.request("POST", f"/api/clips/{candidate['id']}/upload")
    upload_job_id = upload_response.get("jobId")
    result["uploadJobId"] = upload_job_id
    _patch_run_progress(api, run_id, result)

    upload_job = wait_for_job(api, upload_job_id)
    if upload_job.get("state") != "completed":
        result.update(
            {
                "status": "error",
                "error": upload_job.get("errorMessage") or "upload failed",
            }
        )
        return EXIT_UPLOAD, result
    return _finalize_upload_result(api, result=result, selected_clip_id=candidate["id"])


def resume_incomplete_run(api: object, run: dict) -> Optional[tuple[int, dict]]:
    if run.get("status") not in {"queued", "running"}:
        return None
    result = _result_from_run(run)
    run_id = result.get("runId")
    generation_job_id = result.get("generationJobId")
    upload_job_id = result.get("uploadJobId")
    selected_clip_id = result.get("selectedClipId")

    if upload_job_id and selected_clip_id:
        upload_job = wait_for_job(api, upload_job_id)
        if upload_job.get("state") != "completed":
            result.update(
                {
                    "status": "error",
                    "error": upload_job.get("errorMessage") or "upload failed",
                }
            )
            return EXIT_UPLOAD, result
        return _finalize_upload_result(
            api,
            result=result,
            selected_clip_id=int(selected_clip_id),
        )

    if not generation_job_id:
        return None
    generation_job = wait_for_job(api, generation_job_id)
    if generation_job.get("state") != "completed":
        result.update(
            {
                "status": "error",
                "error": generation_job.get("errorMessage") or "generation failed",
            }
        )
        return EXIT_GENERATION, result
    return _queue_upload_for_generation(
        api,
        result=result,
        generation_job_id=generation_job_id,
        run_id=run_id,
    )


def _find_resumable_run(sources: list[dict], runs: list[dict]) -> Optional[dict]:
    source_ids = {source.get("id") for source in sources}
    source_urls = {source.get("sourceUrl") for source in sources if source.get("sourceUrl")}
    for run in runs:
        if run.get("status") not in {"queued", "running"}:
            continue
        if not (run.get("generationJobId") or run.get("uploadJobId")):
            continue
        if run.get("sourceId") in source_ids or run.get("sourceUrl") in source_urls:
            return run
    return None


def _source_matches_run(source: dict, run: dict) -> bool:
    return (
        run.get("sourceId") == source.get("id")
        or (
            bool(source.get("sourceUrl"))
            and run.get("sourceUrl") == source.get("sourceUrl")
        )
    )


def _find_stale_unstarted_run(source: dict, runs: list[dict]) -> Optional[dict]:
    for run in runs:
        if run.get("status") not in {"queued", "running"}:
            continue
        if run.get("generationJobId") or run.get("uploadJobId"):
            continue
        if _source_matches_run(source, run):
            return run
    return None


def _stale_unstarted_result(run: dict) -> dict:
    error = "stale automation run without generation job"
    source_url = run.get("sourceUrl")
    return {
        "status": "error",
        "runId": run.get("id"),
        "sourceInputUrl": source_url,
        "sourceInputType": "auto",
        "sourceUrl": source_url,
        "sourceVideoId": run.get("sourceVideoId"),
        "generationJobId": None,
        "selectedClipId": None,
        "uploadJobId": None,
        "youtubeUrl": None,
        "qaStatus": None,
        "analyticsScheduleCreated": False,
        "error": error,
    }


def _used_source_video_ids(
    api: object,
    source: dict,
    runs: Optional[list[dict]] = None,
) -> set[str]:
    used = {
        str(source.get("lastSourceVideoId") or "").strip(),
    }
    used.discard("")
    if runs is None:
        if not used:
            return used
        try:
            runs = api.request("GET", "/api/automation/runs?limit=100").get("runs") or []
        except Exception:
            return used
    for run in runs:
        source_video_id = str(run.get("sourceVideoId") or "").strip()
        if source_video_id:
            used.add(source_video_id)
    return used


def _failed_schedule_result(
    *,
    run_id: Optional[int],
    source_url: str,
    error: str,
) -> dict:
    return {
        "status": "error",
        "runId": run_id,
        "sourceInputUrl": source_url,
        "sourceInputType": "auto",
        "sourceUrl": None,
        "sourceVideoId": None,
        "generationJobId": None,
        "selectedClipId": None,
        "uploadJobId": None,
        "youtubeUrl": None,
        "qaStatus": None,
        "analyticsScheduleCreated": False,
        "error": error,
    }


def schedule_run(api: object, *, preset: str, as_json: bool) -> tuple[int, dict]:
    if preset != "kids-auto":
        return EXIT_PREFLIGHT, {"status": "error", "error": "Only kids-auto preset is supported."}
    all_sources = [
        source
        for source in (api.request("GET", "/api/automation/sources").get("sources") or [])
        if source.get("enabled", True) and source.get("status") != "disabled"
    ]
    needs_runs = any(source.get("status") == "running" for source in all_sources) or any(
        source.get("lastSourceVideoId") for source in all_sources
    )
    recent_runs: Optional[list[dict]] = None
    if needs_runs:
        try:
            recent_runs = api.request("GET", "/api/automation/runs?limit=100").get("runs") or []
        except Exception:
            recent_runs = []

    resumable = _find_resumable_run(all_sources, recent_runs or [])
    if resumable:
        resumed = resume_incomplete_run(api, resumable)
        if resumed is not None:
            code, result = resumed
            _patch_run(
                api,
                result["runId"],
                {
                    "status": "completed" if code == EXIT_OK else "failed",
                    "sourceVideoId": result.get("sourceVideoId"),
                    "generationJobId": result.get("generationJobId"),
                    "selectedClipId": result.get("selectedClipId"),
                    "uploadJobId": result.get("uploadJobId"),
                    "youtubeUrl": result.get("youtubeUrl"),
                    "error": result.get("error"),
                    "result": result,
                },
            )
            return code, result

    sources = [
        source
        for source in all_sources
        if source.get("status") != "running"
    ]
    if not sources and recent_runs:
        for source in all_sources:
            stale_run = _find_stale_unstarted_run(source, recent_runs)
            if not stale_run:
                continue
            result = _stale_unstarted_result(stale_run)
            _patch_run(
                api,
                stale_run["id"],
                {
                    "status": "failed",
                    "error": result["error"],
                    "result": result,
                },
            )
            sources = [source]
            break
    if not sources:
        return EXIT_PREFLIGHT, {"status": "error", "error": "No enabled automation sources."}
    source = sources[0]
    used_source_video_ids = _used_source_video_ids(api, source, recent_runs)
    run_response = api.request(
        "POST",
        "/api/automation/runs",
        {"preset": preset, "sourceId": source["id"]},
    )
    run_id = run_response.get("run", {}).get("id")

    try:
        resolution = resolve_source_url(source["sourceUrl"], "auto")
    except ApiError as err:
        result = _failed_schedule_result(
            run_id=run_id,
            source_url=source["sourceUrl"],
            error=str(err),
        )
        if run_id:
            _patch_run(
                api,
                run_id,
                {"status": "failed", "error": result["error"], "result": result},
            )
        return EXIT_PREFLIGHT, result

    preflight_payload = preflight_resolution(
        api,
        resolution,
        profile="kids",
        captions=True,
        use_music=False,
        made_for_kids=True,
        excluded_source_video_ids=used_source_video_ids,
    )
    preflight_state = preflight_payload.get("preflight") or {}
    source_video_id = (preflight_state.get("source") or {}).get("sourceVideoId")
    if source_video_id and source_video_id == source.get("lastSourceVideoId"):
        result = {
            "status": "error",
            "runId": run_id,
            "sourceInputUrl": resolution["inputUrl"],
            "sourceInputType": resolution["inputType"],
            "sourceUrl": resolution["resolvedVideoUrl"],
            "sourceVideoId": source_video_id,
            "generationJobId": None,
            "selectedClipId": None,
            "uploadJobId": None,
            "youtubeUrl": None,
            "qaStatus": None,
            "analyticsScheduleCreated": False,
            "error": "duplicate source video",
        }
        _patch_run(
            api,
            run_id,
            {"status": "failed", "sourceVideoId": source_video_id, "error": result["error"], "result": result},
        )
        return EXIT_PREFLIGHT, result

    code, result = run_once(
        api,
        url=preflight_payload.get("resolvedVideoUrl") or resolution["resolvedVideoUrl"],
        profile="kids",
        auto_upload=True,
        upload_limit=1,
        wait=True,
        as_json=as_json,
        run_id=run_id,
        preflight_result=preflight_payload,
        source_type="video",
        progress_callback=lambda progress: _patch_run_progress(api, run_id, progress),
    )
    _patch_run(
        api,
        run_id,
        {
            "status": "completed" if code == EXIT_OK else "failed",
            "sourceVideoId": result.get("sourceVideoId"),
            "generationJobId": result.get("generationJobId"),
            "selectedClipId": result.get("selectedClipId"),
            "uploadJobId": result.get("uploadJobId"),
            "youtubeUrl": result.get("youtubeUrl"),
            "error": result.get("error"),
            "result": result,
        },
    )
    return code, result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moneyprinter")
    parser.add_argument("--api-base", default=DEFAULT_API_BASE)
    subparsers = parser.add_subparsers(dest="command", required=True)

    health = subparsers.add_parser("health")
    health.add_argument("--json", action="store_true")

    preflight_parser = subparsers.add_parser("preflight")
    add_source_url_group(preflight_parser)
    preflight_parser.add_argument("--json", action="store_true")

    run_parser = subparsers.add_parser("run")
    add_source_url_group(run_parser)
    run_parser.add_argument("--profile", default="kids")
    run_parser.add_argument("--auto-upload", action="store_true")
    run_parser.add_argument("--upload-limit", type=int, default=1)
    run_parser.add_argument("--wait", action="store_true")
    run_parser.add_argument("--json", action="store_true")

    sources = subparsers.add_parser("sources")
    source_subparsers = sources.add_subparsers(dest="source_command", required=True)
    sources_add = source_subparsers.add_parser("add")
    add_source_url_group(sources_add)
    sources_add.add_argument("--label", default="")
    sources_add.add_argument("--json", action="store_true")
    sources_list = source_subparsers.add_parser("list")
    sources_list.add_argument("--json", action="store_true")
    sources_remove = source_subparsers.add_parser("remove")
    sources_remove.add_argument("--id", required=True)
    sources_remove.add_argument("--json", action="store_true")

    schedule = subparsers.add_parser("schedule-run")
    schedule.add_argument("--preset", default="kids-auto")
    schedule.add_argument("--json", action="store_true")
    return parser


def main(
    argv: Optional[list[str]] = None,
    *,
    api: Optional[object] = None,
    runtime: Optional[object] = None,
) -> int:
    load_dotenv(ENV_FILE)
    args = build_parser().parse_args(argv)
    api = api or ApiClient(args.api_base)
    runtime = runtime or LocalRuntime()
    try:
        runtime.ensure(api)
        if args.command == "health":
            result = api.request("GET", "/api/system/health")
            write_output(result, args.json)
            return EXIT_OK if (result.get("health") or {}).get("status") != "error" else EXIT_PREFLIGHT
        if args.command == "preflight":
            source_url, source_type = source_input_from_args(args)
            return preflight(api, source_url, as_json=args.json, source_type=source_type)
        if args.command == "run":
            source_url, source_type = source_input_from_args(args)
            code, result = run_once(
                api,
                url=source_url,
                profile=args.profile,
                auto_upload=args.auto_upload,
                upload_limit=args.upload_limit,
                wait=args.wait,
                as_json=args.json,
                source_type=source_type,
            )
            write_output(result, args.json)
            return code
        if args.command == "schedule-run":
            code, result = schedule_run(api, preset=args.preset, as_json=args.json)
            write_output(result, args.json)
            return code
        if args.command == "sources":
            if args.source_command == "add":
                source_url, _source_type = source_input_from_args(args)
                result = api.request(
                    "POST",
                    "/api/automation/sources",
                    {"sourceUrl": source_url, "label": args.label},
                )
            elif args.source_command == "list":
                result = api.request("GET", "/api/automation/sources")
            else:
                result = api.request("DELETE", f"/api/automation/sources/{args.id}")
            write_output(result, args.json)
            return EXIT_OK
    except ApiError as err:
        result = {"status": "error", "error": str(err)}
        write_output(result, getattr(args, "json", True))
        return EXIT_PREFLIGHT
    return EXIT_PREFLIGHT


if __name__ == "__main__":
    raise SystemExit(main())
