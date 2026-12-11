---
name: video-analyzer
user-invocable: true
description: Analyze a finished reference video locally to extract shot rhythm, loudness/audio density, and contact sheets, then distill reusable editing and storytelling patterns into plain Markdown REFERENCE_NOTES.md without leaking source plot details. Use for one finished reference video. Not for a whole channel (channel-research).
---

# Video Analyzer — Finished Film Pacing & Craft Breakdown

> Adapted from the `video-reference` skill by PiteChen (Zen Story AI), MIT-licensed: see [LICENSE](LICENSE). Renamed in this workspace on 2026-12-03.

This skill analyzes a **finished reference video** on demand: first run local tools to obtain objective pacing and loudness metrics, then visually inspect the generated contact sheet yourself to distill a sanitized, reusable Markdown reference guide in `REFERENCE_NOTES.md`.

## 1. Execution Boundaries & Local Declaration

- **100% local execution**: Uses only Python 3.10+ standard library and `ffmpeg` / `ffprobe`; never uploads video, audio, or extracted frames to any remote service.
- **Separate facts from craft**: Character names, concrete plot events, and lines of dialogue from the reference video stay strictly in local observation notes; the delivered `REFERENCE_NOTES.md` retains only transferable editing, storytelling, audio, and layout craft alongside verifiable measured ranges.
- This skill produces reference notes only; it does not act as a production gate and does not enforce a reference film's cut density or loudness as hard targets for new footage.

## 2. Breakdown Steps

1. **Run local measurement and contact-sheet extraction** (paths relative to this skill directory):

```bash
python3 scripts/analyze_reference.py <reference_video> --out-dir <out_dir> [--grid 4x4]
```

This command generates:
- `<out_dir>/reference_metrics.json`: Aspect ratio, total duration, shot cuts (`shots.cuts`), median/P10/P90 shot length, cuts per minute, 10-second cut-density curve, shot-cut windows flagged for review (`shots.review_windows`), overall loudness (LUFS / LRA / True Peak), and active audio share (`audio.active_audio_share`).
- `<out_dir>/contact_sheet.jpg`: Evenly sampled full-video contact sheet for direct inspection of framing, shot-size transitions, subtitle placement, and visual packaging layout.

2. **Visually inspect the contact sheet and cross-check metrics**: Open `contact_sheet.jpg` alongside `reference_metrics.json` to identify the opening hook, segment progression, climax breathing room, and ending closure; where `review_windows` show dense cuts, inspect the frames to distinguish true rapid cuts from camera movement.
3. **Write sanitized reference notes (`<out_dir>/REFERENCE_NOTES.md`)**: Write in plain English or the user's requested language across five sections:
   - **Film Profile**: Aspect ratio, duration, median shot length, cuts per minute, loudness, and active audio share (cite measured figures directly).
   - **Narrative & Opening Structure**: How the first 5 seconds establish the hook or conflict, how the middle section advances reversals, and how the ending wraps up.
   - **Shot & Pacing Craft**: When cuts speed up, when shots hold longer, and how shot sizes and character reactions connect.
   - **Audio & Subtitle Layout**: How voiceover, original audio, and music stagger and yield space, plus subtitle position, font size, and keyword emphasis styling.
   - **Applicability & Pitfalls**: Which genres this pattern fits, and which choices must not be copied blindly onto different source material.

After writing, self-check `REFERENCE_NOTES.md`: confirm it contains zero character names from the reference film, zero verbatim dialogue quotes, and zero plot-spoiling absolute timecodes so it can be reused directly on any new project.
