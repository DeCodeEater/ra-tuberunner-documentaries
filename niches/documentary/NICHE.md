# Niche: Documentary

**Who reads this:** anyone starting work in the documentary niche, or adding a new documentary channel to it.
**What it is:** the parts of this niche that every channel in it shares. Channel identity (name, brand, voice, style choices) lives in each channel's own `CHANNEL.md`.

**Topic focus:** true stories told like an archival case file — crime stories, real incidents and disasters, British Raj / colonial history, 1970s–1990s cases, how wars started, spies, heists, assassinations, coups, and historical mysteries.

## Shared by every channel in this niche

| Path | What it holds |
|---|---|
| [COPYRIGHT_SAFETY.md](COPYRIGHT_SAFETY.md) | Documentary copyright, archival sourcing, AI-visual, and YPP safety rulebook (Gate 0–5 checklists) |
| [WORKFLOW.md](WORKFLOW.md) | 8-stage production contract, hard rules, Style Bible, composition grammar bank, and troubleshooting |
| [_ledger.md](_ledger.md) | Anti-template ledger: tracks past topics, grammars, mechanics, camera paths, and desk seeds |
| `engine/` | Shared Remotion 2D archival-dossier engine (`src/styles/dossier/tokens.ts`, `kit.tsx`, `src/Root.tsx`, `src/videos/`) |
| `tools/` | Setup, environment report, voice trim/alignment, print prep, historical basemaps, textures, SFX synth, audio mix, chunked render |
| `examples/_example-ww2/` | Approved calibration reference (`World.tsx`, `timeline.json`, `words.json`) |
| `research/` | Competitor downloads and case studies (gitignored), filled by `tools/research/` with `--niche documentary` |
| [documentary-longform](../../.agents/skills/documentary-longform/SKILL.md) | Long-form playbook (scaffold for `channel-research` competitor findings + dossier craft baseline) |
| [documentary-shorts](../../.agents/skills/documentary-shorts/SKILL.md) | Shorts playbook (scaffold for `channel-research` competitor findings) |

## Dossier production skills

- [dossier-script](../../.agents/skills/dossier-script/SKILL.md): Stages 1–5 (topics, web research, length menu, script + `script_spoken.txt`, shot/asset list)
- [dossier-pipeline](../../.agents/skills/dossier-pipeline/SKILL.md): Stage 7 build (voice prep, word alignment, layout plan, Remotion build, SFX mix, QA, chunked render)
- [dossier-style](../../.agents/skills/dossier-style/SKILL.md): locked look, motion springs, palette tokens, and bans
- [dossier-voice-sync](../../.agents/skills/dossier-voice-sync/SKILL.md): pause trimming, pocketsphinx forced alignment, `spoken.json` overrides, event timing
- [dossier-creative-toolkit](../../.agents/skills/dossier-creative-toolkit/SKILL.md): `kit.tsx` component catalogue and composition recipes

## Channels

| Channel | Entry point | Formats |
|---|---|---|
| *(none yet)* | Follow "Adding a channel" in [AGENTS.md](../../AGENTS.md) | Long-form archival-dossier documentaries, Shorts |
