# Troubleshooting

## No AI models in dropdown

- If `AI_PROVIDER=ollama`, ensure Ollama is running: `ollama serve`.
- If `AI_PROVIDER=ollama`, ensure at least one model exists: `ollama list`.
- Pull an Ollama model if needed: `ollama pull llama3.1:8b`.
- If `AI_PROVIDER=omniroute`, ensure OmniRoute is running locally.
- Verify backend can reach the configured provider URL in `.env`.

## OmniRoute is unavailable during clipping

- The worker automatically checks `OMNIROUTE_BASE_URL/models` before each
  YouTube repurpose job.
- With `OMNIROUTE_AUTOSTART=true`, it launches `omniroute --no-open` and waits
  up to `OMNIROUTE_STARTUP_TIMEOUT` seconds.
- If startup fails, the job continues and records
  `Continuing with fallback clipping` as a warning. The next job retries after
  `OMNIROUTE_RESTART_COOLDOWN` seconds.
- Run `omniroute --no-open` manually to inspect startup errors, or set
  `OMNIROUTE_COMMAND` to the absolute executable path when it is not in `PATH`.
- In Docker, set `OMNIROUTE_AUTOSTART=false` unless OmniRoute is installed
  inside the worker container; point `OMNIROUTE_BASE_URL` at the separately
  running gateway instead.

## Frontend cannot connect to backend

- Confirm backend is running on port `8080`
- Confirm frontend is opened from local server (for example `python3 -m http.server`)
- Check browser console/network for `/api/generate` or `/api/models` failures

## ImageMagick not detected

- Install ImageMagick and ensure executable is on `PATH`
- Or set explicit path in `.env`, for example:

```env
IMAGEMAGICK_BINARY="/usr/local/bin/magick"
```

Windows example:

```env
IMAGEMAGICK_BINARY="C:\\Program Files\\ImageMagick-7.1.1-Q16-HDRI\\magick.exe"
```

## No stock videos found

- Verify `PEXELS_API_KEY` is valid
- Try a broader video subject
- Retry generation; stock results vary by query

## Subtitles fail

- If using AssemblyAI, verify `ASSEMBLY_AI_API_KEY`
- If not using AssemblyAI, local subtitle generation should still work

## Text-to-speech fails

- The default `TTS_PROVIDER=edge` does not require TikTok.
- Verify your machine can reach Microsoft Edge TTS endpoints.
- If you set `TTS_PROVIDER=tiktok`, verify `TIKTOK_SESSION_ID`.

## YouTube upload skipped

- If you want manual upload, no fix is needed. Open
  [YouTube Studio](https://studio.youtube.com/) and upload `output.mp4` from
  the project root.
- If you want automatic upload, place `client_secret.json` inside `Backend/`.
- For automatic upload, enable the required YouTube scopes and OAuth consent in Google Cloud.

## YouTube source download cookie error

- Check cookie health: `curl http://localhost:8080/api/youtube-cookies/status`.
- If the message says Chrome cookies cannot be read, sign in to YouTube in
  Chrome, close Chrome, then retry the download.
- If you use another browser, set `YOUTUBE_COOKIES_BROWSER=edge` or another
  browser supported by `yt-dlp`.
- To disable browser cookies for public-video downloads, set
  `YOUTUBE_COOKIES_MODE=off`.

## YouTube source download HTTP 403

- Install Node.js or set `YOUTUBE_JS_RUNTIME` to your `node.exe` path. `yt-dlp`
  uses it to decode some YouTube player JavaScript before downloading streams.
- Confirm FFmpeg is configured with `FFMPEG_BINARY` when downloading 1080p
  separate video/audio formats.
- Retry the job after restarting the worker so it reloads `.env`.
