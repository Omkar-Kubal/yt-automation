# Quickstart

Run MoneyPrinter locally to repurpose YouTube videos into Shorts-style clips.

## 1) Clone repository

```bash
git clone https://github.com/FujiwaraChoki/MoneyPrinter.git
cd MoneyPrinter
```

## 2) Quick setup (recommended)

Run the interactive setup script:

```bash
./setup.sh
```

This script checks dependencies, sets up `.env`, installs Python packages with `uv`, and can optionally pull an Ollama model.

## 3) Manual setup

Use this path if you prefer to run each step yourself.

### Prerequisites

- Python 3.11+
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- FFmpeg
- ImageMagick
- Ollama or OmniRoute

### Install and create env file

```bash
uv sync
cp .env.example .env
```

Windows PowerShell for `.env` copy:

```powershell
Copy-Item .env.example .env
```

## 4) Configure environment

Set required values in `.env`:

- `PEXELS_API_KEY`

See [Configuration](configuration.md) for all variables.

TikTok is not required when `TTS_PROVIDER=edge`, which is the default.

## Optional: Run tests

```bash
uv sync --group dev
uv run pytest
```

## 5) Start your AI provider

For local Ollama:

```bash
ollama serve
ollama pull llama3.1:8b
```

If Ollama runs on another machine/port, set `OLLAMA_BASE_URL` in `.env`.

For OmniRoute, start OmniRoute locally and set:

```env
AI_PROVIDER="omniroute"
OMNIROUTE_BASE_URL="http://localhost:20128/v1"
OMNIROUTE_MODEL="auto"
```

## 6) Run backend

```bash
uv run python Backend/main.py
```

## 7) Run worker

In a new terminal:

```bash
uv run python Backend/worker.py
```

## 8) Run frontend

In a new terminal:

```bash
cd Frontend
python3 -m http.server 3000
```

Open `http://localhost:3000`.

## 9) Use the dashboard

The frontend opens on **Dashboard**, which lists every stored clip and its
upload state.

1. Open **Create Clips**.
2. Enter a YouTube video link.
3. Keep the **Kids Shorts** preset to analyze eight smart candidates and render
   the strongest four in the 20-45 second range.
4. Choose framing, captions, original audio, and optional background music.
5. Click **Generate clips** and follow the persisted job output.

Output folder: `temp/<YouTube uploader name>/<job id>/`.

## 10) Review and upload

1. Wait for generation to finish.
2. Return to **Dashboard**.
3. Preview a candidate and edit its title, description, or tags.
4. Reject it, or click **Approve & Upload Public**.

Dashboard uploads require Google OAuth. Downloading a clip and uploading it
yourself through [YouTube Studio](https://studio.youtube.com/) remains the
no-cloud fallback.

Place `client_secret.json` in `Backend/`, then enable `Upload Public` under
the Create Clips publishing settings. The first upload opens a Google OAuth
consent flow; after approval, the worker uploads each saved clip publicly.

Open the **Performance** tab and reconnect Google once to grant the
`yt-analytics.readonly` scope. The worker then captures 24-hour, 72-hour, and
7-day performance snapshots without blocking generation or upload jobs.
