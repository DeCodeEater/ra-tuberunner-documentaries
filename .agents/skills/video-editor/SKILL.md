---
name: video-editor
user-invocable: true
description: Editing tools for videos that use third-party clips or a timeline.json - copyright checks (check.py, or chatcut_check.py for a ChatCut timeline), narration synthesis and measurement (tts.py), probing (probe.py), frame grabs (frames.py) and the optional ffmpeg renderer (render.py). Not for building a dossier video; that is dossier-pipeline.
---

# Video Editor: tools for the cut and its checks

> Adapted from the `video-recap` skill by PiteChen (Zen Story AI), MIT-licensed: see [LICENSE](LICENSE). Renamed in this workspace on 2026-12-03. On 2026-12-09 the upstream tools we never used were removed (`plan.py`, `dashboard.py`, `library.py`, `export_jianying.py`, `packaging.py`, `transcribe.py`, and their references and assets); they are in git history before that date.

**This skill is a toolbox, not a workflow.** The order of work is in [niches/documentary/WORKFLOW.md](../../../niches/documentary/WORKFLOW.md), and dossier videos are built and rendered with `dossier-pipeline`. Use these tools when a video contains third-party clips (the copyright checks) or needs a quick probe, frame sheet or synthesized voice.

## Tools

All scripts live in `scripts/` and need only Python 3.10+ and `ffmpeg` / `ffprobe`. Run them from the repo root with `uv run python .agents/skills/video-editor/scripts/<tool>.py`.

| Tool | Use it for |
|---|---|
| `chatcut_check.py` | The same copyright rules on a ChatCut project's timeline, read from disk: `chatcut_check.py <projectId> [--timeline <id>] [--cuts cuts.json] [--report-only] [--json]` |
| `check.py` | **The copyright gate.** Applies copyright-core rule 1 to a `timeline.json`, plus physical QC of a render (decode, geometry, A/V sync, loudness, black frames, freezes, silence). `check.py out/final.mp4 --timeline timeline.json --out check.json`. Its rule functions are shared with `chatcut_check.py` |
| `tts.py` | Synthesize narration and measure each line's real length (Fish defaults to `s2.1-pro-free`; never speed-stretch audio): `tts.py --timeline timeline.json --out-dir media/vo --engine fish --update-timeline --out media/measure.json` |
| `probe.py` | Source specs, scene cuts and silences: `probe.py <media> [--scenes] [--silence] --out media/probe.json` |
| `frames.py` | Contact sheets and crops: `frames.py <video> (--grid 4x4 \| --at t1,t2 \| --interval 5) [--crop x,y,w,h] --out media/frames/` |
| `render.py` | Optional ffmpeg render of a `timeline.json` (CFR cutting, overlays, ducking, −14 LUFS / −1.5 dBTP, subtitles). Not used when the cut lives in ChatCut |

References: [timeline-schema.md](references/timeline-schema.md) (the `timeline.json` contract for `check.py` / `render.py`), [editorial-craft.md](references/editorial-craft.md) (cutting craft that holds in every format), [remote-services.md](references/remote-services.md) (what `tts.py` sends over the network).

## Rules the tools enforce

The cutting numbers live in [policies/copyright-core.md](../../../policies/copyright-core.md) (`MAX_CLIP_S` in `check.py` mirrors rule 1). Two editorial rules the checkers warn about:

- **No same-shot rewinds:** never split a long clip by playing its later half and then its earlier half. See [editorial-craft.md](references/editorial-craft.md).
- **The steps of one action stay in order.** See [editorial-craft.md](references/editorial-craft.md).

## Network use

Everything runs locally except `tts.py` with a cloud engine (`fish`, `openai`, self-hosted `indextts`), which sends the narration text and voice id. `--engine local` keeps it offline. Cloud engines read their keys from `.env`, so run them as `uv run --env-file .env python .agents/skills/video-editor/scripts/tts.py ...`. See [remote-services.md](references/remote-services.md).
