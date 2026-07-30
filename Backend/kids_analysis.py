import math
import os
import subprocess

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Optional


SCORE_KEYS = (
    "openingClarity",
    "visualEnergy",
    "characterFocus",
    "narrativeCompleteness",
    "loopability",
    "cropSafety",
)
DEFAULT_SCORE_WEIGHTS = {key: 1 / len(SCORE_KEYS) for key in SCORE_KEYS}


@dataclass
class SourceSignals:
    boundaries: list[float]
    interest_points: list[float]
    window_signals: dict[tuple[int, int], dict[str, float]]
    fingerprints: dict[tuple[int, int], str]
    crop_centers: dict[tuple[int, int], float]
    sample_times: list[float] = field(default_factory=list)
    motion_values: list[float] = field(default_factory=list)
    scene_values: list[float] = field(default_factory=list)
    saliency_values: list[float] = field(default_factory=list)
    frame_hashes: list[int] = field(default_factory=list)
    audio_times: list[float] = field(default_factory=list)
    audio_values: list[float] = field(default_factory=list)
    crop_positions: list[float] = field(default_factory=list)


@dataclass
class KidsCandidate:
    start: int
    end: int
    reason: str
    signals: dict[str, float]
    fingerprint: str
    crop_center: float = 0.5
    crop_center_end: float = 0.5
    crop_confidence: float = 0.0
    quality_score: float = 0.0
    score_breakdown: dict[str, float] = field(default_factory=dict)
    selection_method: str = "local_fallback"

    @property
    def duration(self) -> int:
        return self.end - self.start

    @property
    def duration_band(self) -> str:
        if self.duration <= 25:
            return "short"
        if self.duration <= 37:
            return "medium"
        return "long"


def _clamp_score(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _nearest_boundary(
    boundaries: list[float],
    target: float,
    lower: float,
    upper: float,
) -> float:
    candidates = [value for value in boundaries if lower <= value <= upper]
    return min(candidates, key=lambda value: abs(value - target)) if candidates else target


def build_candidate_windows(
    *,
    duration: float,
    boundaries: list[float],
    interest_points: list[float],
    count: int,
    duration_min: int,
    duration_max: int,
) -> list[tuple[int, int]]:
    safe_duration = max(1, int(duration))
    safe_min = max(5, int(duration_min))
    safe_max = max(safe_min, int(duration_max))
    possible_count = max(1, safe_duration // safe_min)
    safe_count = max(1, min(int(count), possible_count))
    slot_size = safe_duration / safe_count
    target_duration = min(safe_max, max(safe_min, int(round(slot_size))))
    anchors = sorted(
        {
            0.0,
            float(safe_duration),
            *[float(value) for value in boundaries],
            *[float(value) for value in interest_points],
        }
    )

    windows: list[tuple[int, int]] = []
    previous_end = 0
    for index in range(safe_count):
        slot_start = index * slot_size
        slot_end = (index + 1) * slot_size
        latest_start = max(previous_end, safe_duration - ((safe_count - index) * safe_min))
        start_target = max(previous_end, slot_start)
        start = int(
            round(
                _nearest_boundary(
                    anchors,
                    start_target,
                    previous_end,
                    min(slot_end, latest_start + max(0, slot_size - safe_min)),
                )
            )
        )
        start = max(previous_end, min(start, safe_duration - safe_min))
        remaining_windows = safe_count - index - 1
        latest_end = safe_duration - (remaining_windows * safe_min)
        desired_end = min(start + target_duration, latest_end)
        end = int(
            round(
                _nearest_boundary(
                    anchors,
                    desired_end,
                    start + safe_min,
                    min(start + safe_max, latest_end),
                )
            )
        )
        end = max(start + safe_min, min(end, start + safe_max, latest_end))
        windows.append((start, end))
        previous_end = end

    return windows


def _fingerprint_distance(left: str, right: str) -> int:
    try:
        return (int(left, 16) ^ int(right, 16)).bit_count()
    except (TypeError, ValueError):
        return 64


def _overlap_ratio(left: KidsCandidate, right: KidsCandidate) -> float:
    overlap = max(0, min(left.end, right.end) - max(left.start, right.start))
    return overlap / max(1, min(left.duration, right.duration))


def deduplicate_candidates(
    candidates: list[KidsCandidate],
    *,
    overlap_threshold: float = 0.35,
    fingerprint_threshold: int = 4,
) -> list[KidsCandidate]:
    unique: list[KidsCandidate] = []
    for candidate in candidates:
        if any(
            _overlap_ratio(candidate, existing) >= overlap_threshold
            or (
                candidate.fingerprint
                and existing.fingerprint
                and _fingerprint_distance(candidate.fingerprint, existing.fingerprint)
                <= fingerprint_threshold
            )
            for existing in unique
        ):
            continue
        unique.append(candidate)
    return unique


def rank_candidates(
    candidates: list[KidsCandidate],
    *,
    vision_scores: Optional[dict[tuple[int, int], dict[str, float]]] = None,
    weights: Optional[dict[str, float]] = None,
) -> list[KidsCandidate]:
    active_weights = weights or DEFAULT_SCORE_WEIGHTS
    total_weight = sum(max(0.0, active_weights.get(key, 0.0)) for key in SCORE_KEYS) or 1.0
    ranked: list[KidsCandidate] = []

    for candidate in candidates:
        local = {
            key: _clamp_score(candidate.signals.get(key, 0.5)) for key in SCORE_KEYS
        }
        vision = (vision_scores or {}).get((candidate.start, candidate.end))
        if vision:
            combined = {
                key: (local[key] * 0.25)
                + (_clamp_score(vision.get(key, local[key])) * 0.75)
                for key in SCORE_KEYS
            }
            method = "hybrid"
        else:
            combined = local
            method = "local_fallback"
        score = sum(
            combined[key] * max(0.0, active_weights.get(key, 0.0))
            for key in SCORE_KEYS
        ) / total_weight
        ranked.append(
            replace(
                candidate,
                quality_score=round(score * 100, 2),
                score_breakdown={
                    key: round(value * 100, 2) for key, value in combined.items()
                },
                selection_method=method,
            )
        )

    return sorted(ranked, key=lambda candidate: candidate.quality_score, reverse=True)


def select_render_candidates(
    candidates: list[KidsCandidate],
    *,
    render_count: int,
) -> list[KidsCandidate]:
    target = max(1, min(int(render_count), len(candidates)))
    selected: list[KidsCandidate] = []
    for band in ("short", "medium", "long"):
        match = next(
            (
                candidate
                for candidate in candidates
                if candidate.duration_band == band and candidate not in selected
            ),
            None,
        )
        if match and len(selected) < target:
            selected.append(match)
    for candidate in candidates:
        if len(selected) >= target:
            break
        if candidate not in selected:
            selected.append(candidate)
    return sorted(selected, key=lambda candidate: candidate.quality_score, reverse=True)


def _average_hash(gray_frame) -> int:
    import cv2
    import numpy as np

    resized = cv2.resize(gray_frame, (8, 8), interpolation=cv2.INTER_AREA)
    return int(
        "".join("1" if value >= resized.mean() else "0" for value in resized.flat),
        2,
    )


def _normalize(values: list[float]) -> list[float]:
    if not values:
        return []
    low = min(values)
    high = max(values)
    if math.isclose(low, high):
        return [0.5 for _value in values]
    return [(value - low) / (high - low) for value in values]


def _extract_audio_energy(video_path: Path) -> tuple[list[float], list[float]]:
    import numpy as np

    ffmpeg = os.getenv("FFMPEG_BINARY", "ffmpeg")
    result = subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-i",
            str(video_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "8000",
            "-f",
            "s16le",
            "-",
        ],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0 or not result.stdout:
        return [], []
    samples = np.frombuffer(result.stdout, dtype=np.int16).astype(np.float32)
    chunk_size = 4000
    energies = [
        float(np.sqrt(np.mean(np.square(samples[index : index + chunk_size]))))
        for index in range(0, len(samples), chunk_size)
        if len(samples[index : index + chunk_size])
    ]
    return [index * 0.5 for index in range(len(energies))], _normalize(energies)


def extract_source_signals(
    video_path: str | Path,
    *,
    source_duration: float,
) -> SourceSignals:
    import cv2
    import numpy as np

    path = Path(video_path)
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return SourceSignals(
            boundaries=[0, source_duration],
            interest_points=[],
            window_signals={},
            fingerprints={},
            crop_centers={},
        )

    sample_step = max(0.5, source_duration / 240)
    sample_times: list[float] = []
    motion_values: list[float] = []
    scene_values: list[float] = []
    saliency_values: list[float] = []
    frame_hashes: list[int] = []
    crop_positions: list[float] = []
    previous = None
    current = 0.0
    try:
        while current < source_duration:
            cap.set(cv2.CAP_PROP_POS_MSEC, current * 1000)
            ok, frame = cap.read()
            if not ok:
                current += sample_step
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            small = cv2.resize(gray, (96, 54), interpolation=cv2.INTER_AREA)
            if previous is None:
                motion = 0.0
                scene = 0.0
            else:
                difference = cv2.absdiff(previous, small)
                motion = float(difference.mean())
                scene = float(np.percentile(difference, 90))
            gradient = cv2.Laplacian(small, cv2.CV_32F)
            saliency = np.abs(gradient)
            moments = cv2.moments(saliency)
            crop_center = (
                moments["m10"] / moments["m00"] / small.shape[1]
                if moments["m00"] > 0
                else 0.5
            )
            sample_times.append(current)
            motion_values.append(motion)
            scene_values.append(scene)
            saliency_values.append(float(saliency.mean()))
            crop_positions.append(max(0.2, min(0.8, float(crop_center))))
            frame_hashes.append(_average_hash(small))
            previous = small
            current += sample_step
    finally:
        cap.release()

    normalized_motion = _normalize(motion_values)
    normalized_scene = _normalize(scene_values)
    normalized_saliency = _normalize(saliency_values)
    audio_times, audio_values = _extract_audio_energy(path)
    scene_cut_threshold = 0.75
    boundaries = [0.0]
    for index, score in enumerate(normalized_scene):
        timestamp = sample_times[index]
        if score >= scene_cut_threshold and timestamp - boundaries[-1] >= 2:
            boundaries.append(timestamp)
    boundaries.append(float(source_duration))
    interest = sorted(
        sample_times,
        key=lambda timestamp: (
            normalized_motion[sample_times.index(timestamp)]
            + normalized_scene[sample_times.index(timestamp)]
        ),
        reverse=True,
    )[:32]

    signals = SourceSignals(
        boundaries=sorted(set(boundaries)),
        interest_points=sorted(interest),
        window_signals={},
        fingerprints={},
        crop_centers={},
        sample_times=sample_times,
        motion_values=normalized_motion,
        scene_values=normalized_scene,
        saliency_values=normalized_saliency,
        frame_hashes=frame_hashes,
        audio_times=audio_times,
        audio_values=audio_values,
        crop_positions=crop_positions,
    )
    return signals


def _window_average(times: list[float], values: list[float], start: int, end: int) -> float:
    matches = [value for time_value, value in zip(times, values) if start <= time_value <= end]
    return sum(matches) / len(matches) if matches else 0.5


def _candidate_from_signals(
    source: SourceSignals,
    start: int,
    end: int,
) -> KidsCandidate:
    motion = _window_average(source.sample_times, source.motion_values, start, end)
    scene = _window_average(source.sample_times, source.scene_values, start, end)
    saliency = _window_average(source.sample_times, source.saliency_values, start, end)
    audio = _window_average(source.audio_times, source.audio_values, start, end)
    hashes = [
        value
        for timestamp, value in zip(source.sample_times, source.frame_hashes)
        if start <= timestamp <= end
    ]
    fingerprint = f"{hashes[len(hashes) // 2] if hashes else 0:016x}"
    loopability = (
        1 - min(1.0, (hashes[0] ^ hashes[-1]).bit_count() / 64)
        if len(hashes) > 1
        else 0.5
    )
    crop_samples = source.crop_positions
    crop_center = _window_average(source.sample_times, crop_samples, start, end)
    matching_crop_samples = [
        value
        for timestamp, value in zip(source.sample_times, crop_samples)
        if start <= timestamp <= end
    ]
    crop_center_start = (
        sum(matching_crop_samples[: max(1, len(matching_crop_samples) // 3)])
        / max(1, len(matching_crop_samples[: max(1, len(matching_crop_samples) // 3)]))
        if matching_crop_samples
        else crop_center
    )
    crop_center_end = (
        sum(matching_crop_samples[-max(1, len(matching_crop_samples) // 3) :])
        / max(1, len(matching_crop_samples[-max(1, len(matching_crop_samples) // 3) :]))
        if matching_crop_samples
        else crop_center
    )
    crop_confidence = min(1.0, saliency * 1.5)
    completeness = 1.0 if any(abs(end - boundary) <= 2 for boundary in source.boundaries) else 0.65
    return KidsCandidate(
        start=start,
        end=end,
        reason="Strong visual and audio activity aligned to scene boundaries",
        signals={
            "openingClarity": max(scene, audio),
            "visualEnergy": (motion + scene + audio) / 3,
            "characterFocus": saliency,
            "narrativeCompleteness": completeness,
            "loopability": loopability,
            "cropSafety": 1 - abs(crop_center - 0.5),
        },
        fingerprint=fingerprint,
        crop_center=crop_center_start,
        crop_center_end=crop_center_end,
        crop_confidence=crop_confidence,
    )


def create_contact_sheet(
    video_path: str | Path,
    candidate: KidsCandidate,
    output_dir: str | Path,
) -> Optional[Path]:
    import cv2
    import numpy as np

    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(video_path))
    frames = []
    try:
        for index in range(6):
            timestamp = candidate.start + ((candidate.duration * index) / 5)
            cap.set(cv2.CAP_PROP_POS_MSEC, timestamp * 1000)
            ok, frame = cap.read()
            if not ok:
                continue
            frames.append(cv2.resize(frame, (240, 135), interpolation=cv2.INTER_AREA))
    finally:
        cap.release()
    if not frames:
        return None
    while len(frames) < 6:
        frames.append(frames[-1].copy())
    sheet = np.vstack([np.hstack(frames[:3]), np.hstack(frames[3:6])])
    output_path = destination / f"candidate_{candidate.start}_{candidate.end}.jpg"
    return output_path if cv2.imwrite(str(output_path), sheet) else None


def analyze_kids_candidates(
    video_path: str | Path,
    *,
    source_duration: float,
    candidate_pool_size: int = 8,
    duration_min: int = 20,
    duration_max: int = 45,
    vision_scorer: Optional[
        Callable[[Optional[Path], KidsCandidate], dict[str, float]]
    ] = None,
    on_vision_error: Optional[Callable[[Exception], None]] = None,
    contact_sheet_dir: Optional[str | Path] = None,
    weights: Optional[dict[str, float]] = None,
    caption_boundaries: Optional[list[float]] = None,
    caption_segments: Optional[list[tuple[float, float, str]]] = None,
) -> list[KidsCandidate]:
    source = extract_source_signals(video_path, source_duration=source_duration)
    transcript_boundaries = [
        timestamp
        for start, end, _text in (caption_segments or [])
        for timestamp in (start, end)
    ]
    aligned_boundaries = sorted(
        {
            *source.boundaries,
            *[
                float(value)
                for value in [*(caption_boundaries or []), *transcript_boundaries]
                if 0 <= float(value) <= source_duration
            ],
        }
    )
    windows = build_candidate_windows(
        duration=source_duration,
        boundaries=aligned_boundaries,
        interest_points=source.interest_points,
        count=candidate_pool_size,
        duration_min=duration_min,
        duration_max=duration_max,
    )
    candidates = [
        _candidate_from_signals(source, start, end) for start, end in windows
    ]
    for candidate in candidates:
        overlapping = [
            (start, end, text.strip())
            for start, end, text in (caption_segments or [])
            if text.strip() and start < candidate.end and end > candidate.start
        ]
        if not overlapping:
            continue
        phrase = " ".join(item[2] for item in overlapping)
        opening_phrase = next(
            (
                text
                for start, _end, text in overlapping
                if start <= candidate.start + 3
            ),
            "",
        )
        if opening_phrase:
            phrase_score = min(
                1.0,
                0.6
                + min(len(opening_phrase), 80) / 200
                + (0.1 if opening_phrase.endswith(("!", "?")) else 0),
            )
            candidate.signals["openingClarity"] = max(
                candidate.signals["openingClarity"],
                phrase_score,
            )
        if phrase.rstrip().endswith((".", "!", "?")):
            candidate.signals["narrativeCompleteness"] = max(
                candidate.signals["narrativeCompleteness"],
                0.8,
            )
        candidate.reason = f"Transcript phrase: {phrase[:160]}"
    unique = deduplicate_candidates(candidates)
    if len(unique) < min(candidate_pool_size, len(candidates)):
        unique = candidates

    vision_scores: dict[tuple[int, int], dict[str, float]] = {}
    reported_vision_error = False
    if vision_scorer:
        output_dir = contact_sheet_dir or Path(video_path).parent / "contact-sheets"
        for candidate in unique:
            sheet = create_contact_sheet(video_path, candidate, output_dir)
            try:
                vision_scores[(candidate.start, candidate.end)] = vision_scorer(
                    sheet,
                    candidate,
                )
            except Exception as err:
                if on_vision_error and not reported_vision_error:
                    on_vision_error(err)
                    reported_vision_error = True
                continue

    return rank_candidates(unique, vision_scores=vision_scores, weights=weights)
