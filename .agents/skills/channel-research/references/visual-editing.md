# Method: Visual Editing

**Feeds:** the playbook's `references/visual-editing.md` (and the video corpus that thumbnails and audio research reuse).
**Tool:** `tools/research/fetch_competitor_videos.py`. It downloads top-watched + most-recent videos at 360p and runs `.agents/skills/video-analyzer/scripts/analyze_reference.py` on each.

## 1. Fetch and batch-analyze

Run `tools/research/fetch_competitor_videos.py` from the repository root with `uv run python` (or `.venv\Scripts\python.exe`):

```bash
uv run python tools/research/fetch_competitor_videos.py <channel_url> \
  --content-type videos \
  --top-n 5 \
  --recent-n 5 \
  --max-height 360
```

### Flags

- `--content-type {videos,shorts,all}`: Choose long-form uploads (`videos`, default), Shorts (`shorts`), or both tabs merged (`all`).
- `--niche <slug>`: Which niche this research is for (a folder under `niches/`, default `documentary`). Research is shared by every channel in the niche. Outputs go to `niches/<niche>/research/videos/<channel_slug>/` unless `--out-dir` is given.
- `--top-n 5`: Number of all-time highest-view videos to include.
- `--recent-n 5`: Number of newest uploads to include.
- `--max-height 360`: Caps downloads at 360p MP4 (compact, fast to download, and fast for AI agent analysis). Increase to `480` or `720` only if fine on-screen text is unreadable at 360p.
- `--max-scan N`: Optional limit on playlist entries scanned per tab (`0` scans the entire tab). Combine with `--top-n 10 --recent-n 0` to pick the top 10 highest-viewed uploads from the N most recent videos.
- `--skip-analysis`: Download MP4s only without running `analyze_reference.py`.
- `--with-thumbnails`: Also download full-resolution thumbnails into `thumbnails/` and generate numbered contact sheets.
- `--with-titles`: Also export title pattern analysis (`titles/analysis_report.md`, `titles/top_titles.txt`, `titles/manifest.json`) for the selected videos.
- `--include-all-assets`: Shorthand that enables both `--with-thumbnails` and `--with-titles`.
- `--refresh-catalog`, `--refresh-videos`, `--refresh-analysis`: Bypass cached catalog JSON, existing MP4s, or existing analysis outputs.

### Example: Top 10 Highest-Viewed from Last 50 Uploads (All Assets)

```bash
uv run python tools/research/fetch_competitor_videos.py https://www.youtube.com/@SomeChannel \
  --content-type videos \
  --max-scan 50 \
  --top-n 10 \
  --recent-n 0 \
  --max-height 360 \
  --include-all-assets \
  --out-dir "niches/documentary/research/videos/somechannel-recent-top-10"
```

## 2. Storage layout (deduplicated)

Outputs land under `niches/<niche>/research/videos/<channel_slug>/` (gitignored):

- `videos/<video_id>_<slug>.mp4`: Each unique video is downloaded **once**. If a video appears in both Top 5 Most Watched and Top 5 Most Recent, it is saved once on disk and listed in both sets (tagged `[both]` in `summary.md`, with both `top_rank` and `recent_rank` in `manifest.json`).
- `analysis/<video_id>/reference_metrics.json`: Aspect ratio, duration, shot cut timestamps, median/P10/P90 shot lengths, cuts per minute, 10-second cut-density curve, loudness (LUFS / LRA / True Peak), and active audio share.
- `analysis/<video_id>/contact_sheet.jpg`: Evenly sampled 4x4 visual grid for inspecting framing, transitions, overlays, and subtitle placement.
- `manifest.json`: Full structured index and aggregate medians for `top_watched`, `most_recent`, and `all_unique`.
- `summary.md`: Side-by-side comparison table of Top Watched vs. Most Recent metrics and per-video links.

## 3. Inspect and distill

1. Read `niches/<niche>/research/videos/<channel_slug>/summary.md` first to compare Top Watched vs. Most Recent medians (duration, cuts/min, median shot length, integrated LUFS, active audio share).
2. Inspect `analysis/<video_id>/contact_sheet.jpg` across the top-performing and newest videos to observe opening visual hooks, subtitle styling, aspect ratio handling, and scene transitions.
3. Open `analysis/<video_id>/reference_metrics.json` for videos with notable pacing shifts to inspect `shots.density_curve_10s_cpm` and `shots.review_windows`.
4. Synthesize a reusable, **spoiler-free** editing and storytelling style guide:
   - Keep only transferable craft patterns (shot rhythm, hook pacing, audio ducking/density, subtitle placement, packaging cadence) alongside measured metric ranges.
   - Do **not** include character names, verbatim plot dialogue, or plot-spoiling scene descriptions from the competitor's videos, matching the local craft rules in `.agents/skills/video-analyzer/SKILL.md`.

## 4. What to measure (checklist)

Record a median and range for each, and compare top-watched with most-recent:

- **Format:** aspect ratio and canvas (16:9, scope bars, 1:1 square), fps, runtime.
- **Rhythm:** cuts/min, median shot, P10/P25/P75/P90, % under 1 s / under 3 s / 2 s or longer / 5 s or longer, longest shot, pacing arc (first 15–30 s, quartiles, last 15 s).
- **Cut types:** hard cuts vs dissolves, fades, motion-blur, whip or zoom transitions; same-scene forward jumps (%); cuts on sentence boundaries vs mid-sentence.
- **Camera:** punch-in zooms or Ken Burns, speed changes, mirroring, freeze frames.
- **Footage mix:** % source film vs A-roll, stock, memes, UI, maps; how many sources per video.
- **On-screen text:** captions (font, size as % of frame height, position, colour, stroke/shadow, animation, words per block), title cards, name tags, lower thirds, watermark (when it appears), end card.
- **Grade:** luma p5/mean/p95, saturation, warmth (R−B), vignette, grain, sharpening, B&W segments.
- **Censorship:** how gore, nudity and burned-in logos are handled (B&W, blur, mosaic) and how often.
- **Branding and CTAs:** intros, logos, subscribe prompts, end screens.

**Copyright note for the playbook:** where the competitor holds shots of 2 s or longer, write the copyright-safe target next to their number (rulebook H1).
