import math
import os
import textwrap

from pathlib import Path

import assemblyai as aai

from youtube_repurpose import TranscriptSegment


def slice_transcript(
    transcript: list[TranscriptSegment],
    *,
    start: int,
    end: int,
) -> list[TranscriptSegment]:
    sliced = []
    for segment in transcript:
        if segment.end <= start or segment.start >= end:
            continue
        sliced.append(
            TranscriptSegment(
                start=max(0, int(segment.start - start)),
                end=max(1, int(min(segment.end, end) - start)),
                text=segment.text,
            )
        )
    return sliced


def _format_srt_timestamp(seconds: float) -> str:
    milliseconds = max(0, int(round(seconds * 1000)))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{millis:03}"


def _split_words(text: str, maximum_characters: int) -> list[str]:
    words = text.split()
    chunks: list[str] = []
    current: list[str] = []
    for word in words:
        candidate = " ".join([*current, word])
        if current and len(candidate) > maximum_characters:
            chunks.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        chunks.append(" ".join(current))
    return chunks or [text]


def write_simple_srt(
    transcript: list[TranscriptSegment],
    destination: str | Path,
    *,
    line_width: int = 28,
) -> Path:
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    cues: list[tuple[float, float, str]] = []
    for segment in transcript:
        chunks = _split_words(segment.text.strip(), max(8, line_width * 2))
        duration = max(1, segment.end - segment.start)
        chunk_duration = duration / len(chunks)
        for index, chunk in enumerate(chunks):
            cue_start = segment.start + (index * chunk_duration)
            cue_end = min(segment.end, cue_start + chunk_duration)
            lines = textwrap.wrap(
                chunk,
                width=max(8, line_width),
                break_long_words=False,
                break_on_hyphens=False,
            )
            if len(lines) > 2:
                lines = [lines[0], " ".join(lines[1:])]
            cues.append((cue_start, cue_end, "\n".join(lines)))

    blocks = [
        (
            f"{index}\n"
            f"{_format_srt_timestamp(start)} --> {_format_srt_timestamp(end)}\n"
            f"{text}"
        )
        for index, (start, end, text) in enumerate(cues, start=1)
    ]
    path.write_text("\n\n".join(blocks) + ("\n" if blocks else ""), encoding="utf-8")
    return path


def transcribe_source_once(video_path: str | Path) -> list[TranscriptSegment]:
    api_key = os.getenv("ASSEMBLY_AI_API_KEY", "").strip()
    if not api_key:
        return []
    aai.settings.api_key = api_key
    transcript = aai.Transcriber().transcribe(str(video_path))
    words = list(getattr(transcript, "words", None) or [])
    if not words:
        return []

    segments: list[TranscriptSegment] = []
    current_words = []
    segment_start = None
    segment_end = None
    for word in words:
        word_start = int(getattr(word, "start", 0))
        word_end = int(getattr(word, "end", word_start))
        text = str(getattr(word, "text", "")).strip()
        if not text:
            continue
        gap = word_start - (segment_end if segment_end is not None else word_start)
        if current_words and (len(current_words) >= 10 or gap > 700):
            segments.append(
                TranscriptSegment(
                    start=int((segment_start or 0) // 1000),
                    end=max(1, int(math.ceil((segment_end or 0) / 1000))),
                    text=" ".join(current_words),
                )
            )
            current_words = []
            segment_start = None
        if segment_start is None:
            segment_start = word_start
        segment_end = word_end
        current_words.append(text)

    if current_words:
        segments.append(
            TranscriptSegment(
                start=int((segment_start or 0) // 1000),
                end=max(1, int(math.ceil((segment_end or 0) / 1000))),
                text=" ".join(current_words),
            )
        )
    return segments
