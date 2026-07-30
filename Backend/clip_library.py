import subprocess
from pathlib import Path
from typing import Optional

from models import Artifact
from utils import TEMP_DIR, resolve_ffmpeg_binary


EDITABLE_CLIP_FIELDS = {
    "title",
    "description",
    "tags",
    "madeForKids",
    "reviewStatus",
}
EDITABLE_REVIEW_STATUSES = {"review_pending", "rejected"}


def serialize_clip(artifact: Artifact) -> dict:
    metadata = dict(artifact.metadata_json or {})
    return {
        "id": artifact.id,
        "jobId": artifact.job_id,
        **metadata,
        "mediaUrl": f"/api/clips/{artifact.id}/media",
        "thumbnailUrl": f"/api/clips/{artifact.id}/thumbnail",
        "createdAt": (
            artifact.created_at.isoformat() if artifact.created_at else None
        ),
    }


def editable_clip_updates(payload: dict) -> dict:
    updates = {key: payload[key] for key in EDITABLE_CLIP_FIELDS if key in payload}
    if "title" in updates:
        updates["title"] = str(updates["title"]).strip()[:100]
        if not updates["title"]:
            raise ValueError("title cannot be empty.")
    if "description" in updates:
        updates["description"] = str(updates["description"]).strip()[:5000]
    if "tags" in updates:
        if not isinstance(updates["tags"], list):
            raise ValueError("tags must be a list.")
        updates["tags"] = [
            str(tag).strip()[:60] for tag in updates["tags"] if str(tag).strip()
        ][:30]
    if "madeForKids" in updates and not isinstance(updates["madeForKids"], bool):
        raise ValueError("madeForKids must be a boolean.")
    if "reviewStatus" in updates:
        review_status = str(updates["reviewStatus"]).strip().lower()
        if review_status not in EDITABLE_REVIEW_STATUSES:
            raise ValueError("reviewStatus must be review_pending or rejected.")
        updates["reviewStatus"] = review_status
    return updates


def resolve_clip_media_path(path: str, *, must_exist: bool = True) -> Path:
    root = TEMP_DIR.resolve()
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_relative_to(root):
        raise ValueError("Clip media path is outside the configured output folder.")
    if must_exist and (not resolved.exists() or not resolved.is_file()):
        raise FileNotFoundError("Clip media file was not found.")
    return resolved


def ensure_clip_thumbnail(artifact: Artifact) -> Optional[Path]:
    media_path = resolve_clip_media_path(artifact.path)
    thumbnail_dir = TEMP_DIR / ".thumbnails"
    thumbnail_dir.mkdir(parents=True, exist_ok=True)
    thumbnail_path = thumbnail_dir / f"clip_{artifact.id}.jpg"
    if thumbnail_path.exists():
        return thumbnail_path

    ffmpeg = resolve_ffmpeg_binary()
    if not ffmpeg:
        return None
    result = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-ss",
            "0.5",
            "-i",
            str(media_path),
            "-frames:v",
            "1",
            "-vf",
            "scale=360:-2",
            str(thumbnail_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return thumbnail_path if result.returncode == 0 and thumbnail_path.exists() else None
