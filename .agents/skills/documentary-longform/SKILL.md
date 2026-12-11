---
name: documentary-longform
description: Niche playbook for long-form 16:9 documentary videos in niches/documentary/. Combines the archival-dossier production skills with competitor-measured reference slots populated via channel-research. Use when writing, editing or packaging a long-form documentary.
---
# Documentary Long-Form Playbook

This playbook holds what works across the `documentary` niche for long-form 16:9 uploads. Channel-specific brand choices live in `niches/documentary/channels/<channel>/brand/long-form.md` and `CHANNEL.md`.

## Current baseline

Until competitor channels are audited with `channel-research` (`tools/research/* --niche documentary`), long-form production uses the archival-dossier craft skills and workflow:

- [niches/documentary/WORKFLOW.md](../../../niches/documentary/WORKFLOW.md): 8-stage gate, Style Bible, 15-item composition grammar bank, QA checklist
- [niches/documentary/COPYRIGHT_SAFETY.md](../../../niches/documentary/COPYRIGHT_SAFETY.md): sourcing, attribution, AI boundaries, and Gate 0–5 rules
- `dossier-script`: topic criteria, research sourcing, narration pacing (~150 wpm), `script_spoken.txt`, and asset list
- `dossier-style`: desk, print, typewriter, map, camera glide, and sound tokens
- `dossier-voice-sync`: pause trimming and word-level timing
- `dossier-creative-toolkit`: Remotion `kit.tsx` components and recipes
- `dossier-pipeline`: Stage 7 build, mix, QA stills, and chunked render

## Competitor research references (populate via `channel-research`)

When auditing competitor documentary channels (`uv run python tools/research/<script>.py ... --niche documentary`), store measured findings under `references/`:
- `references/scripts.md`
- `references/titles.md`
- `references/thumbnails.md`
- `references/description-tags.md`
- `references/visual-editing.md`
- `references/audio-bgm.md`
