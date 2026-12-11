# Remote Service Disclosure & Data Privacy Notes

This skill is local-first by default; every path capable of making network requests is listed below, and no outbound request is ever made unless a cloud engine is explicitly configured or requested.

## Outbound Data & Network Matrix

| Script | Trigger Condition | Data Sent / Behavior | Recipient | How to Disable Completely |
|---|---|---|---|---|
| `tts.py` | `--engine` set to `fish` (default model **`s2.1-pro-free`**, since `s1`/`s2-pro` return HTTP 402 on free tier; default `temperature=0.9`/`top_p=0.9`, supporting `--whole-article` synthesis, inline `[chuckle]`/`[sigh]` tags, and `spoken_text`), `openai`, or self-hosted `indextts`; `--engine auto` checks Fish key, `INDEX_TTS_ENDPOINT`, then `OPENAI_API_KEY`+`TTS_API_URL`; `--sync-subtitles` syncs subtitles locally only | Narration text (single line or `--whole-article`), speed/sampling parameters, and voice ID (Fish `reference_id` / OpenAI `voice`); never uploads reference audio | Corresponding cloud TTS API or user self-hosted endpoint | Pass `--engine local` (strictly offline via OS `say` / `espeak-ng` / `espeak`) or produce a narration-free edit |

## Strictly Offline Scripts (Zero Network Access)

`probe.py`, `frames.py`, `render.py`, `check.py` and `chatcut_check.py` run 100% offline and never upload footage, frames, or scripts.

## API Keys & Consent Security Conventions

- Read API keys strictly from environment variables (`OPENAI_API_KEY`, `FISH_API_KEY` / `FISH_AUDIO_API_KEY`); never write keys into `timeline.json`, `BRIEF.md`, or any workspace file.
- Error logs are automatically sanitized to redact `data:<mime>;base64,...` payloads and `sk-` / `tp-` token patterns.
- If a voice ID is cloned from a real human voice (configured on the provider side), explicit authorization from the voice owner must be obtained first and recorded truthfully in `timeline.json` under `meta.voice.consent`.

## Environment Variables

- Fish: `FISH_API_KEY` / `FISH_AUDIO_API_KEY`, `FISH_VOICE_ID`, `FISH_MODEL` (legacy alias `FISH_TTS_MODEL` still accepted), `FISH_TTS_URL`.
- OpenAI-compatible: `OPENAI_API_KEY`, `TTS_API_URL` (defaults to official OpenAI endpoint), `TTS_MODEL` (default `tts-1`).
- IndexTTS: `INDEX_TTS_ENDPOINT`, `INDEX_TTS_VOICE`.
