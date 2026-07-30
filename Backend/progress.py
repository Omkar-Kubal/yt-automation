from typing import Optional


STAGES = [
    ("fetch", "Fetch"),
    ("analyze", "Analyze"),
    ("ai_rank", "AI Rank"),
    ("render", "Render"),
    ("caption_qa", "Caption QA"),
    ("review", "Review"),
    ("upload", "Upload"),
    ("measure", "Measure"),
]


def stage_payload(
    stage: str,
    *,
    progress_percent: Optional[float] = None,
    clip_number: Optional[int] = None,
    render_count: Optional[int] = None,
    eta_seconds: Optional[int] = None,
) -> dict:
    stage_ids = [item[0] for item in STAGES]
    normalized = stage if stage in stage_ids else "fetch"
    stage_index = stage_ids.index(normalized) + 1
    if progress_percent is None:
        progress_percent = round((stage_index / len(STAGES)) * 100, 2)
    payload = {
        "stage": normalized,
        "stageLabel": STAGES[stage_index - 1][1],
        "stageIndex": stage_index,
        "stageCount": len(STAGES),
        "progressPercent": progress_percent,
    }
    if clip_number is not None:
        payload["clipNumber"] = clip_number
    if render_count is not None:
        payload["renderCount"] = render_count
    if eta_seconds is not None:
        payload["etaSeconds"] = eta_seconds
    return payload


def infer_stage_payload(message: str) -> Optional[dict]:
    text = str(message or "").lower()
    if not text:
        return None

    stage = None
    if "upload" in text:
        stage = "upload"
    elif "analytics" in text or "measure" in text or "snapshot" in text:
        stage = "measure"
    elif "qa" in text or "caption qa" in text:
        stage = "caption_qa"
    elif "review" in text:
        stage = "review"
    elif "clipping" in text or "saved clip_" in text or "render" in text or "crop" in text:
        stage = "render"
    elif "asking ai" in text or "vision" in text or "select" in text or "rank" in text:
        stage = "ai_rank"
    elif "transcript" in text or "analyz" in text or "candidate" in text:
        stage = "analyze"
    elif "source" in text or "fetch" in text or "download" in text:
        stage = "fetch"

    if stage is None:
        return None
    payload = stage_payload(stage)

    if stage == "render":
        import re

        match = re.search(r"clip[_ ]0*(\d+)", text)
        if match:
            payload["clipNumber"] = int(match.group(1))
    return payload
