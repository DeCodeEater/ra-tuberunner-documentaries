# Channel analytics (`youtube_analytics.py`)

**Who reads this:** whoever pulls our channels' YouTube numbers or writes a post-mortem (the user, Claude, Gemini).
**What it does:** logs in to our own channels (read-only), saves views, watch time, retention curves, traffic sources and thumbnail CTR, and writes a per-video `POSTMORTEM.md` that lists each retention drop by timestamp.

It costs nothing. The config folder and Google Cloud project are shared with the recap repo (`ra-tuberunner`), so the one-time Google setup is already done. The Google Cloud project is **Ra Tuberunner** and stays in **Testing** mode: the login expires every 7 days, and the next command just opens the browser to log in again.

## One-time setup

1. **Google Cloud** (done 2026-12-06): project with **YouTube Data API v3**, **YouTube Analytics API** and **YouTube Reporting API** enabled. Branding filled in (name and emails only, no logo). The channel owner's Google account is a **test user**. There's one OAuth client of type **Desktop app**.
2. **Client file:** put the downloaded `client_secret_*.json` in `%USERPROFILE%\.config\ra-tuberunner\`, outside the repo and outside OneDrive. If it's somewhere else, set `RA_TUBERUNNER_CLIENT_SECRET` to its path. `RA_TUBERUNNER_HOME` moves the whole config folder.
3. **Log in once per channel.** Pick the Google account and the channel (brand account) when the browser asks:
   ```
   uv run python tools/analytics/youtube_analytics.py auth --channel <channel>
   ```
   It prints the YouTube channel it got. If it's the wrong one, delete `%USERPROFILE%\.config\ra-tuberunner\tokens\<channel>.json` and run it again.
4. **Start the CTR reports once per channel:**
   ```
   uv run python tools/analytics/youtube_analytics.py reach-job --channel <channel>
   ```
   YouTube posts the first daily reports within about 48 hours, plus the previous 30 days.

## Routine

| When | Command |
|---|---|
| After uploading a video | `link <project-dir> <video-id-or-url>`: writes `youtube.json` in the project folder |
| Weekly, and **at least every 3–4 weeks** (CTR reports expire after 30–60 days) | `pull --channel <channel>` |
| 3+ days after a video goes public, and again after a few weeks | `postmortem <project-dir>` |

All commands run from the repo root as `uv run python tools/analytics/youtube_analytics.py <command> ...`.

## What it writes

| File | Git | Contents |
|---|---|---|
| `niches/<niche>/channels/<channel>/analytics/latest.json` | ignored | Everything from the last pull |
| `.../analytics/history/<date>.json` | ignored | One snapshot per pull day |
| `.../analytics/reach/channel_reach_basic_a1/*.csv` | ignored | Raw daily CTR reports, kept because YouTube deletes them |
| `.../analytics/OVERVIEW.md` | ignored | One row per upload: views, average view, hook kept, impressions, CTR, subscribers |
| `projects/<long\|shorts>/<name>/youtube.json` | committed | The video id for that project |
| `projects/<long\|shorts>/<name>/POSTMORTEM.md` | committed | Totals, traffic, hook retention, steepest drops with the caption on screen, rewatched moments, and a watch-list for Gemini. Only the block between the `generated` markers is rewritten; the `## Notes` section is ours. |

## Reading the post-mortem

- **Hook kept** is the share of viewers still watching at 30 s (long-form) or 3 s (Shorts). On Shorts, values above 100% mean replays.
- **Steepest drops** are the biggest falls over 3% of the runtime, outside the hook window and the last 5% (end screens always drop). They're measured, but *why* viewers left is [observed] until someone watches the cut: that's Gemini's watch-list.
- **Lines on screen** can only be read from a CapCut draft or a `captions/captions.json` in the project. Dossier videos have neither, so drops are timestamps only: map them by hand against the project's `words.json`.
- **The first day counts.** YouTube Analytics days run on Pacific Time, so a video published before 08:00 UTC gets its first data on the previous date. `pull` asks from that date, so a Short's first hours aren't lost.
- Findings feed the playbooks as [measured] data. A post-mortem can **propose** brand changes. Only the user decides brand.

## Limits

- Numbers run 2–3 days behind. Low-view videos give a noisy or empty retention curve.
- Shorts "viewed vs swiped away" is only in YouTube Studio. The APIs don't expose it.
- CTR comes from the reach reports, so it only covers the days downloaded (the 30 days before `reach-job`, and every day since).
- The reach CSV's exact header and CTR scale (0–1 or 0–100) aren't documented. The parser reads columns by name and treats values above 1 as percent. Check `reach_ctr_scale` in `latest.json` against Studio after the first real pull.

Tests: `uv run pytest tests/test_youtube_analytics.py` (fake API, no network).
