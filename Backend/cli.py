import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

import requests

from source_download import is_supported_youtube_channel_url, list_channel_video_urls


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


def resolve_source_url(source_url: str, source_type: str = "auto") -> dict:
    input_url = str(source_url or "").strip()
    if not input_url:
        raise ApiError("A YouTube URL is required.")
    if source_type == "channel" or (
        source_type == "auto" and is_supported_youtube_channel_url(input_url)
    ):
        video_urls = list_channel_video_urls(input_url, limit=1)
        if not video_urls:
            raise ApiError("No videos found for this YouTube channel.")
        return {
            "inputUrl": input_url,
            "inputType": "channel",
            "resolvedVideoUrl": video_urls[0],
        }
    return {
        "inputUrl": input_url,
        "inputType": "video",
        "resolvedVideoUrl": input_url,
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
    result = api.request(
        "POST",
        "/api/preflight/youtube",
        {
            "youtubeUrl": resolution["resolvedVideoUrl"],
            "contentProfile": "kids",
            "captions": True,
            "useMusic": False,
            "madeForKids": True,
        },
    )
    result.update(resolution)
    write_output(result, as_json)
    return EXIT_OK if (result.get("preflight") or {}).get("ready") else EXIT_PREFLIGHT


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

    preflight_payload = preflight_result or api.request(
        "POST",
        "/api/preflight/youtube",
        {
            "youtubeUrl": resolution["resolvedVideoUrl"],
            "contentProfile": profile,
            "captions": True,
            "useMusic": False,
            "madeForKids": True,
        },
    )
    preflight_state = preflight_payload.get("preflight") or {}
    result["sourceVideoId"] = (preflight_state.get("source") or {}).get("sourceVideoId")
    if not preflight_state.get("ready"):
        result.update({"status": "error", "error": "preflight blocked"})
        return EXIT_PREFLIGHT, result

    generate_payload = {
        **KIDS_AUTO_PAYLOAD,
        "youtubeUrl": resolution["resolvedVideoUrl"],
        "contentProfile": profile,
    }
    generated = api.request("POST", "/api/generate", generate_payload)
    generation_job_id = generated.get("jobId")
    result["generationJobId"] = generation_job_id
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


def schedule_run(api: object, *, preset: str, as_json: bool) -> tuple[int, dict]:
    if preset != "kids-auto":
        return EXIT_PREFLIGHT, {"status": "error", "error": "Only kids-auto preset is supported."}
    sources = [
        source
        for source in (api.request("GET", "/api/automation/sources").get("sources") or [])
        if source.get("enabled", True) and source.get("status") not in {"disabled", "running"}
    ]
    if not sources:
        return EXIT_PREFLIGHT, {"status": "error", "error": "No enabled automation sources."}
    source = sources[0]
    resolution = resolve_source_url(source["sourceUrl"], "auto")
    run_response = api.request(
        "POST",
        "/api/automation/runs",
        {"preset": preset, "sourceId": source["id"]},
    )
    run_id = run_response.get("run", {}).get("id")

    preflight_payload = api.request(
        "POST",
        "/api/preflight/youtube",
        {
            "youtubeUrl": resolution["resolvedVideoUrl"],
            "contentProfile": "kids",
            "captions": True,
            "useMusic": False,
            "madeForKids": True,
        },
    )
    source_video_id = (preflight_payload.get("preflight") or {}).get("source", {}).get("sourceVideoId")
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
        url=source["sourceUrl"],
        profile="kids",
        auto_upload=True,
        upload_limit=1,
        wait=True,
        as_json=as_json,
        run_id=run_id,
        preflight_result=preflight_payload,
        source_type="auto",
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
