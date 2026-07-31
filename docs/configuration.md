# Configuration

MoneyPrinter reads configuration from `.env` (project root).

Use `.env.example` as your template.

## Required

| Variable | Description |
|---|---|
| `PEXELS_API_KEY` | API key used to fetch stock video clips. |

## Optional

| Variable | Description | Default |
|---|---|---|
| `AI_PROVIDER` | AI backend used for script, search-term, metadata, and Kids scoring. Use `ollama`, `omniroute`, or `gemini`. | `ollama` |
| `IMAGEMAGICK_BINARY` | Absolute path to ImageMagick executable. If empty, auto-detected from `PATH`. | auto-detect |
| `FFMPEG_BINARY` | Absolute path to FFmpeg executable. If empty, auto-detected from `PATH`. | auto-detect |
| `OLLAMA_BASE_URL` | Ollama server base URL used for model listing and chat generation. | `http://localhost:11434` |
| `OLLAMA_MODEL` | Fallback model if frontend does not send a model value. | `llama3.1:8b` |
| `OMNIROUTE_BASE_URL` | OmniRoute OpenAI-compatible base URL. For local OmniRoute use `http://localhost:20128/v1`. | `http://localhost:20128/v1` |
| `OMNIROUTE_API_KEY` | Optional OmniRoute endpoint key from the OmniRoute dashboard. | empty |
| `OMNIROUTE_MODEL` | OmniRoute model or route name. | `auto` |
| `OMNIROUTE_VISION_MODEL` | OmniRoute vision route used to score Kids candidate contact sheets. | `auto/best-vision` |
| `OMNIROUTE_TIMEOUT` | OmniRoute request timeout in seconds. | `180` |
| `OMNIROUTE_AUTOSTART` | Check and recover OmniRoute before each YouTube repurpose job. | `true` |
| `OMNIROUTE_COMMAND` | OmniRoute executable name or absolute path. | `omniroute` |
| `OMNIROUTE_STARTUP_TIMEOUT` | Maximum seconds to wait for an automatically started OmniRoute process. | `60` |
| `OMNIROUTE_HEALTH_TIMEOUT` | Timeout in seconds for each `/v1/models` health request. | `3` |
| `OMNIROUTE_STARTUP_POLL_SECONDS` | Delay between startup health checks. | `1` |
| `OMNIROUTE_RESTART_COOLDOWN` | Minimum seconds between failed automatic launch attempts. | `60` |
| `JOB_STALE_AFTER_SECONDS` | On worker startup, mark interrupted running jobs older than this many seconds as failed. | `21600` |
| `GEMINI_API_KEY` | Google Gemini API key used when `AI_PROVIDER=gemini`. | empty |
| `GEMINI_MODEL` | Gemini text model used for best-moment and metadata generation. | `gemini-flash-latest` |
| `GEMINI_VISION_MODEL` | Gemini vision model used for Kids candidate contact sheets. | `gemini-flash-latest` |
| `GEMINI_TIMEOUT` | Gemini request timeout in seconds. | `180` |
| `HEALTH_AI_CACHE_SECONDS` | Seconds to cache Gemini health checks so dashboard refreshes do not repeatedly call the API. | `300` |
| `TTS_PROVIDER` | Text-to-speech backend. Use `edge` by default or `tiktok` where TikTok is available. | `edge` |
| `EDGE_TTS_VOICE` | Microsoft Edge TTS voice used when `TTS_PROVIDER=edge`. | `en-IN-NeerjaNeural` |
| `TIKTOK_SESSION_ID` | TikTok session cookie. Only required when `TTS_PROVIDER=tiktok`. | empty |
| `ASSEMBLY_AI_API_KEY` | If set, subtitles are generated with AssemblyAI; otherwise local subtitle generation is used. | empty |
| `YOUTUBE_COOKIES_MODE` | Browser cookie mode for YouTube source downloads. Use `browser` or `off`. Public automation should leave this off unless a source requires signed-in access. | `off` |
| `YOUTUBE_COOKIES_BROWSER` | Browser used by `yt-dlp` for YouTube cookies. Supported values depend on `yt-dlp`; default local choice is Chrome. | `chrome` |
| `YOUTUBE_COOKIES_PROFILE` | Optional browser profile name/path for YouTube cookies. Leave empty for browser default. | empty |
| `YOUTUBE_COOKIES_REFRESH_INTERVAL_SECONDS` | Background YouTube cookie validation interval. | `21600` |
| `YOUTUBE_COOKIE_TEST_URL` | YouTube URL used for metadata-only cookie validation. | `https://www.youtube.com/watch?v=BaW_jenozKc` |
| `YOUTUBE_JS_RUNTIME` | Optional Node.js executable path used by `yt-dlp` for YouTube JavaScript decoding. If empty, the backend auto-detects `node` from `PATH`. | auto-detect |
| `POSTGRES_DB` | Database name for Docker Postgres service. | `moneyprinter` |
| `POSTGRES_USER` | Database user for Docker Postgres service. | `moneyprinter` |
| `POSTGRES_PASSWORD` | Database password for Docker Postgres service. | `moneyprinter` |
| `DATABASE_URL` | SQLAlchemy DSN used by API and worker (`postgresql+psycopg://...` or `sqlite:///...`). | `sqlite:///moneyprinter.db` |

## YouTube Upload

Kids jobs always render review candidates and never upload automatically.
Approve a candidate from the Dashboard to queue a public upload. Legacy jobs
retain the existing automatic-upload option.

Automatic upload is optional and requires Google Cloud OAuth credentials. Only
use it for backend flows that upload through the YouTube Data API. In the
YouTube repurpose dashboard flow, enabling `Upload Public` uploads each rendered
clip as a public YouTube video after it is saved locally.

## YouTube Source Download

The frontend now uses a YouTube video link as the primary input. Submit a video
URL and the worker will fetch it, create Shorts-style clips, keep the original
audio, optionally mix uploaded background music, and save the results under
`temp/<YouTube uploader name>/`.

The downloader requests the best available MP4 video up to 1080p and merges
audio into the source file. Final clips render as 1080x1920 Shorts with a
high-quality H.264 encode.

Every rendered clip is recorded in the database and stored under
`temp/<YouTube uploader name>/<job id>/`. The Dashboard uses the artifact
record for preview, metadata editing, upload state, retry, and safe deletion.
Starting another job no longer clears previously generated clips.

The manual download endpoint still exists for utility use. `POST
/api/download-youtube` accepts either a direct video URL or a channel URL.
Channel downloads resolve the latest videos from the channel and download the
configured count, defaulting to one video and capped at ten. It saves the lowest
MP4 format under `temp/youtube-downloads/`. This uses `yt-dlp`.

By default, downloads use `yt-dlp` browser-cookie extraction from Chrome. The
backend retries once when `yt-dlp` reports a login/cookie-style failure and runs
a lightweight validation every six hours. Check cookie health with
`GET /api/youtube-cookies/status`. Cookie values are not logged or written by
the app. The backend also enables Node.js as a `yt-dlp` JavaScript runtime when
available and permits yt-dlp's official `ejs:github` remote challenge-solver
component. This is required by videos using YouTube's current signature
challenges. Set `YOUTUBE_JS_RUNTIME` if Node is installed outside `PATH`.

Subtitles for repurposed clips use `ASSEMBLY_AI_API_KEY` when it is set. If the
key is empty, clips are still saved with original audio and optional music, and
the job log notes that subtitles were skipped. Face/motion-aware 9:16 cropping
uses OpenCV through `opencv-python-headless`. Face framing samples multiple
frames across each clip and checks frontal faces, profile faces, and upper
bodies before falling back to motion or centered 9:16 crop.

The Kids profile analyzes each source once, creates eight non-overlapping
20-45 second candidates, and ranks them using scene, motion, saliency, audio,
caption, crop-safety, and OmniRoute vision signals. Four diverse candidates
are rendered at 1080x1920. If vision scoring fails, the same job continues with
local scoring and records `selectionMethod=local_fallback`.

Downloaded VTT captions are preferred. When no VTT exists, AssemblyAI
transcribes the complete source once and the worker slices those timings into
clip-local, two-line subtitles. It does not re-transcribe each rendered clip.

## YouTube Analytics

Performance learning requires one-time Google re-consent because the OAuth
token now includes `yt-analytics.readonly`. Open Dashboard > Performance and
use **Connect** after upgrading. Uploading still works independently if an
analytics snapshot fails.

After a successful upload, the worker schedules snapshots near 24, 72, and 168
hours. Recommendations require at least 12 Kids clips with completed 72-hour
snapshots. Applying a recommendation creates a new profile version; score
weights are bounded to a 10% change and duration bounds to five seconds.

Best-moment selection uses this order:

1. `yt-dlp` downloads English captions or auto-captions when YouTube provides them.
2. If captions are found, the backend calls `generate_response()`.
3. If `AI_PROVIDER=omniroute`, that call is sent to
   `OMNIROUTE_BASE_URL/chat/completions` with `OMNIROUTE_MODEL`.
4. If `AI_PROVIDER=gemini`, text and vision calls are sent directly to Google
   Gemini using `GEMINI_API_KEY`, `GEMINI_MODEL`, and `GEMINI_VISION_MODEL`.
5. Before a repurpose job, the worker checks `OMNIROUTE_BASE_URL/models`. If
   unavailable and `OMNIROUTE_AUTOSTART=true`, it starts
   `OMNIROUTE_COMMAND --no-open` in the background and waits for the configured
   startup timeout.
6. Router health only confirms the OmniRoute server is reachable. A vision
   provider must also be configured and authenticated. If vision scoring fails,
   the job log records the provider error and uses local smart scoring.
7. If captions are missing or the AI provider remains unavailable, the worker falls back to
   evenly spaced clips so the job can still finish.

## CLI-First Codex Remote Automation

MoneyPrinter can now be operated from Codex remote without using the frontend
as a control surface. The dashboard is analysis-first; use the CLI for source
queue management, scheduled runs, preflight, generation, and automatic upload.

Common commands:

```bash
uv run python Backend/cli.py health --json
uv run python Backend/cli.py preflight --video-url "https://www.youtube.com/watch?v=..." --json
uv run python Backend/cli.py preflight --channel-url "https://www.youtube.com/@ChannelName" --json
uv run python Backend/cli.py sources add --video-url "https://www.youtube.com/watch?v=..." --label "Specific video" --json
uv run python Backend/cli.py sources add --channel-url "https://www.youtube.com/@ChannelName" --label "Kids channel" --json
uv run python Backend/cli.py sources list --json
uv run python Backend/cli.py schedule-run --preset kids-auto --json
uv run python Backend/cli.py run --channel-url "https://www.youtube.com/@ChannelName" --profile kids --auto-upload --upload-limit 1 --wait --json
```

`preflight`, `run`, and `sources add` accept `--video-url`, `--channel-url`, or
the backward-compatible `--url`. Channel inputs expand to recent channel
candidates when a preflight, run, or scheduled run starts. Scheduled runs rank
those candidates by public trend signals such as view count, upload date,
duration suitability, and source readiness before choosing one.

The CLI is self-starting. If the local Flask API or worker heartbeat is missing,
it starts `Backend/main.py` and `Backend/worker.py` in the background and writes
runtime files under `temp/.runtime/`:

- `backend.pid`
- `worker.pid`
- `backend.log`
- `worker.log`

`schedule-run --preset kids-auto` is the Codex remote entrypoint. It picks the
next enabled automation source, blocks duplicate source video IDs, records
durable progress after generation and upload jobs are queued, generates Kids
candidates, selects one QA-passing clip, uploads it publicly, confirms the
YouTube URL, and verifies analytics snapshots were scheduled. If a previous
scheduled process exited while a backend job continued, the next scheduled run
resumes the incomplete automation run before creating a new one.

CLI exit codes:

- `0`: success
- `2`: preflight or configuration blocked
- `3`: generation failed
- `4`: no uploadable QA-passing clip
- `5`: upload failed

## Notes

- AI models shown in the frontend are fetched from backend endpoint `/api/models`.
- For Ollama, pull models before use, for example:

```bash
ollama pull llama3.1:8b
```

- For OmniRoute, start OmniRoute locally, set `AI_PROVIDER=omniroute`, and use
  `OMNIROUTE_MODEL=auto` unless you want a specific route or model.
- For Gemini direct mode, set `AI_PROVIDER=gemini` and `GEMINI_API_KEY`. This
  bypasses OmniRoute routing for text and vision calls.
- OmniRoute recovery is non-blocking: a failed launch is recorded as a warning
  in the job log and processing continues with fallback clipping. In Docker,
  disable `OMNIROUTE_AUTOSTART` unless the OmniRoute CLI is installed in the
  worker container.
- If ImageMagick is not discovered automatically, set `IMAGEMAGICK_BINARY` explicitly.
- If FFmpeg is not discovered automatically, set `FFMPEG_BINARY` explicitly.
- New architecture uses a database-backed job queue. In Docker, use Postgres via `DATABASE_URL`.
- **Made for Kids** defaults on in the Create Clips workflow and is sent through
  both YouTube audience fields. Confirm it for each source before publishing.
- The Automation view is an analysis surface for source queue and CLI run
  history. Codex remote owns recurring schedule timing.
