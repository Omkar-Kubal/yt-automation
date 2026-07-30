from pathlib import Path

import kids_captions
from youtube_repurpose import TranscriptSegment


def test_slice_transcript_shifts_segments_to_clip_time():
    sliced = kids_captions.slice_transcript(
        [
            TranscriptSegment(10, 14, "Before and inside"),
            TranscriptSegment(20, 24, "Inside the clip"),
            TranscriptSegment(40, 44, "After"),
        ],
        start=12,
        end=35,
    )

    assert sliced == [
        TranscriptSegment(0, 2, "Before and inside"),
        TranscriptSegment(8, 12, "Inside the clip"),
    ]


def test_write_simple_srt_limits_each_cue_to_two_lines(tmp_path):
    destination = tmp_path / "clip.srt"
    segments = [
        TranscriptSegment(
            0,
            4,
            "One two three four five six seven eight nine ten eleven twelve",
        )
    ]

    kids_captions.write_simple_srt(segments, destination, line_width=18)

    content = destination.read_text(encoding="utf-8")
    blocks = content.strip().split("\n\n")
    assert all(len(block.splitlines()[2:]) <= 2 for block in blocks)
    assert "twelve" in content
    assert destination == Path(destination)


def test_transcribe_source_returns_word_timed_segments(monkeypatch, tmp_path):
    class Word:
        def __init__(self, start, end, text):
            self.start = start
            self.end = end
            self.text = text

    class Transcript:
        words = [Word(1000, 1800, "Hello"), Word(1800, 2600, "world")]

    class Transcriber:
        def transcribe(self, _path):
            return Transcript()

    monkeypatch.setenv("ASSEMBLY_AI_API_KEY", "configured")
    monkeypatch.setattr(kids_captions.aai, "Transcriber", Transcriber)
    source = tmp_path / "source.mp4"
    source.write_bytes(b"video")

    segments = kids_captions.transcribe_source_once(source)

    assert segments == [TranscriptSegment(1, 3, "Hello world")]
