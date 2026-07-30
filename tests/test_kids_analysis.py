from pathlib import Path

import kids_analysis


def _signals(start: int, end: int, score: float, fingerprint: str = ""):
    return kids_analysis.KidsCandidate(
        start=start,
        end=end,
        reason=f"candidate {start}",
        signals={
            "openingClarity": score,
            "visualEnergy": score,
            "characterFocus": score,
            "narrativeCompleteness": score,
            "loopability": score,
            "cropSafety": score,
        },
        fingerprint=fingerprint or f"{start:016x}",
    )


def test_build_candidate_windows_are_bounded_non_overlapping_and_scene_aligned():
    windows = kids_analysis.build_candidate_windows(
        duration=240,
        boundaries=[0, 18, 42, 65, 91, 118, 146, 174, 205, 240],
        interest_points=[18, 65, 118, 174, 205],
        count=8,
        duration_min=20,
        duration_max=45,
    )

    assert len(windows) == 8
    assert all(20 <= end - start <= 45 for start, end in windows)
    assert all(0 <= start < end <= 240 for start, end in windows)
    assert all(left[1] <= right[0] for left, right in zip(windows, windows[1:]))
    assert any(start in {18, 42, 65, 91, 118, 146, 174, 205} for start, _ in windows)


def test_deduplicate_candidates_removes_overlaps_and_similar_fingerprints():
    candidates = [
        _signals(0, 30, 0.9, "0000000000000000"),
        _signals(5, 35, 0.8, "ffffffffffffffff"),
        _signals(40, 70, 0.7, "0000000000000001"),
        _signals(80, 110, 0.6, "f0f0f0f0f0f0f0f0"),
    ]

    unique = kids_analysis.deduplicate_candidates(candidates)

    assert [(candidate.start, candidate.end) for candidate in unique] == [
        (0, 30),
        (80, 110),
    ]


def test_rank_candidates_combines_local_and_vision_scores():
    low_local = _signals(0, 25, 0.3)
    high_local = _signals(30, 60, 0.8)

    ranked = kids_analysis.rank_candidates(
        [low_local, high_local],
        vision_scores={
            (0, 25): {
                "openingClarity": 1.0,
                "visualEnergy": 1.0,
                "characterFocus": 1.0,
                "narrativeCompleteness": 1.0,
                "loopability": 1.0,
                "cropSafety": 1.0,
            }
        },
    )

    assert ranked[0].start == 0
    assert ranked[0].selection_method == "hybrid"
    assert 0 <= ranked[0].quality_score <= 100
    assert ranked[1].selection_method == "local_fallback"


def test_select_render_candidates_preserves_duration_diversity():
    candidates = [
        _signals(0, 22, 0.95),
        _signals(25, 48, 0.94),
        _signals(50, 81, 0.90),
        _signals(85, 120, 0.85),
        _signals(125, 168, 0.80),
    ]
    ranked = kids_analysis.rank_candidates(candidates)

    selected = kids_analysis.select_render_candidates(ranked, render_count=4)

    durations = {candidate.duration_band for candidate in selected}
    assert len(selected) == 4
    assert {"short", "medium", "long"}.issubset(durations)


def test_analyze_candidates_uses_local_fallback_when_vision_fails(
    monkeypatch,
    tmp_path,
):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"video")
    monkeypatch.setattr(
        kids_analysis,
        "extract_source_signals",
        lambda *_args, **_kwargs: kids_analysis.SourceSignals(
            boundaries=[0, 30, 60, 90, 120, 150, 180, 210, 240],
            interest_points=[15, 45, 75, 105, 135, 165, 195, 225],
            window_signals={},
            fingerprints={},
            crop_centers={},
        ),
    )
    monkeypatch.setattr(
        kids_analysis,
        "create_contact_sheet",
        lambda *_args, **_kwargs: Path(tmp_path / "sheet.jpg"),
    )

    vision_errors = []
    candidates = kids_analysis.analyze_kids_candidates(
        video,
        source_duration=240,
        candidate_pool_size=8,
        duration_min=20,
        duration_max=45,
        vision_scorer=lambda *_args: (_ for _ in ()).throw(RuntimeError("offline")),
        on_vision_error=vision_errors.append,
    )

    assert len(candidates) == 8
    assert all(candidate.selection_method == "local_fallback" for candidate in candidates)
    assert len(vision_errors) == 1
    assert str(vision_errors[0]) == "offline"


def test_analyze_candidates_aligns_windows_to_caption_boundaries(
    monkeypatch,
    tmp_path,
):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"video")
    monkeypatch.setattr(
        kids_analysis,
        "extract_source_signals",
        lambda *_args, **_kwargs: kids_analysis.SourceSignals(
            boundaries=[0, 100],
            interest_points=[],
            window_signals={},
            fingerprints={},
            crop_centers={},
        ),
    )

    candidates = kids_analysis.analyze_kids_candidates(
        video,
        source_duration=100,
        candidate_pool_size=4,
        duration_min=20,
        duration_max=30,
        caption_boundaries=[22, 47, 72],
    )

    assert sorted((item.start, item.end) for item in candidates) == [
        (0, 22),
        (22, 47),
        (47, 72),
        (72, 100),
    ]


def test_analyze_candidates_adds_transcript_phrase_signals(
    monkeypatch,
    tmp_path,
):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"video")
    monkeypatch.setattr(
        kids_analysis,
        "extract_source_signals",
        lambda *_args, **_kwargs: kids_analysis.SourceSignals(
            boundaries=[0, 30, 60],
            interest_points=[],
            window_signals={},
            fingerprints={},
            crop_centers={},
        ),
    )

    candidates = kids_analysis.analyze_kids_candidates(
        video,
        source_duration=60,
        candidate_pool_size=2,
        duration_min=20,
        duration_max=30,
        caption_segments=[(0, 20, "Sing along with me!")],
    )

    opening = next(item for item in candidates if item.start == 0)
    assert opening.signals["openingClarity"] > 0.5
    assert "Sing along with me!" in opening.reason
