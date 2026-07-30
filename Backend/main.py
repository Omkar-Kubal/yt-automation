import os

from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_file
from flask_cors import CORS
from sqlalchemy import and_, case, select

from analytics_repository import (
    apply_recommendation,
    list_recommendations,
    list_snapshots_for_clip,
    queue_manual_analytics_sync,
)
from automation_repository import (
    create_automation_run,
    create_automation_source,
    delete_automation_source,
    get_automation_run,
    get_automation_source,
    list_automation_runs,
    list_automation_sources,
    mark_source_completed,
    mark_source_failed,
    mark_source_running,
    update_automation_run,
)
from db import SessionLocal, init_db
from clip_library import (
    editable_clip_updates,
    ensure_clip_thumbnail,
    resolve_clip_media_path,
    serialize_clip,
)
from gpt import list_ollama_models
from logstream import log
from optimization_service import (
    summarize_completed_snapshots,
    summarize_latest_snapshots,
)
from repository import (
    create_job,
    delete_clip_artifact,
    get_clip_artifact,
    get_job,
    list_clip_artifacts,
    list_clip_artifacts_for_job,
    list_job_events,
    request_cancel,
    summarize_clip_artifacts,
    update_clip_artifact_metadata,
)
from source_download import (
    download_youtube_channel,
    download_youtube_video,
    is_supported_youtube_url,
    is_supported_youtube_channel_url,
)
from system_health import collect_system_health
from utils import ENV_FILE, SONGS_DIR, check_env_vars, clean_dir
from youtube import (
    create_oauth_authorization_url,
    exchange_oauth_callback_url,
)
from youtube_analytics import analytics_oauth_status
from youtube_cookies import (
    get_youtube_cookie_status,
    is_cookie_auth_error,
    start_youtube_cookie_scheduler,
    youtube_cookies_browser,
)
from youtube_preflight import run_youtube_preflight


load_dotenv(ENV_FILE)
check_env_vars()
init_db()
start_youtube_cookie_scheduler()

app = Flask(__name__)
CORS(app)

HOST = "0.0.0.0"
PORT = 8080


def normalize_youtube_job_payload(data: dict) -> dict:
    normalized = dict(data)
    profile = str(normalized.get("contentProfile") or "legacy").strip().lower()
    if profile not in {"legacy", "kids"}:
        raise ValueError("contentProfile must be legacy or kids.")
    normalized["contentProfile"] = profile

    if profile != "kids":
        return normalized
    if normalized.get("automateYoutubeUpload") is True:
        raise ValueError("Kids clips require review before public upload.")

    candidate_pool_size = int(normalized.get("candidatePoolSize") or 8)
    render_count = int(normalized.get("renderCount") or 4)
    duration_min = int(normalized.get("durationMin") or 20)
    duration_max = int(normalized.get("durationMax") or 45)
    if not 4 <= candidate_pool_size <= 24:
        raise ValueError("candidatePoolSize must be between 4 and 24.")
    if not 1 <= render_count <= candidate_pool_size:
        raise ValueError("renderCount must be between 1 and candidatePoolSize.")
    if not 5 <= duration_min < duration_max <= 90:
        raise ValueError("durationMin and durationMax must define a 5-90 second range.")

    normalized.update(
        {
            "candidatePoolSize": candidate_pool_size,
            "renderCount": render_count,
            "durationMin": duration_min,
            "durationMax": duration_max,
            "madeForKids": True,
            "automateYoutubeUpload": False,
        }
    )
    return normalized


def serialize_analytics_snapshot(snapshot) -> dict:
    return {
        "id": snapshot.id,
        "checkpointHours": snapshot.checkpoint_hours,
        "status": snapshot.status,
        "dueAt": snapshot.due_at.isoformat() if snapshot.due_at else None,
        "capturedAt": (
            snapshot.captured_at.isoformat() if snapshot.captured_at else None
        ),
        "attempts": snapshot.attempts,
        "metrics": dict(snapshot.metrics_json or {}),
        "lastError": snapshot.last_error,
    }


def clip_analytics_summary(session, artifact_id: int) -> dict:
    snapshots = list_snapshots_for_clip(session, artifact_id)
    completed = [
        snapshot for snapshot in snapshots if snapshot.status == "completed"
    ]
    latest = completed[-1] if completed else None
    pending = [
        snapshot for snapshot in snapshots if snapshot.status in {"pending", "running"}
    ]
    failed = [snapshot for snapshot in snapshots if snapshot.status == "failed"]
    serialized = [serialize_analytics_snapshot(snapshot) for snapshot in snapshots]
    return {
        "latestCheckpointHours": (
            latest.checkpoint_hours if latest is not None else None
        ),
        "metrics": dict(latest.metrics_json or {}) if latest is not None else {},
        "checkpoints": {
            str(snapshot.checkpoint_hours): snapshot.status
            for snapshot in snapshots
        },
        "snapshots": serialized,
        "snapshotStates": [
            {
                "checkpointHours": item["checkpointHours"],
                "status": item["status"],
                "dueAt": item["dueAt"],
                "attempts": item["attempts"],
                "lastError": item["lastError"],
            }
            for item in serialized
        ],
        "pendingCount": len([snapshot for snapshot in snapshots if snapshot.status == "pending"]),
        "runningCount": len([snapshot for snapshot in snapshots if snapshot.status == "running"]),
        "failedCount": len(failed),
        "completedCount": len(completed),
        "nextDueAt": (
            min(snapshot.due_at for snapshot in pending).isoformat()
            if pending
            else None
        ),
        "lastError": failed[-1].last_error if failed else None,
    }


def serialize_clip_with_analytics(session, artifact) -> dict:
    clip = serialize_clip(artifact)
    clip["analyticsSummary"] = clip_analytics_summary(session, artifact.id)
    return clip


def serialize_recommendation(recommendation) -> dict:
    evidence = dict(recommendation.evidence_json or {})
    return {
        "id": recommendation.id,
        "profileName": recommendation.profile_name,
        "profileVersion": recommendation.based_on_version,
        "status": recommendation.status,
        "recommendation": dict(recommendation.recommendation_json or {}),
        "evidence": evidence,
        "resultingVersion": recommendation.resulting_version,
        "reason": (
            f"Based on {evidence.get('clipCount', 0)} clips at the "
            f"{evidence.get('checkpointHours', 72)}-hour checkpoint."
        ),
        "createdAt": (
            recommendation.created_at.isoformat()
            if recommendation.created_at
            else None
        ),
    }


def serialize_automation_source(source) -> dict:
    return {
        "id": source.id,
        "sourceUrl": source.source_url,
        "label": source.label,
        "enabled": source.enabled,
        "status": source.status,
        "lastSourceVideoId": source.last_source_video_id,
        "lastYoutubeUrl": source.last_youtube_url,
        "lastError": source.last_error,
        "createdAt": source.created_at.isoformat() if source.created_at else None,
        "updatedAt": source.updated_at.isoformat() if source.updated_at else None,
    }


def serialize_automation_run(run) -> dict:
    return {
        "id": run.id,
        "sourceId": run.source_id,
        "preset": run.preset,
        "sourceUrl": run.source_url,
        "sourceVideoId": run.source_video_id,
        "status": run.status,
        "generationJobId": run.generation_job_id,
        "selectedClipId": run.selected_clip_id,
        "uploadJobId": run.upload_job_id,
        "youtubeUrl": run.youtube_url,
        "error": run.error,
        "result": dict(run.result_json or {}),
        "createdAt": run.created_at.isoformat() if run.created_at else None,
        "startedAt": run.started_at.isoformat() if run.started_at else None,
        "completedAt": run.completed_at.isoformat() if run.completed_at else None,
        "updatedAt": run.updated_at.isoformat() if run.updated_at else None,
    }


@app.route("/", methods=["GET"])
def oauth_callback():
    if "code" not in request.args:
        return jsonify({"status": "error", "message": "Not found."}), 404

    try:
        token_path = exchange_oauth_callback_url(request.url)
        log(f"[+] YouTube OAuth consent saved to {token_path}", "success")
        return jsonify(
            {
                "status": "success",
                "message": "YouTube consent saved. You can close this tab.",
                "tokenFile": str(token_path),
            }
        )
    except Exception as err:
        log(f"[-] Error saving YouTube OAuth consent: {str(err)}", "error")
        return jsonify({"status": "error", "message": str(err)}), 400


@app.route("/api/youtube/oauth/authorize", methods=["GET"])
def youtube_oauth_authorize():
    try:
        return jsonify(
            {
                "status": "success",
                "authorizationUrl": create_oauth_authorization_url(),
            }
        )
    except Exception as err:
        return jsonify({"status": "error", "message": str(err)}), 400


@app.route("/api/analytics/status", methods=["GET"])
def analytics_status():
    state = analytics_oauth_status()
    connected = (
        state.get("status") == "ready"
        and state.get("hasAnalyticsReadonlyScope") is True
    )
    return jsonify({"status": "success", "connected": connected, "oauth": state})


@app.route("/api/analytics/summary", methods=["GET"])
def analytics_summary():
    with SessionLocal() as session:
        groups = summarize_completed_snapshots(session)
        totals = summarize_latest_snapshots(session)
    return jsonify({"status": "success", "groups": groups, "totals": totals})


@app.route("/api/analytics/sync", methods=["POST"])
def analytics_sync():
    with SessionLocal() as session:
        queued = queue_manual_analytics_sync(session)
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Analytics sync queued for {queued} snapshot(s).",
                "queued": queued,
            }
        ),
        202,
    )


@app.route("/api/system/health", methods=["GET"])
def system_health():
    return jsonify({"status": "success", "health": collect_system_health()})


@app.route("/api/preflight/youtube", methods=["POST"])
def youtube_preflight():
    try:
        result = run_youtube_preflight(request.get_json() or {})
    except Exception as err:
        return jsonify({"status": "error", "message": str(err)}), 500
    return jsonify({"status": "success", "preflight": result})


@app.route("/api/clips/<int:artifact_id>/analytics", methods=["GET"])
def clip_analytics(artifact_id: int):
    with SessionLocal() as session:
        artifact = get_clip_artifact(session, artifact_id)
        if not artifact:
            return jsonify({"status": "error", "message": "Clip not found."}), 404
        snapshots = list_snapshots_for_clip(session, artifact_id)
    return jsonify(
        {
            "status": "success",
            "clipId": artifact_id,
            "snapshots": [
                serialize_analytics_snapshot(snapshot) for snapshot in snapshots
            ],
        }
    )


@app.route("/api/optimization/recommendations", methods=["GET"])
def optimization_recommendations():
    status = (request.args.get("status") or "pending").strip().lower()
    with SessionLocal() as session:
        recommendations = list_recommendations(
            session,
            profile_name="kids",
            status=status or None,
        )
    return jsonify(
        {
            "status": "success",
            "recommendations": [
                serialize_recommendation(item) for item in recommendations
            ],
        }
    )


@app.route(
    "/api/optimization/recommendations/<int:recommendation_id>/apply",
    methods=["POST"],
)
def apply_optimization_recommendation(recommendation_id: int):
    try:
        with SessionLocal() as session:
            recommendation = apply_recommendation(session, recommendation_id)
            serialized = serialize_recommendation(recommendation)
    except ValueError as err:
        return jsonify({"status": "error", "message": str(err)}), 409
    return jsonify({"status": "success", "recommendation": serialized})


@app.route("/api/models", methods=["GET"])
def models():
    try:
        available_models, default_model = list_ollama_models()
        return jsonify(
            {
                "status": "success",
                "models": available_models,
                "default": default_model,
            }
        )
    except Exception as err:
        provider = os.getenv("AI_PROVIDER", "ollama").strip().lower()
        fallback_model = (
            os.getenv("OMNIROUTE_MODEL", "auto")
            if provider == "omniroute"
            else os.getenv("OLLAMA_MODEL", "llama3.1:8b")
        )
        log(f"[-] Error fetching AI models: {str(err)}", "error")
        return jsonify(
            {
                "status": "error",
                "message": "Could not fetch AI models. Is your provider running?",
                "models": [fallback_model],
                "default": fallback_model,
            }
        )


@app.route("/api/generate", methods=["POST"])
def generate():
    data = request.get_json() or {}
    mode = (data.get("mode") or "").strip().lower()
    is_topic_flow = mode == "topic"
    if is_topic_flow and not data.get("videoSubject"):
        return jsonify({"status": "error", "message": "videoSubject is required."}), 400
    if not is_topic_flow and not (data.get("youtubeUrl") or "").strip():
        return jsonify({"status": "error", "message": "youtubeUrl is required."}), 400

    if not is_topic_flow:
        try:
            data = normalize_youtube_job_payload(data)
        except (TypeError, ValueError) as err:
            return jsonify({"status": "error", "message": str(err)}), 400
        data["mode"] = "youtube_repurpose"

    with SessionLocal() as session:
        job = create_job(session, payload=data)

    message = (
        "Video generation queued."
        if is_topic_flow
        else "YouTube repurpose job queued."
    )
    return jsonify(
        {
            "status": "success",
            "message": message,
            "jobId": job.id,
        }
    )


@app.route("/api/jobs/<job_id>", methods=["GET"])
def get_job_status(job_id: str):
    with SessionLocal() as session:
        job = get_job(session, job_id)
        if not job:
            return jsonify({"status": "error", "message": "Job not found."}), 404

        return jsonify(
            {
                "status": "success",
                "job": {
                    "id": job.id,
                    "state": job.status,
                    "cancelRequested": job.cancel_requested,
                    "resultPath": job.result_path,
                    "errorMessage": job.error_message,
                    "createdAt": job.created_at.isoformat() if job.created_at else None,
                    "startedAt": job.started_at.isoformat() if job.started_at else None,
                    "completedAt": job.completed_at.isoformat()
                    if job.completed_at
                    else None,
                },
            }
        )


@app.route("/api/jobs/<job_id>/events", methods=["GET"])
def get_events(job_id: str):
    after_id = request.args.get("after", default=0, type=int)

    with SessionLocal() as session:
        job = get_job(session, job_id)
        if not job:
            return jsonify({"status": "error", "message": "Job not found."}), 404

        events = list_job_events(session, job_id, after_id=after_id)
        return jsonify(
            {
                "status": "success",
                "events": [
                    {
                        "id": event.id,
                        "type": event.event_type,
                        "level": event.level,
                        "message": event.message,
                        "payload": event.payload,
                        "timestamp": event.created_at.timestamp()
                        if event.created_at
                        else None,
                    }
                    for event in events
                ],
            }
        )


@app.route("/api/jobs/<job_id>/clips", methods=["GET"])
def get_job_clips(job_id: str):
    with SessionLocal() as session:
        job = get_job(session, job_id)
        if not job:
            return jsonify({"status": "error", "message": "Job not found."}), 404
        artifacts = list_clip_artifacts_for_job(session, job_id)
        return jsonify(
            {
                "status": "success",
                "jobId": job_id,
                "clips": [
                    serialize_clip_with_analytics(session, artifact)
                    for artifact in artifacts
                ],
            }
        )


@app.route("/api/jobs/<job_id>/cancel", methods=["POST"])
def cancel_job(job_id: str):
    with SessionLocal() as session:
        cancelled = request_cancel(session, job_id)
        if not cancelled:
            return jsonify({"status": "error", "message": "Job not found."}), 404

    return jsonify({"status": "success", "message": "Cancellation requested."})


@app.route("/api/automation/sources", methods=["GET"])
def automation_sources():
    with SessionLocal() as session:
        sources = list_automation_sources(session)
    return jsonify(
        {
            "status": "success",
            "sources": [serialize_automation_source(source) for source in sources],
        }
    )


@app.route("/api/automation/sources", methods=["POST"])
def create_automation_source_endpoint():
    data = request.get_json() or {}
    source_url = str(data.get("sourceUrl") or "").strip()
    if not source_url:
        return jsonify({"status": "error", "message": "sourceUrl is required."}), 400
    if not is_supported_youtube_url(source_url):
        return (
            jsonify({"status": "error", "message": "Only YouTube URLs are supported."}),
            400,
        )
    try:
        with SessionLocal() as session:
            source = create_automation_source(
                session,
                source_url=source_url,
                label=data.get("label"),
                enabled=bool(data.get("enabled", True)),
            )
            serialized = serialize_automation_source(source)
    except Exception as err:
        return jsonify({"status": "error", "message": str(err)}), 409
    return jsonify({"status": "success", "source": serialized}), 201


@app.route("/api/automation/sources/<int:source_id>", methods=["DELETE"])
def delete_automation_source_endpoint(source_id: int):
    with SessionLocal() as session:
        if not delete_automation_source(session, source_id):
            return jsonify({"status": "error", "message": "Source not found."}), 404
        source = get_automation_source(session, source_id)
        return jsonify(
            {
                "status": "success",
                "source": serialize_automation_source(source),
            }
        )


@app.route("/api/automation/runs", methods=["GET"])
def automation_runs():
    limit = request.args.get("limit", default=50, type=int)
    with SessionLocal() as session:
        runs = list_automation_runs(session, limit=limit)
    return jsonify(
        {
            "status": "success",
            "runs": [serialize_automation_run(run) for run in runs],
        }
    )


@app.route("/api/automation/runs", methods=["POST"])
def create_automation_run_endpoint():
    data = request.get_json() or {}
    source_id = int(data.get("sourceId") or 0)
    preset = str(data.get("preset") or "kids-auto").strip()
    with SessionLocal() as session:
        source = get_automation_source(session, source_id)
        if not source:
            return jsonify({"status": "error", "message": "Source not found."}), 404
        run = create_automation_run(session, preset=preset, source=source)
        mark_source_running(session, source.id)
        return (
            jsonify(
                {
                    "status": "success",
                    "run": serialize_automation_run(run),
                }
            ),
            201,
        )


@app.route("/api/automation/runs/<int:run_id>", methods=["PATCH"])
def update_automation_run_endpoint(run_id: int):
    data = request.get_json() or {}
    try:
        with SessionLocal() as session:
            run = update_automation_run(
                session,
                run_id,
                status=data.get("status"),
                source_video_id=data.get("sourceVideoId"),
                generation_job_id=data.get("generationJobId"),
                selected_clip_id=data.get("selectedClipId"),
                upload_job_id=data.get("uploadJobId"),
                youtube_url=data.get("youtubeUrl"),
                error=data.get("error"),
                result=data.get("result"),
            )
            if not run:
                return jsonify({"status": "error", "message": "Run not found."}), 404
            if run.source_id and run.status == "completed" and run.source_video_id:
                mark_source_completed(
                    session,
                    run.source_id,
                    source_video_id=run.source_video_id,
                    youtube_url=run.youtube_url,
                )
            if run.source_id and run.status == "failed":
                mark_source_failed(session, run.source_id, error=run.error or "Run failed.")
            return jsonify(
                {
                    "status": "success",
                    "run": serialize_automation_run(run),
                }
            )
    except ValueError as err:
        return jsonify({"status": "error", "message": str(err)}), 400


@app.route("/api/clips", methods=["GET"])
def clips():
    search = (request.args.get("search") or "").strip()
    upload_status = (request.args.get("status") or "").strip()
    creator = (request.args.get("creator") or "").strip()
    limit = request.args.get("limit", default=50, type=int)
    offset = request.args.get("offset", default=0, type=int)

    with SessionLocal() as session:
        artifacts, total = list_clip_artifacts(
            session,
            search=search,
            status=upload_status,
            creator=creator,
            limit=limit,
            offset=offset,
        )
        return jsonify(
            {
                "status": "success",
                "clips": [
                    serialize_clip_with_analytics(session, artifact)
                    for artifact in artifacts
                ],
                "total": total,
                "summary": summarize_clip_artifacts(session),
            }
        )


@app.route("/api/clips/<int:artifact_id>", methods=["GET"])
def clip_detail(artifact_id: int):
    with SessionLocal() as session:
        artifact = get_clip_artifact(session, artifact_id)
        if not artifact:
            return jsonify({"status": "error", "message": "Clip not found."}), 404
        return jsonify(
            {
                "status": "success",
                "clip": serialize_clip_with_analytics(session, artifact),
            }
        )


@app.route("/api/clips/<int:artifact_id>", methods=["PATCH"])
def update_clip(artifact_id: int):
    try:
        updates = editable_clip_updates(request.get_json() or {})
    except ValueError as err:
        return jsonify({"status": "error", "message": str(err)}), 400

    with SessionLocal() as session:
        artifact = update_clip_artifact_metadata(session, artifact_id, updates)
        if not artifact:
            return jsonify({"status": "error", "message": "Clip not found."}), 404
        return jsonify(
            {
                "status": "success",
                "clip": serialize_clip_with_analytics(session, artifact),
            }
        )


@app.route("/api/clips/<int:artifact_id>/media", methods=["GET"])
def clip_media(artifact_id: int):
    with SessionLocal() as session:
        artifact = get_clip_artifact(session, artifact_id)
        if not artifact:
            return jsonify({"status": "error", "message": "Clip not found."}), 404
        try:
            path = resolve_clip_media_path(artifact.path)
        except ValueError as err:
            return jsonify({"status": "error", "message": str(err)}), 400
        except FileNotFoundError as err:
            return jsonify({"status": "error", "message": str(err)}), 404
    return send_file(path, mimetype="video/mp4", conditional=True)


@app.route("/api/clips/<int:artifact_id>/thumbnail", methods=["GET"])
def clip_thumbnail(artifact_id: int):
    with SessionLocal() as session:
        artifact = get_clip_artifact(session, artifact_id)
        if not artifact:
            return jsonify({"status": "error", "message": "Clip not found."}), 404
        try:
            thumbnail = ensure_clip_thumbnail(artifact)
        except ValueError as err:
            return jsonify({"status": "error", "message": str(err)}), 400
        except FileNotFoundError as err:
            return jsonify({"status": "error", "message": str(err)}), 404
    if not thumbnail:
        return jsonify({"status": "error", "message": "Thumbnail unavailable."}), 404
    return send_file(thumbnail, mimetype="image/jpeg", conditional=True)


@app.route("/api/clips/<int:artifact_id>/upload", methods=["POST"])
def upload_clip(artifact_id: int):
    with SessionLocal() as session:
        artifact = get_clip_artifact(session, artifact_id)
        if not artifact:
            return jsonify({"status": "error", "message": "Clip not found."}), 404
        upload_status = (artifact.metadata_json or {}).get(
            "uploadStatus", "not_requested"
        )
        metadata = dict(artifact.metadata_json or {})
        if (
            metadata.get("contentProfile") == "kids"
            and metadata.get("reviewStatus") == "rejected"
        ):
            return (
                jsonify(
                    {
                        "status": "error",
                        "message": "Restore this rejected candidate before uploading.",
                    }
                ),
                409,
            )
        if upload_status in {"queued", "uploading", "uploaded"}:
            message = (
                "Clip is already uploaded."
                if upload_status == "uploaded"
                else "Clip upload is already active."
            )
            return jsonify({"status": "error", "message": message}), 409
        try:
            resolve_clip_media_path(artifact.path)
        except (ValueError, FileNotFoundError) as err:
            return jsonify({"status": "error", "message": str(err)}), 400

        job = create_job(
            session,
            payload={"mode": "youtube_upload", "artifactId": artifact_id},
        )
        updates = {"uploadStatus": "queued", "uploadError": None}
        if metadata.get("contentProfile") == "kids":
            updates.update({"reviewStatus": "approved", "madeForKids": True})
        update_clip_artifact_metadata(
            session,
            artifact_id,
            updates,
        )
        updated_artifact = get_clip_artifact(session, artifact_id)
        return (
            jsonify(
                {
                    "status": "success",
                    "message": (
                        "Clip upload queued. Status will move queued -> uploading -> "
                        "uploaded or failed; analytics snapshots are scheduled after "
                        "YouTube returns the uploaded video ID."
                    ),
                    "jobId": job.id,
                    "clip": serialize_clip_with_analytics(session, updated_artifact),
                }
            ),
            202,
        )


@app.route("/api/clips/<int:artifact_id>", methods=["DELETE"])
def delete_clip(artifact_id: int):
    with SessionLocal() as session:
        artifact = get_clip_artifact(session, artifact_id)
        if not artifact:
            return jsonify({"status": "error", "message": "Clip not found."}), 404
        job = get_job(session, artifact.job_id)
        if job and job.status in {"queued", "running"}:
            return (
                jsonify(
                    {
                        "status": "error",
                        "message": "Clip cannot be deleted while its job is active.",
                    }
                ),
                409,
            )
        try:
            path = resolve_clip_media_path(artifact.path, must_exist=False)
        except ValueError as err:
            return jsonify({"status": "error", "message": str(err)}), 400
        if path.exists():
            path.unlink()
        delete_clip_artifact(session, artifact_id)
    return jsonify({"status": "success", "message": "Clip deleted."})


@app.route("/api/upload-songs", methods=["POST"])
def upload_songs():
    try:
        files = request.files.getlist("songs")
        if not files:
            return jsonify({"status": "error", "message": "No files uploaded."}), 400

        clean_dir(str(SONGS_DIR))
        saved = 0
        for file_item in files:
            if file_item.filename and file_item.filename.lower().endswith(".mp3"):
                safe_name = os.path.basename(file_item.filename)
                file_item.save(str(SONGS_DIR / safe_name))
                saved += 1

        if saved == 0:
            return jsonify({"status": "error", "message": "No MP3 files found."}), 400

        log(f"[+] Uploaded {saved} song(s) to {SONGS_DIR}", "success")
        return jsonify({"status": "success", "message": f"Uploaded {saved} song(s)."})
    except Exception as err:
        log(f"[-] Error uploading songs: {str(err)}", "error")
        return jsonify({"status": "error", "message": str(err)}), 500


@app.route("/api/download-youtube", methods=["POST"])
def download_youtube():
    data = request.get_json() or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify({"status": "error", "message": "url is required."}), 400

    try:
        source_type = (data.get("sourceType") or "").strip().lower()
        if source_type == "channel" or is_supported_youtube_channel_url(url):
            limit = int(data.get("limit") or 1)
            downloaded_paths = download_youtube_channel(url, limit=limit)
            return jsonify(
                {
                    "status": "success",
                    "message": f"Downloaded {len(downloaded_paths)} video(s).",
                    "paths": [str(path) for path in downloaded_paths],
                    "fileNames": [path.name for path in downloaded_paths],
                }
            )

        downloaded_path = download_youtube_video(url)
        return jsonify(
            {
                "status": "success",
                "message": "Video downloaded.",
                "path": str(downloaded_path),
                "fileName": downloaded_path.name,
            }
        )
    except ValueError as err:
        return jsonify({"status": "error", "message": str(err)}), 400
    except Exception as err:
        log(f"[-] Error downloading YouTube video: {str(err)}", "error")
        if is_cookie_auth_error(err):
            browser = youtube_cookies_browser().title()
            return (
                jsonify(
                    {
                        "status": "error",
                        "message": (
                            "Could not read valid YouTube cookies. "
                            f"Sign in to YouTube in {browser}."
                        ),
                    }
                ),
                500,
            )
        return jsonify({"status": "error", "message": str(err)}), 500


@app.route("/api/youtube-cookies/status", methods=["GET"])
def youtube_cookies_status():
    return jsonify(
        {
            "status": "success",
            "cookies": get_youtube_cookie_status(),
        }
    )


@app.route("/api/cancel", methods=["POST"])
def cancel_latest_running_job():
    with SessionLocal() as session:
        from models import GenerationJob

        stmt = (
            select(GenerationJob)
            .where(and_(GenerationJob.status.in_(["queued", "running"])))
            .order_by(
                case((GenerationJob.status == "running", 0), else_=1),
                GenerationJob.created_at.desc(),
            )
            .limit(1)
        )
        latest_job = session.scalars(stmt).first()
        if not latest_job:
            return jsonify({"status": "error", "message": "No active job found."}), 404

        request_cancel(session, latest_job.id)

    return jsonify(
        {
            "status": "success",
            "message": "Cancellation requested.",
            "jobId": latest_job.id,
        }
    )


if __name__ == "__main__":
    app.run(debug=True, host=HOST, port=PORT, threaded=True)
