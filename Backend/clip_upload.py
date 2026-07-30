from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from db import SessionLocal
from analytics_repository import schedule_analytics_snapshots
from repository import get_clip_artifact, update_clip_artifact_metadata
from utils import TEMP_DIR
from youtube import upload_video


def _resolve_media_path(path: str) -> Path:
    root = TEMP_DIR.resolve()
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_relative_to(root):
        raise ValueError("Clip media path is outside the configured output folder.")
    if not resolved.is_file():
        raise FileNotFoundError("Clip media file was not found.")
    return resolved


def run_clip_upload_job(
    data: dict,
    *,
    session_factory=SessionLocal,
    on_log: Optional[Callable[[str, str], None]] = None,
) -> str:
    artifact_id = int(data.get("artifactId") or 0)
    if not artifact_id:
        raise ValueError("artifactId is required.")

    with session_factory() as session:
        artifact = get_clip_artifact(session, artifact_id)
        if not artifact:
            raise ValueError("Clip not found.")
        media_path = _resolve_media_path(artifact.path)
        metadata = dict(artifact.metadata_json or {})
        update_clip_artifact_metadata(
            session,
            artifact_id,
            {"uploadStatus": "uploading", "uploadError": None},
        )

    if on_log:
        on_log(f"[+] Uploading {media_path.name} to YouTube as public.", "info")

    try:
        response = upload_video(
            video_path=str(media_path),
            title=str(metadata.get("title") or media_path.stem),
            description=str(metadata.get("description") or ""),
            category="28",
            keywords=",".join(metadata.get("tags") or []),
            privacy_status="public",
            made_for_kids=bool(metadata.get("madeForKids", True)),
        )
    except Exception as err:
        with session_factory() as session:
            update_clip_artifact_metadata(
                session,
                artifact_id,
                {"uploadStatus": "failed", "uploadError": str(err)},
            )
        raise

    youtube_video_id = response.get("id") if isinstance(response, dict) else None
    updates = {
        "uploadStatus": "uploaded",
        "uploadError": None,
        "uploadedAt": datetime.now(timezone.utc).isoformat(),
    }
    if youtube_video_id:
        updates["youtubeVideoId"] = youtube_video_id
        updates["youtubeUrl"] = (
            f"https://www.youtube.com/watch?v={youtube_video_id}"
        )
    with session_factory() as session:
        update_clip_artifact_metadata(session, artifact_id, updates)
        if youtube_video_id:
            schedule_analytics_snapshots(
                session,
                artifact_id,
                uploaded_at=datetime.fromisoformat(updates["uploadedAt"]),
            )
            update_clip_artifact_metadata(
                session,
                artifact_id,
                {"analyticsScheduleCreated": True},
            )

    if on_log:
        on_log(f"[+] Uploaded {media_path.name} to YouTube.", "success")
        if youtube_video_id:
            on_log(
                f"[+] YouTube URL: https://www.youtube.com/watch?v={youtube_video_id}",
                "success",
            )
            on_log(
                "[+] Analytics snapshots scheduled at 24h, 72h, and 168h.",
                "success",
            )
        else:
            on_log(
                "[!] Upload completed but YouTube did not return a video ID; analytics snapshots were not scheduled.",
                "warning",
            )
    return str(media_path)
