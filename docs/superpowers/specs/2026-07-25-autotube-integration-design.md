# AutoTube Integration Design

Date: 2026-07-25

## Goal

Reuse the best parts of `D:\autotube` inside MoneyPrinter without replacing
MoneyPrinter's existing topic-to-video workflow.

The integration adds two capabilities:

1. Improve current generated Shorts by using face/motion-aware 9:16 smart crop.
2. Add a separate YouTube repurposing workflow. The first implementation turns
   an existing direct YouTube video URL into Shorts-ready clips; channel support
   is deferred until the direct URL path is stable.

## Non-Goals

- Do not copy or track `D:\autotube\cookies.txt`.
- Do not add automatic YouTube upload.
- Do not require Gemini. MoneyPrinter should use the existing AI provider
  abstraction, including OmniRoute.
- Do not add Whisper, librosa, or full audio/speech scoring in the first pass.
  Those are useful, but they increase install size and runtime risk.

## Current MoneyPrinter Flow

MoneyPrinter currently:

1. Generates a script from a topic.
2. Uses Pexels to fetch stock videos.
3. Generates TTS audio.
4. Crops and combines Pexels clips into 9:16 video.
5. Burns subtitles and writes `output.mp4`.
6. Supports manual YouTube upload.

This flow must keep working.

## AutoTube Pieces To Reuse

### Smart Crop

Source: `D:\autotube\src\clipper\smart_crop.py`

Reuse the face/motion crop algorithm, but adapt it to MoneyPrinter's utilities:

- Use `Backend/utils.py` for resolved `FFMPEG_BINARY`.
- Use MoneyPrinter logging rather than `print`.
- Keep failures non-fatal by falling back to center crop.
- Add tests for timestamp parsing and fallback behavior.

MoneyPrinter integration point:

- `Backend/video.py::combine_videos`

The current center-crop logic should become:

- smart crop enabled by default where OpenCV is available;
- center crop fallback if OpenCV import, face detection, frame read, or analysis
  fails.

### YouTube Scraper

Source: `D:\autotube\src\scraper\youtube_scraper.py`

Reuse the `yt-dlp` wrapper concept, not the exact implementation:

- Create a MoneyPrinter module for fetching direct video metadata.
- Create a MoneyPrinter module for downloading source videos.
- Support channel URLs later, but the first implementation should prioritize
  direct video URLs because they are easier to validate and safer to test.
- Optional cookies should be configured by `YOUTUBE_COOKIES_FILE` in `.env`.
  The app must never assume or copy `cookies.txt`.

### Clip Analyzer

Source: `D:\autotube\src\ai\gemini_analyzer.py`

Reuse the prompt structure and JSON response shape, but replace Gemini calls
with MoneyPrinter's `Backend/gpt.py::generate_response`.

Expected output shape:

```json
{
  "clips": [
    {
      "start": "02:30",
      "end": "02:55",
      "reason": "Strong hook and self-contained payoff."
    }
  ]
}
```

The parser should:

- accept JSON object responses with `clips`;
- tolerate markdown fences by extracting the JSON object;
- validate timestamps;
- discard invalid clips;
- raise a clear error when no valid clips remain.

### Clip Selector

Source: `D:\autotube\src\clipper\smart_selector.py`

Reuse the lightweight parts in the first pass:

- duration scoring;
- viral keyword scoring;
- early-position bonus;
- overlap removal.

Do not include audio, visual, or speech analyzers in the first pass. They require
`librosa`, `opencv-python`, and `openai-whisper`. OpenCV is already needed for
smart crop, but Whisper/librosa are intentionally deferred.

### FFmpeg Cutter

Source: `D:\autotube\src\clipper\ffmpeg_cutter.py`

Reuse the clip-cutting behavior as a backend module:

- Cut selected timestamp ranges from a downloaded YouTube source video.
- Apply smart crop filter for 9:16 output.
- Write each clip into a job-specific output directory under `temp/` or a new
  ignored `output/repurposed/` directory.
- Emit one job log per produced clip.

## Backend Design

### New Payload Shape

Extend `/api/generate` payload with an optional generation mode:

```json
{
  "mode": "topic",
  "videoSubject": "AI business ideas"
}
```

```json
{
  "mode": "repurpose",
  "youtubeUrl": "https://youtu.be/VIDEO_ID",
  "clipsPerVideo": 3,
  "maxClipDuration": 60,
  "contentNiche": "general"
}
```

If `mode` is omitted, default to `topic` for backward compatibility.

### Pipeline Routing

Add a small router in `Backend/pipeline.py`:

- `mode=topic` uses existing `run_generation_pipeline`.
- `mode=repurpose` uses new `run_repurpose_pipeline`.

The worker should not need a separate queue.

### New Modules

Proposed backend modules:

- `Backend/smart_crop.py`: smart crop analysis and FFmpeg filter generation.
- `Backend/youtube_source.py`: `yt-dlp` metadata/download helpers.
- `Backend/clip_analyzer.py`: AI timestamp selection using current provider.
- `Backend/clip_selector.py`: scoring and overlap removal.
- `Backend/clip_cutter.py`: FFmpeg clip extraction to 9:16.
- `Backend/repurpose_pipeline.py`: orchestration for YouTube URL repurposing.

Keep these modules small. Do not put the whole AutoTube flow into one large
file.

## Frontend Design

Add a mode selector near the main subject input:

- `Generate From Topic`
- `Repurpose YouTube`

When `Generate From Topic` is selected:

- show the existing topic form;
- keep current behavior.

When `Repurpose YouTube` is selected:

- show `YouTube URL`;
- show `clips per video`;
- show `max clip duration`;
- show `content niche`;
- hide topic-only fields that do not apply, such as TTS voice and paragraph
  count.

The status/log viewer remains shared.

## Dependencies

Add these dependencies:

- `yt-dlp`
- `opencv-python`

Do not add these in the first pass:

- `openai-whisper`
- `librosa`
- `soundfile`
- `google-genai`

## Security

- Do not copy `D:\autotube\cookies.txt`.
- Add `YOUTUBE_COOKIES_FILE` to `.env.example` as an optional path.
- Ensure `cookies.txt`, `*.cookies.txt`, and similar cookie files are ignored.
- Do not log cookie file contents or full auth headers.

## Error Handling

Repurpose jobs should fail with user-safe messages:

- missing `yt-dlp`;
- invalid YouTube URL;
- YouTube download failure;
- no valid AI-selected clips;
- FFmpeg cut failure.

Each failure should be recorded as a job event so the frontend log viewer shows
the reason.

## Testing

Add tests before implementation changes:

- direct YouTube URL validation and video ID extraction;
- AI clip response parsing, including fenced JSON;
- invalid timestamp rejection;
- overlap removal;
- FFmpeg command construction uses `FFMPEG_BINARY`;
- pipeline mode routing preserves default `topic` behavior;
- `/api/generate` accepts both old payloads and repurpose payloads.

Avoid network tests in unit tests. Mock `yt-dlp`, AI responses, and FFmpeg
processes at the subprocess boundary.

## Implementation Phases

### Phase 1: Smart Crop For Existing Topic Generation

Implement `Backend/smart_crop.py` and integrate it into `combine_videos`.
This improves existing output quality without changing the user workflow.

### Phase 2: Backend Repurpose Pipeline

Add YouTube URL processing, clip analysis, selection, and FFmpeg cutting.
Expose it through the existing job queue.

### Phase 3: Frontend Repurpose Mode

Add the mode selector and conditional fields. Keep the first screen functional,
not a separate landing page.

### Phase 4: Optional Enhancements

After basic repurposing works, consider:

- channel URL support;
- audio scoring with librosa;
- speech scoring with Whisper;
- clip gallery/download links in the frontend.

## Acceptance Criteria

- Existing topic generation still queues and runs through the same API payload.
- Smart crop has center-crop fallback and does not crash generation.
- Repurpose mode accepts a direct YouTube URL and produces one or more 9:16 MP4
  clips.
- No cookies or session files are copied into the repo.
- Tests cover parser, selector, mode routing, and command construction.
- Documentation explains the two modes and required dependencies.
