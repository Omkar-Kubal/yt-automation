import os
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import assemblyai as aai
import srt_equalizer
from apiclient.errors import HttpError

from clip_cutter import cut_repurpose_clip
from gpt import generate_response, generate_vision_response
from kids_analysis import (
    SCORE_KEYS,
    KidsCandidate,
    analyze_kids_candidates,
    select_render_candidates,
)
from logstream import log
from source_download import download_youtube_video_with_info
from utils import PipelineCancelled, SUBTITLES_DIR, TEMP_DIR
from youtube import CLIENT_SECRETS_FILE, upload_video
from clip_qa import run_clip_qa


@dataclass(frozen=True)
class ClipWindow:
    start: int
    end: int
    reason: str


@dataclass(frozen=True)
class TranscriptSegment:
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class ClipUploadMetadata:
    title: str
    description: str
    keywords: list[str]


def sanitize_output_folder_name(name: str) -> str:
    safe_name = re.sub(r"[^A-Za-z0-9._ -]+", "_", name or "")
    safe_name = re.sub(r"[\s-]+", "_", safe_name).strip("._ ")
    safe_name = re.sub(r"_+", "_", safe_name)
    return safe_name or "unknown_youtuber"


def build_repurpose_output_dir(
    uploader_name: str,
    job_id: Optional[str] = None,
) -> Path:
    output_dir = TEMP_DIR / sanitize_output_folder_name(uploader_name)
    return output_dir / job_id if job_id else output_dir


def default_clip_windows(
    source_duration: float,
    clip_count: int = 3,
    clip_duration: int = 30,
) -> list[ClipWindow]:
    safe_duration = max(1, int(source_duration or clip_duration))
    safe_count = max(1, min(int(clip_count or 3), 10))
    safe_clip_duration = max(5, min(int(clip_duration or 30), 90))
    windows = []

    for index in range(safe_count):
        start = index * safe_clip_duration
        if start >= safe_duration:
            break
        end = min(start + safe_clip_duration, safe_duration)
        windows.append(
            ClipWindow(
                start=start,
                end=end,
                reason=f"Auto-selected segment {index + 1}",
            )
        )

    if not windows:
        windows.append(
            ClipWindow(
                start=0,
                end=min(safe_clip_duration, safe_duration),
                reason="Auto-selected segment 1",
            )
        )

    return windows


def _timestamp_to_seconds(timestamp: str) -> int:
    timestamp = timestamp.replace(",", ".")
    parts = timestamp.split(":")
    if len(parts) == 3:
        hours, minutes, seconds = parts
        return int(float(seconds)) + (int(minutes) * 60) + (int(hours) * 3600)
    if len(parts) == 2:
        minutes, seconds = parts
        return int(float(seconds)) + (int(minutes) * 60)
    return int(float(timestamp))


def parse_vtt_transcript(subtitles_path: str | Path) -> list[TranscriptSegment]:
    content = Path(subtitles_path).read_text(encoding="utf-8", errors="ignore")
    segments: list[TranscriptSegment] = []
    current_start = None
    current_end = None
    current_lines: list[str] = []

    def flush_current() -> None:
        nonlocal current_start, current_end, current_lines
        text = " ".join(line.strip() for line in current_lines if line.strip())
        text = re.sub(r"<[^>]+>", "", text).strip()
        if current_start is not None and current_end is not None and text:
            segments.append(
                TranscriptSegment(
                    start=current_start,
                    end=max(current_start + 1, current_end),
                    text=text,
                )
            )
        current_start = None
        current_end = None
        current_lines = []

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line == "WEBVTT" or line.startswith(("NOTE", "STYLE", "REGION")):
            if not line:
                flush_current()
            continue

        if "-->" in line:
            flush_current()
            start_text, end_text = line.split("-->", 1)
            current_start = _timestamp_to_seconds(start_text.strip())
            current_end = _timestamp_to_seconds(end_text.split()[0].strip())
            continue

        if current_start is not None:
            current_lines.append(line)

    flush_current()
    return segments


def _find_downloaded_transcript(source_path: Path) -> Optional[Path]:
    for extension in ("*.vtt", "*.srt"):
        matches = sorted(source_path.parent.glob(f"{source_path.stem}*{extension[1:]}"))
        if matches:
            return matches[0]
    return None


def _format_transcript_for_prompt(transcript: list[TranscriptSegment]) -> str:
    lines = []
    for segment in transcript[:500]:
        lines.append(f"{segment.start}-{segment.end}: {segment.text}")
    return "\n".join(lines)


def _extract_json_array(response: str) -> list:
    try:
        parsed = json.loads(response)
        return parsed if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        match = re.search(r"\[[\s\S]*\]", response)
        if not match:
            return []
        parsed = json.loads(match.group(0))
        return parsed if isinstance(parsed, list) else []


def _extract_json_object(response: str) -> dict:
    try:
        parsed = json.loads(response)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", response)
        if not match:
            return {}
        parsed = json.loads(match.group(0))
        return parsed if isinstance(parsed, dict) else {}


def _clean_title(title: str, fallback: str) -> str:
    clean = re.sub(r"\s+", " ", (title or "").strip().strip('"'))
    if not clean:
        clean = fallback
    return clean[:60].rstrip(" -:|") or fallback[:60].rstrip(" -:|")


def _clean_keywords(values: list[str], fallback: list[str]) -> list[str]:
    cleaned = []
    for value in values:
        text = re.sub(r"[^A-Za-z0-9 #_-]+", "", str(value)).strip().lower()
        text = text.lstrip("#")
        if text and text not in cleaned:
            cleaned.append(text)
        if len(cleaned) >= 8:
            break
    return cleaned or fallback


def _clean_hashtags(values: list[str]) -> list[str]:
    hashtags = []
    for value in values:
        tag = re.sub(r"[^A-Za-z0-9_]+", "", str(value).strip().lstrip("#"))
        if not tag:
            continue
        formatted = f"#{tag}"
        if formatted.lower() not in [item.lower() for item in hashtags]:
            hashtags.append(formatted)
        if len(hashtags) >= 5:
            break
    if not any(tag.lower() == "#shorts" for tag in hashtags):
        hashtags.append("#Shorts")
    return hashtags[:5]


def _transcript_for_window(
    transcript: list[TranscriptSegment],
    clip_window: ClipWindow,
) -> str:
    lines = [
        segment.text
        for segment in transcript
        if segment.end >= clip_window.start and segment.start <= clip_window.end
    ]
    return " ".join(lines)[:1200]


def generate_clip_upload_metadata(
    source_title: str,
    source_url: str,
    uploader_name: str,
    clip_window: ClipWindow,
    clip_number: int,
    transcript: list[TranscriptSegment],
    ai_model: Optional[str],
) -> ClipUploadMetadata:
    fallback_title = _clean_title(clip_window.reason, f"{source_title} Clip {clip_number}")
    fallback_keywords = _clean_keywords(
        ["shorts", uploader_name, clip_window.reason],
        ["shorts"],
    )
    fallback_hashtags = _clean_hashtags(["#Shorts", f"#{sanitize_output_folder_name(uploader_name)}"])
    transcript_text = _transcript_for_window(transcript, clip_window)

    prompt = f"""
Create YouTube Shorts upload metadata for a faceless/repurposed clip.

Return only a JSON object with:
title, description, keywords, hashtags.

Rules:
- Title must be a clean hook under 60 characters.
- Do not put hashtags in the title.
- Description must be 1-2 concise sentences.
- Keywords must be 3-8 short keyword phrases.
- Hashtags must be 3-5 relevant hashtags and include #Shorts.

Source title: {source_title}
Source channel: {uploader_name}
Clip reason: {clip_window.reason}
Clip time: {clip_window.start}s-{clip_window.end}s
Transcript excerpt: {transcript_text or "No transcript excerpt available."}
"""

    try:
        response = generate_response(prompt, ai_model or os.getenv("OMNIROUTE_MODEL", "auto"))
        raw_metadata = _extract_json_object(response)
    except Exception:
        raw_metadata = {}

    title = _clean_title(str(raw_metadata.get("title") or ""), fallback_title)
    description = re.sub(
        r"\s+",
        " ",
        str(raw_metadata.get("description") or clip_window.reason).strip(),
    )
    keywords = _clean_keywords(raw_metadata.get("keywords") or [], fallback_keywords)
    hashtags = _clean_hashtags(raw_metadata.get("hashtags") or fallback_hashtags)
    description_parts = [description, f"Source: {source_url}", " ".join(hashtags)]
    full_description = "\n\n".join(part for part in description_parts if part)

    return ClipUploadMetadata(
        title=title,
        description=full_description,
        keywords=keywords,
    )


def select_clip_windows(
    transcript: list[TranscriptSegment],
    source_duration: float,
    clip_count: int,
    clip_duration: int,
    ai_model: Optional[str],
) -> list[ClipWindow]:
    if not transcript:
        return default_clip_windows(source_duration, clip_count, clip_duration)

    safe_duration = max(1, int(source_duration or clip_duration))
    safe_clip_count = max(1, min(int(clip_count or 3), 10))
    safe_clip_duration = max(5, min(int(clip_duration or 30), 90))
    transcript_text = _format_transcript_for_prompt(transcript)
    prompt = f"""
Select the best moments from this YouTube transcript for short-form clips.

Return only a JSON array. Each item must have integer seconds:
start, end, reason.

Rules:
- Return exactly {safe_clip_count} clips if enough good moments exist.
- Each clip should be close to {safe_clip_duration} seconds.
- Prefer hooks, strong opinions, emotional moments, useful explanations, jokes, conflict, or clear payoff.
- Do not invent timestamps outside 0-{safe_duration}.
- Avoid overlaps.

Transcript:
{transcript_text}
"""

    try:
        response = generate_response(prompt, ai_model or os.getenv("OMNIROUTE_MODEL", "auto"))
        raw_windows = _extract_json_array(response)
    except Exception:
        return default_clip_windows(source_duration, clip_count, clip_duration)

    windows: list[ClipWindow] = []
    for item in raw_windows:
        if not isinstance(item, dict):
            continue
        try:
            start = max(0, int(float(item.get("start"))))
            end = min(safe_duration, int(float(item.get("end"))))
        except (TypeError, ValueError):
            continue
        if end <= start:
            continue
        if (end - start) > safe_clip_duration + 15:
            end = min(safe_duration, start + safe_clip_duration)
        reason = str(item.get("reason") or "AI-selected moment").strip()
        windows.append(ClipWindow(start=start, end=end, reason=reason))
        if len(windows) >= safe_clip_count:
            break

    return windows or default_clip_windows(source_duration, clip_count, clip_duration)


def _score_kids_contact_sheet(
    contact_sheet: Optional[Path],
    candidate: KidsCandidate,
    ai_model: Optional[str],
) -> dict[str, float]:
    if not contact_sheet:
        raise RuntimeError("Candidate contact sheet could not be created.")
    prompt = f"""
Score this Kids YouTube Shorts candidate using the six sampled frames.

Return only a JSON object with numeric scores from 0 to 100:
openingClarity, visualEnergy, characterFocus, narrativeCompleteness,
loopability, cropSafety.

Candidate time: {candidate.start}s-{candidate.end}s
Local reason: {candidate.reason}
Local signal evidence: {json.dumps(candidate.signals, sort_keys=True)}
Evaluate only visible evidence. Do not add prose.
"""
    response = generate_vision_response(
        prompt,
        [contact_sheet],
        ai_model or os.getenv("OMNIROUTE_VISION_MODEL", "auto/best-vision"),
    )
    parsed = _extract_json_object(response)
    scores = {}
    for key in SCORE_KEYS:
        value = float(parsed.get(key, 50))
        scores[key] = max(0.0, min(1.0, value / 100 if value > 1 else value))
    return scores


def _auto_upload_clip(
    clip_path: Path,
    metadata: ClipUploadMetadata,
    emit: Callable[[str, str], None],
    made_for_kids: bool,
) -> tuple[Optional[str], Optional[str]]:
    if not os.path.exists(CLIENT_SECRETS_FILE):
        error = "Client secrets file missing. YouTube clip upload was skipped."
        emit(f"[-] {error}", "warning")
        return None, error

    try:
        response = upload_video(
            video_path=str(clip_path.resolve()),
            title=metadata.title,
            description=metadata.description,
            category="28",
            keywords=",".join(metadata.keywords),
            privacy_status="public",
            made_for_kids=made_for_kids,
        )
    except HttpError as err:
        error = f"YouTube upload HTTP error {err.resp.status}: {err.content}"
        emit(f"[-] {error}", "error")
        return None, error
    except Exception as err:
        emit(f"[-] YouTube upload failed: {err}", "error")
        return None, str(err)

    uploaded_id = response.get("id") if isinstance(response, dict) else None
    if uploaded_id:
        emit(f"[+] Uploaded {clip_path.name} to YouTube: {uploaded_id}", "success")
    else:
        emit(f"[+] Uploaded {clip_path.name} to YouTube.", "success")
    return uploaded_id, None


def _generate_subtitles_for_clip(video_path: Path, clip_number: int) -> Optional[Path]:
    api_key = os.getenv("ASSEMBLY_AI_API_KEY", "").strip()
    if not api_key:
        return None

    SUBTITLES_DIR.mkdir(parents=True, exist_ok=True)
    subtitles_path = SUBTITLES_DIR / f"youtube_clip_{clip_number:03d}.srt"
    aai.settings.api_key = api_key
    transcript = aai.Transcriber().transcribe(str(video_path))
    subtitles_path.write_text(transcript.export_subtitles_srt(), encoding="utf-8")
    srt_equalizer.equalize_srt_file(str(subtitles_path), str(subtitles_path), 18)
    return subtitles_path


def run_youtube_repurpose_pipeline(
    data: dict,
    is_cancelled: Optional[Callable[[], bool]],
    on_log: Optional[Callable[[str, str], None]],
    job_id: Optional[str] = None,
    on_clip_rendered: Optional[Callable[[Path, dict], Optional[int]]] = None,
    on_clip_updated: Optional[Callable[[int, dict], None]] = None,
) -> str:
    def emit(message: str, level: str = "info") -> None:
        log(message, level)
        if on_log:
            on_log(message, level)

    def guard_cancelled() -> None:
        if is_cancelled and is_cancelled():
            raise PipelineCancelled("YouTube repurpose job was cancelled.")

    youtube_url = (data.get("youtubeUrl") or data.get("url") or "").strip()
    if not youtube_url:
        raise ValueError("youtubeUrl is required.")

    emit("[YouTube repurpose]", "info")
    emit(f"   Source: {youtube_url}", "info")
    guard_cancelled()

    source_path, source_info = download_youtube_video_with_info(
        youtube_url,
        output_dir=TEMP_DIR / "youtube-source",
    )
    uploader_name = (
        source_info.get("uploader")
        or source_info.get("channel")
        or source_info.get("creator")
        or "unknown_youtuber"
    )
    output_dir = build_repurpose_output_dir(str(uploader_name), job_id)
    output_dir.mkdir(parents=True, exist_ok=True)
    emit(f"[+] Source fetched from {uploader_name}.", "success")

    source_duration = float(source_info.get("duration") or 60)
    source_title = str(source_info.get("title") or "YouTube clip").strip()
    source_url = str(source_info.get("webpage_url") or youtube_url).strip()
    transcript_path = _find_downloaded_transcript(source_path)
    transcript = parse_vtt_transcript(transcript_path) if transcript_path else []
    content_profile = str(data.get("contentProfile") or "legacy").strip().lower()
    captions_enabled = bool(data.get("captions", True))
    if (
        content_profile == "kids"
        and captions_enabled
        and not transcript
        and os.getenv("ASSEMBLY_AI_API_KEY", "").strip()
    ):
        from kids_captions import transcribe_source_once

        emit("[+] Transcribing the source once for all Kids candidates.", "info")
        transcript = transcribe_source_once(source_path)

    selected_candidates: list[KidsCandidate] = []
    if content_profile == "kids":
        emit("[+] Analyzing Kids scene, motion, audio, and saliency signals.", "info")
        ranked_candidates = analyze_kids_candidates(
            source_path,
            source_duration=source_duration,
            candidate_pool_size=int(data.get("candidatePoolSize") or 8),
            duration_min=int(data.get("durationMin") or 20),
            duration_max=int(data.get("durationMax") or 45),
            vision_scorer=lambda sheet, candidate: _score_kids_contact_sheet(
                sheet,
                candidate,
                data.get("aiModel"),
            ),
            on_vision_error=lambda err: emit(
                "[!] OmniRoute vision scoring is unavailable: "
                f"{err}. Using local smart scoring for this job.",
                "warning",
            ),
            contact_sheet_dir=output_dir / ".contact-sheets",
            weights=dict(data.get("scoreWeights") or {}),
            caption_boundaries=[
                timestamp
                for segment in transcript
                for timestamp in (segment.start, segment.end)
            ],
            caption_segments=[
                (segment.start, segment.end, segment.text)
                for segment in transcript
            ],
        )
        selected_candidates = select_render_candidates(
            ranked_candidates,
            render_count=int(data.get("renderCount") or 4),
        )
        clip_windows = [
            ClipWindow(candidate.start, candidate.end, candidate.reason)
            for candidate in selected_candidates
        ]
        emit(
            f"[+] Ranked {len(ranked_candidates)} candidate(s); "
            f"selected {len(selected_candidates)} for review.",
            "success",
        )
    elif transcript:
        emit(f"[+] Found transcript: {transcript_path.name}", "success")
        emit("[+] Asking AI to select best moments.", "info")
    else:
        emit(
            "[!] No captions found. Falling back to evenly spaced clips.",
            "warning",
        )

    if content_profile != "kids":
        clip_windows = select_clip_windows(
            transcript=transcript,
            source_duration=source_duration,
            clip_count=int(data.get("clipCount") or 3),
            clip_duration=int(data.get("clipDuration") or 30),
            ai_model=data.get("aiModel"),
        )
        if transcript:
            emit(f"[+] Selected {len(clip_windows)} clip window(s).", "success")
    use_music = bool(data.get("useMusic", False))
    face_framing = bool(data.get("faceFraming", True))
    use_original_audio = bool(data.get("useOriginalAudio", True))
    automate_youtube_upload = (
        bool(data.get("automateYoutubeUpload", False))
        and content_profile != "kids"
    )

    rendered_paths = []
    for index, clip_window in enumerate(clip_windows, start=1):
        guard_cancelled()
        filename = f"clip_{index:03d}.mp4"
        emit(
            f"[+] Clipping {filename}: {clip_window.start}s to {clip_window.end}s.",
            "info",
        )

        subtitles_path = None
        if content_profile == "kids" and captions_enabled and transcript:
            from kids_captions import slice_transcript, write_simple_srt

            clip_transcript = slice_transcript(
                transcript,
                start=clip_window.start,
                end=clip_window.end,
            )
            if clip_transcript:
                subtitles_path = write_simple_srt(
                    clip_transcript,
                    SUBTITLES_DIR / f"{job_id or 'kids'}_{filename}.srt",
                )
        elif (
            content_profile != "kids"
            and captions_enabled
            and os.getenv("ASSEMBLY_AI_API_KEY", "").strip()
        ):
            transcript_seed_path, _method = cut_repurpose_clip(
                source_path=source_path,
                clip_window=clip_window,
                output_dir=TEMP_DIR / "youtube-subtitle-source",
                filename=filename,
                use_music=False,
                subtitles=None,
                face_framing=False,
                use_original_audio=True,
            )
            subtitles_path = _generate_subtitles_for_clip(transcript_seed_path, index)
        elif captions_enabled and not transcript:
            emit(
                "[!] ASSEMBLY_AI_API_KEY is not set. Saving this clip without subtitles.",
                "warning",
            )

        candidate = (
            selected_candidates[index - 1]
            if content_profile == "kids" and index <= len(selected_candidates)
            else None
        )
        final_path, crop_method = cut_repurpose_clip(
            source_path=source_path,
            clip_window=clip_window,
            output_dir=output_dir,
            filename=filename,
            use_music=use_music,
            subtitles=subtitles_path,
            face_framing=face_framing,
            use_original_audio=use_original_audio,
            crop_center=candidate.crop_center if candidate else None,
            crop_center_end=candidate.crop_center_end if candidate else None,
        )
        rendered_paths.append(final_path)
        emit(f"[+] Saved {filename} with {crop_method} crop.", "success")

        upload_metadata = generate_clip_upload_metadata(
            source_title=source_title,
            source_url=source_url,
            uploader_name=str(uploader_name),
            clip_window=clip_window,
            clip_number=index,
            transcript=transcript,
            ai_model=data.get("aiModel"),
        )
        clip_metadata = {
            "sourceUrl": source_url,
            "sourceVideoId": str(source_info.get("id") or ""),
            "sourceTitle": source_title,
            "sourceCreator": str(uploader_name),
            "clipNumber": index,
            "startSeconds": clip_window.start,
            "endSeconds": clip_window.end,
            "durationSeconds": clip_window.end - clip_window.start,
            "title": upload_metadata.title,
            "description": upload_metadata.description,
            "tags": upload_metadata.keywords,
            "madeForKids": bool(data.get("madeForKids", True)),
            "cropMethod": crop_method,
            "subtitlesStatus": (
                "created"
                if subtitles_path
                else "disabled"
                if not captions_enabled
                else "not_created"
            ),
            "subtitlesPath": str(subtitles_path) if subtitles_path else None,
            "musicStatus": "enabled" if use_music else "disabled",
            "originalAudio": use_original_audio,
            "uploadStatus": "queued" if automate_youtube_upload else "not_requested",
        }
        if content_profile == "kids" and candidate:
            clip_metadata.update(
                {
                    "contentProfile": "kids",
                    "profileVersion": int(data.get("profileVersion") or 1),
                    "reviewStatus": "review_pending",
                    "madeForKids": True,
                    "qualityScore": candidate.quality_score,
                    "scoreBreakdown": candidate.score_breakdown,
                    "selectionMethod": candidate.selection_method,
                    "selectionReason": candidate.reason,
                    "cropConfidence": round(candidate.crop_confidence * 100, 2),
                    "durationBand": candidate.duration_band,
                }
            )
        qa_result = run_clip_qa(
            final_path,
            clip_metadata,
            captions_enabled=captions_enabled,
        )
        clip_metadata.update(qa_result)
        if qa_result.get("qaWarnings"):
            emit(
                f"[!] Caption QA found {len(qa_result['qaWarnings'])} warning(s) for {filename}.",
                "warning",
            )
        else:
            emit(f"[+] Caption QA passed for {filename}.", "success")
        artifact_id = (
            on_clip_rendered(final_path, clip_metadata) if on_clip_rendered else None
        )

        if automate_youtube_upload:
            if artifact_id is not None and on_clip_updated:
                on_clip_updated(artifact_id, {"uploadStatus": "uploading"})
            emit(f"[+] Uploading {filename} to YouTube as public.", "info")
            uploaded_id, upload_error = _auto_upload_clip(
                final_path,
                upload_metadata,
                emit,
                made_for_kids=clip_metadata["madeForKids"],
            )
            if artifact_id is not None and on_clip_updated:
                if upload_error:
                    on_clip_updated(
                        artifact_id,
                        {
                            "uploadStatus": "failed",
                            "uploadError": upload_error,
                        },
                    )
                else:
                    upload_updates = {
                        "uploadStatus": "uploaded",
                        "uploadError": None,
                        "uploadedAt": datetime.now(timezone.utc).isoformat(),
                    }
                    if uploaded_id:
                        upload_updates.update(
                            {
                                "youtubeVideoId": uploaded_id,
                                "youtubeUrl": (
                                    "https://www.youtube.com/watch?v="
                                    f"{uploaded_id}"
                                ),
                            }
                        )
                    on_clip_updated(artifact_id, upload_updates)

    if not rendered_paths:
        raise RuntimeError("No clips were created.")

    emit(f"[+] Saved {len(rendered_paths)} clip(s) under {output_dir}", "success")
    return str(output_dir)
