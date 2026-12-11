# Project Rules

This workspace is a research, scripting and production toolkit for **documentary** YouTube channels: true stories told like an archival case file, built in code with Remotion. It covers long-form and Shorts.

It was split from `ra-tuberunner` on 2026-12-11. That repo is for movie recaps only. Nothing about recaps (brand, voice, editing rules, projects) applies here.

## MANDATORY: Before any task

1. **Read [NICHE.md](niches/documentary/NICHE.md)** for what is shared and where it lives.
2. **Work out which channel the task is for** from the request or the project path (`niches/documentary/channels/<channel>/...`), and read that channel's `CHANNEL.md` in full. If it's unclear, ask. For competitor research alone, the niche is enough. **No channel exists yet:** before the first video, set one up with the user ("Adding a channel" below).
3. **To make a video, follow [WORKFLOW.md](niches/documentary/WORKFLOW.md):** eight stages, one per turn. Stop after each stage for the user's approval, and never build before the user writes `start`.
4. **Never apply one channel's brand, voice or style to another.**

## Copyright

Two files, both binding:

- [niches/documentary/COPYRIGHT_SAFETY.md](niches/documentary/COPYRIGHT_SAFETY.md): sourcing, attribution, AI visuals and the Gate 0–5 checklists. Read it in full at the start of every project.
- [policies/copyright-core.md](policies/copyright-core.md): the cutting rules, for any video that uses third-party moving footage or audio. No uninterrupted source clip may play for 2.0 s or longer.

Every final export goes up as a Private upload and must clear YouTube's Checks before it goes public. If two rules disagree, the stricter one wins.

## Where knowledge lives (three layers)

| Layer | Answers | Lives in |
|---|---|---|
| **Method** | *How* do we research a channel? | `.agents/skills/channel-research/` |
| **Playbook** | *What works* in the niche, per format? | `.agents/skills/documentary-longform/` and `documentary-shorts/`, one `references/<area>.md` per area: scripts, titles, thumbnails, description-tags, visual-editing, audio-bgm |
| **Brand** | What does *our channel* choose? | `niches/documentary/channels/<channel>/brand/`: only where the channel adds to or departs from the playbook |

The `dossier-*` skills hold the production craft: script, style, voice sync, components and build.

Rule of thumb for any new file: method → generic skill; competitor findings → playbook; our own choices → brand. Research updates playbooks. **Only the user decides brand.** Precedence: copyright > brand > playbook > workflow.

### Skill or agent?

- **Skill:** knowledge or steps that any agent may need. It loads into the chat that needs it.
- **Agent:** a role that needs its own clean context, its own tools, or several copies at once.
- **Rule** (this file, `CHANNEL.md`, `policies/`): what must always hold.

Start with a skill, and make an agent only for one of the reasons above. Say in the `description` when to use it and when not to. Antigravity returns at most 800 lines or 45 KiB per file read, so keep skill files under that.

### Each rule lives in one place

A rule stated in several files drifts. Each rule has one home, and other files link to it.

| Rule | Its home |
|---|---|
| Cutting numbers (2-second ceiling) | [policies/copyright-core.md](policies/copyright-core.md) |
| Sourcing, AI visuals, Gates 0–5 | [COPYRIGHT_SAFETY.md](niches/documentary/COPYRIGHT_SAFETY.md) |
| Stages, hard rules, Style Bible, QA | [WORKFLOW.md](niches/documentary/WORKFLOW.md) |
| Topics, layouts and seeds already used | [_ledger.md](niches/documentary/_ledger.md) |
| Look, sound and voice of one channel | that channel's `brand/` |
| What competitors do | the playbooks |

When the user makes a decision, write it in its home with the date, then search the repo for older copies of the same rule and replace them with a link.

## Two-agent workflow (Claude + Gemini)

The user splits work between Claude (Claude Code) and Gemini (Antigravity). Both follow every rule in this file. If a request falls in the other agent's lane, say so and suggest handing it over. Do the work anyway if the user asks.

| Lane | Owner | Tasks |
|---|---|---|
| **Watching and listening** | Gemini | Competitor video analysis from the actual footage and audio; bulk forensics across many downloads; thumbnail images and variants |
| **Rules, writing and repo** | Claude | Turning research into playbook edits (tagging [measured] vs [observed], dropping unsupported claims); scripts; titles and descriptions; tools, tests and repo structure |
| **Picture and taste** | The user | Topic, length and script approval; voiceover; collecting images; music; final upload |
| **Cross-check** | Both | Before anything goes public, the agent that didn't make it reviews it |

The user hasn't assigned the Stage 7 Remotion build to either agent. Whoever the user starts it with owns it to the end.

Handoff rules:

1. **One owner per file at a time.** If the work overlaps, use separate git branches.
2. **Hand off through the workspace.** Save studies, raw data and analysis scripts to `niches/documentary/research/<study-name>/` (gitignored), not to an agent-private folder. Start each study with a short `README.md`: who ran it, the date, what was measured vs observed, and which playbook file it should update.
3. **Research lands in playbooks, not brand.** Either agent may propose brand changes. Only the user approves them.
4. **Claude reads text, Gemini watches.** Images cost Claude far more context than text, so send bulk video review to Gemini and work from its notes. The exception is build QA: whoever builds the video must inspect its own stills and contact sheets.

### Media size and proxy rules (Gemini)

Every media file read into context is uploaded again on each later call.

- **Never read raw 1080p MP4s or uncompressed WAVs directly.** Transcode a light proxy first (`480p`–`540p`, `15`–`24 fps`, H.264 `crf 30`–`32`, AAC `64k`); for audio only, use MP3/M4A at `64k`–`96k`.
- **Keep total attached media per conversation under 15–20 MB.** Use JPG contact sheets (<1 MB) for framing and layout, and video proxies only for motion, pacing and audio sync.
- **Review several clips in subagents** that return text findings only.

## Workspace layout

| Path | What it holds |
|---|---|
| `niches/documentary/` | `NICHE.md`, `WORKFLOW.md`, `COPYRIGHT_SAFETY.md`, `_ledger.md`, and `research/` (gitignored) |
| `niches/documentary/engine/` | The Remotion dossier engine |
| `niches/documentary/tools/` | Setup, voice trim and alignment, prints, maps, textures, SFX, mix, chunked render |
| `niches/documentary/channels/<channel>/` | `CHANNEL.md`, `brand/`, `projects/long/<name>/`, `projects/shorts/<name>/` |
| `policies/` | The cutting rules |
| `.agents/skills/` | `dossier-*` (production), `documentary-longform` and `documentary-shorts` (playbooks), `channel-research`, `video-analyzer`, `video-editor` (checks, TTS, probing) |
| `tools/research/` | Competitor fetchers, plus `gemini_watch.py` (asks Gemini about a public YouTube video by URL; needs `GEMINI_API_KEY`, run with `--env-file .env`). Run from the repo root with `uv run python tools/research/<script>.py`. `--niche` defaults to `documentary` |
| `tools/analytics/` | Our channels' YouTube analytics (read-only): [README](tools/analytics/README.md) |
| `tests/` | `uv run pytest` |

Keep the `niches/<niche>/channels/<channel>/` folders even with one niche: the tools depend on those paths.

## Files shared with the recap repo

These exist in both repos and are now separate copies: `tools/research/`, `tools/analytics/`, `channel-research`, `video-analyzer`, `video-editor` and `policies/copyright-core.md`. After fixing a bug or changing a rule in one, tell the user so they can decide whether `ra-tuberunner` needs it too.

## Adding a channel

Create `niches/documentary/channels/<channel>/` with:

- `CHANNEL.md`: what the channel makes, its formats, which rules, brand files and skills apply, and any change to the order of work.
- `brand/long-form.md` and `brand/short-form.md`: only the channel's own choices on top of the playbooks. The user makes these choices.
- `brand/assets/`, `projects/long/` and `projects/shorts/`.

Then add a row to the table in [NICHE.md](niches/documentary/NICHE.md).
