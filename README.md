# Ra Tuberunner Documentaries

A toolkit for researching, writing and producing documentary YouTube videos (long-form and Shorts): true stories told like an archival case file, built in code with Remotion. Split from `ra-tuberunner` (movie recaps) on 2026-12-11.

Start with [AGENTS.md](AGENTS.md) for the rules and the folder map, then [WORKFLOW.md](niches/documentary/WORKFLOW.md) for how a video gets made.

## Layout

```text
AGENTS.md                        # agent entry point: rules, lanes, folder map
policies/copyright-core.md       # cutting rules for third-party footage (2-second clips)
niches/documentary/
  NICHE.md                       # what every documentary channel shares
  WORKFLOW.md                    # 8-stage production workflow and Style Bible
  COPYRIGHT_SAFETY.md            # sourcing, AI visuals, Gate 0-5 checklists
  _ledger.md                     # topics, layouts and seeds already used
  engine/                        # Remotion 2D archival-dossier engine
  tools/                         # setup, voice, prints, maps, textures, SFX, mix, render
  examples/_example-ww2/         # calibration reference
  research/                      # competitor downloads (gitignored)
  channels/                      # one folder per channel (none yet)
.agents/skills/
  dossier-*/                     # PRODUCTION: script, style, voice sync, components, build
  documentary-longform/          # PLAYBOOK: what works in long-form
  documentary-shorts/            # PLAYBOOK: what works in Shorts
  channel-research/              # METHOD: how to research a channel
  video-analyzer/  video-editor/ # reference-video analysis; clip checks, TTS, probing
tools/research/                  # competitor research tools
tools/analytics/                 # our own channels' YouTube analytics
tests/
```

## Dependencies (install checklist for humans and AI agents)

> **For an AI agent setting this repo up:** work through this section top to bottom. Run each "verify" command; if it fails, run the install command for the user's OS, then re-verify. Ask the user before installing the **optional** items, since each one only enables one feature.

### 1. Required

| # | Dependency | Why | Verify | Windows | macOS | Debian/Ubuntu |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | **Git** | clone the repo | `git --version` | `winget install Git.Git` | `xcode-select --install` | `sudo apt install git` |
| 2 | **uv** (Python manager) | installs Python 3.13 and the Python packages | `uv --version` | `winget install astral-sh.uv` | `brew install uv` | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| 3 | **Python 3.13+** | runs every script | `uv run python --version` | installed automatically by `uv sync` | same | same |
| 4 | **ffmpeg + ffprobe** (full build, on `PATH`) | probing, cutting, rendering, loudness, subtitles, QC: every video script | `ffmpeg -version` and `ffprobe -version` | `winget install Gyan.FFmpeg` | `brew install ffmpeg` | `sudo apt install ffmpeg` |
| 5 | **Node.js 18+** with `npm`/`npx` | the Remotion engine | `node --version` | `winget install OpenJS.NodeJS.LTS` | `brew install node` | `sudo apt install nodejs npm` |
| 6 | **bash** | the scripts in `niches/documentary/tools/` | `bash --version` | comes with Git (use Git Bash) | built in | built in |

ffmpeg must include these filters: `ass`, `subtitles`, `drawtext`, `loudnorm`, `alimiter`, plus the `libx264` and `libvpx-vp9` codecs. The packages above include all of them. To check:

```bash
ffmpeg -hide_banner -filters | grep -E " (ass|subtitles|drawtext|loudnorm|alimiter) "
ffmpeg -hide_banner -encoders | grep -E "libx264|libvpx-vp9"
```

(PowerShell: replace `grep -E` with `Select-String`.) After installing ffmpeg on Windows, **open a new terminal** so `PATH` picks it up.

### 2. Python packages (automatic)

`uv sync` installs everything in [pyproject.toml](pyproject.toml) into `.venv/`:

- `yt-dlp`: downloads YouTube metadata and transcripts (`fetch_competitor_scripts.py`)
- `pillow`: thumbnail contact sheets and BGM level plots
- `numpy`: audio analysis in `analyze_audio_bgm.py`
- `pytest` (dev): the test suite

Always run scripts through `uv run ...` so they use `.venv`. Note that `uv sync` removes any package in `.venv` that isn't in `pyproject.toml`, so install extras (like Whisper below) **after** syncing, and again after any later `uv sync`.

### 3. Optional (by feature)

| Feature | Dependency | Verify | Install |
| --- | --- | --- | --- |
| **Offline narration voice** (`tts.py --engine local`) | macOS `say` (built in), or `espeak-ng` | `espeak-ng --version` | Windows: `winget install eSpeak-NG.eSpeak-NG` · Linux: `sudo apt install espeak-ng` |
| **Cloud narration voice** (`tts.py --engine fish/openai/indextts`) | An API key | `.env` filled in | Fish Audio: <https://fish.audio> → API key into `FISH_API_KEY` (and `FISH_VOICE_ID`). OpenAI: `OPENAI_API_KEY` |
| **Chinese/CJK text** in overlays and subtitles | A CJK font | n/a | Windows and macOS: built in (Microsoft YaHei / PingFang). Linux: `sudo apt install fonts-noto-cjk` |

### 4. Verify the whole setup

```bash
uv sync
uv run pytest                                               # expect: all tests pass
uv run python .agents/skills/video-editor/scripts/probe.py --help
uv run python tools/research/fetch_competitor_scripts.py --help
bash niches/documentary/tools/setup.sh                       # engine, textures, SFX and a test render; ends with SETUP OK
```

### Platform notes

Developed and tested on Windows 11. macOS and Linux should work for the core scripts (font paths for both are built in) but haven't been tested.

## Setup

```bash
uv sync                                  # creates .venv with Python 3.13 and the Python deps
cp .env.example .env                     # optional: cloud voices, analytics, Gemini
uv run pytest
bash niches/documentary/tools/setup.sh   # installs the Remotion engine and runs a self-test
```

The scripts don't load `.env` themselves, so run them with `uv run --env-file .env python <script> ...`. Never commit `.env`; it is gitignored. [remote-services.md](.agents/skills/video-editor/references/remote-services.md) lists what each voice engine sends over the network.

## Usage

### Make a video

Ask for a documentary and follow [WORKFLOW.md](niches/documentary/WORKFLOW.md): topics, research, length, script, shot list, material, build, revisions. The agent stops after each stage for your approval.

### Research competitors

```bash
uv run python tools/research/fetch_competitor_titles.py --url https://www.youtube.com/@SomeChannel/videos --top-n 100 --recent-n 100
uv run python tools/research/fetch_competitor_thumbnails.py --url https://www.youtube.com/@SomeChannel/videos --limit 50
uv run python tools/research/fetch_competitor_scripts.py --url https://www.youtube.com/@SomeChannel/videos --limit 50 --output niches/documentary/research/scripts/somechannel-top-50.txt
uv run python tools/research/fetch_competitor_metadata.py https://www.youtube.com/@SomeChannel --top-n 25 --recent-n 25
uv run python tools/research/fetch_competitor_videos.py https://www.youtube.com/@SomeChannel --content-type videos --top-n 5 --recent-n 5
uv run python tools/research/analyze_audio_bgm.py niches/documentary/research/videos/somechannel
```

Output goes to `niches/documentary/research/`. Fetched data is cached in `.cache/`, so re-runs are fast. The `channel-research` skill explains how to turn the results into playbook findings.

## Licenses

The `video-editor` and `video-analyzer` skills are adapted from PiteChen's `video-recap` and `video-reference` skills (Zen Story AI) and are MIT-licensed (see their `LICENSE` files). 
