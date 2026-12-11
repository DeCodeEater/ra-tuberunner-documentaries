"""Pull our own channels' YouTube analytics and turn them into per-video post-mortems.

Read-only. Uses the YouTube Data API (video list), the YouTube Analytics API (views, watch
time, retention curve, traffic sources) and the YouTube Reporting API (thumbnail impressions
and CTR, from the daily "reach" bulk reports). Setup and the Google Cloud steps are in
tools/analytics/README.md.

Usage (from the repo root):
    uv run python tools/analytics/youtube_analytics.py auth      --channel <channel>
    uv run python tools/analytics/youtube_analytics.py reach-job --channel <channel>
    uv run python tools/analytics/youtube_analytics.py pull      --channel <channel>
    uv run python tools/analytics/youtube_analytics.py link       <project-dir> <video-id-or-url>
    uv run python tools/analytics/youtube_analytics.py postmortem <project-dir> [--draft <draft_content.json>]

Secrets never live in the repo. The OAuth client file and one token per channel are kept in
the config dir: $RA_TUBERUNNER_HOME, else ~/.config/ra-tuberunner. The client file is
$RA_TUBERUNNER_CLIENT_SECRET, else the first client_secret*.json in the config dir.

Output per channel goes to niches/<niche>/channels/<channel>/analytics/ (gitignored):
latest.json, history/<date>.json, reach/<report-type>/*.csv and OVERVIEW.md. `postmortem`
writes POSTMORTEM.md into the project folder (committed); only the block between its
"generated" markers is rewritten, so hand-written notes outside it survive a refresh.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Protocol

REPO_ROOT = Path(__file__).resolve().parents[2]
SCOPES = [
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
DATA_API = "https://www.googleapis.com/youtube/v3"
ANALYTICS_API = "https://youtubeanalytics.googleapis.com/v2/reports"
REPORTING_API = "https://youtubereporting.googleapis.com/v1"
REACH_REPORT_TYPES = ("channel_reach_basic_a1",)
SHORTS_MAX_SECONDS = 180  # YouTube's Shorts length limit; used only when a video has no linked project
HOOK_SECONDS = {"long": 30.0, "short": 3.0}
OUTRO_SHARE = 0.05  # the last 5% of a video always drops (end screen); not reported as a problem
US = 1_000_000
GEN_START = "<!-- generated:start (youtube_analytics.py postmortem rewrites this block) -->"
GEN_END = "<!-- generated:end -->"
VIDEO_TOTAL_METRICS = (
    "views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,"
    "likes,comments,shares,subscribersGained,subscribersLost"
)


# ---------------------------------------------------------------------------
# Paths and config
# ---------------------------------------------------------------------------

def config_dir() -> Path:
    return Path(os.environ.get("RA_TUBERUNNER_HOME") or Path.home() / ".config" / "ra-tuberunner")


def client_secret_path() -> Path:
    env = os.environ.get("RA_TUBERUNNER_CLIENT_SECRET")
    if env:
        return Path(env)
    found = sorted(config_dir().glob("client_secret*.json"))
    if not found:
        raise SystemExit(
            f"No OAuth client file. Put the client_secret*.json you downloaded from Google Cloud in "
            f"{config_dir()} or set RA_TUBERUNNER_CLIENT_SECRET to its path."
        )
    return found[0]


def token_path(channel: str) -> Path:
    return config_dir() / "tokens" / f"{channel}.json"


def channel_dir(channel: str, root: Path = REPO_ROOT) -> Path:
    hits = sorted(root.glob(f"niches/*/channels/{channel}"))
    if len(hits) != 1:
        raise SystemExit(f"Expected one niches/*/channels/{channel}/ folder, found {len(hits)}.")
    return hits[0]


def project_context(project: Path) -> dict[str, Any]:
    """Channel, format and name from a niches/<niche>/channels/<channel>/projects/<long|shorts>/<name> path."""
    parts = project.resolve().parts
    try:
        i = len(parts) - 1 - parts[::-1].index("projects")
    except ValueError:
        raise SystemExit(f"{project} is not inside a channel's projects/ folder.") from None
    if i < 2 or parts[i - 2] != "channels" or i + 2 >= len(parts):
        raise SystemExit(f"{project} is not niches/<niche>/channels/<channel>/projects/<long|shorts>/<name>.")
    fmt = {"long": "long", "shorts": "short"}.get(parts[i + 1])
    if fmt is None:
        raise SystemExit(f"Project format folder must be long/ or shorts/, got {parts[i + 1]}/.")
    return {"channel": parts[i - 1], "format": fmt, "name": parts[i + 2], "channel_dir": Path(*parts[:i])}


def parse_video_id(text: str) -> str:
    m = re.search(r"(?:v=|youtu\.be/|/shorts/|/live/|/embed/|/video/)([A-Za-z0-9_-]{11})", text)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", text):
        return text
    raise SystemExit(f"Can't find a YouTube video id in {text!r}.")


# ---------------------------------------------------------------------------
# Auth and HTTP
# ---------------------------------------------------------------------------

class Client(Protocol):
    def get_json(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]: ...
    def post_json(self, url: str, body: dict[str, Any]) -> dict[str, Any]: ...
    def get_text(self, url: str) -> str: ...


class ApiError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


def _run_consent_flow(channel: str):
    from google_auth_oauthlib.flow import InstalledAppFlow

    print(f"Opening your browser to log in for '{channel}'. Pick the Google account and the channel "
          f"(brand account) this channel belongs to, then click Allow.")
    flow = InstalledAppFlow.from_client_secrets_file(str(client_secret_path()), SCOPES)
    return flow.run_local_server(port=0, prompt="consent select_account", open_browser=True)


def load_credentials(channel: str, interactive: bool = True):
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    path = token_path(channel)
    creds = Credentials.from_authorized_user_file(str(path), SCOPES) if path.exists() else None
    if creds and creds.valid:
        return creds
    if creds and creds.refresh_token:
        try:
            creds.refresh(Request())
            save_credentials(channel, creds)
            return creds
        except RefreshError as e:
            # Google Cloud apps in "Testing" expire refresh tokens after 7 days.
            print(f"Saved login for '{channel}' has expired ({e}). Logging in again.")
    if not interactive:
        raise SystemExit(f"No valid login for '{channel}'. Run: auth --channel {channel}")
    creds = _run_consent_flow(channel)
    save_credentials(channel, creds)
    return creds


def save_credentials(channel: str, creds) -> None:
    path = token_path(channel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(creds.to_json(), encoding="utf-8")


class GoogleClient:
    """A thin requests wrapper that retries the flaky-network and rate-limit cases."""

    def __init__(self, creds, attempts: int = 5):
        from google.auth.transport.requests import AuthorizedSession

        self.session = AuthorizedSession(creds)
        self.attempts = attempts

    def _send(self, method: str, url: str, **kw):
        import requests

        delay = 2.0
        for attempt in range(1, self.attempts + 1):
            try:
                r = self.session.request(method, url, timeout=60, **kw)
            except (requests.ConnectionError, requests.Timeout) as e:
                if attempt == self.attempts:
                    raise
                print(f"  network error ({type(e).__name__}); retrying in {delay:.0f}s")
            else:
                if r.status_code < 400:
                    return r
                if r.status_code not in (429, 500, 502, 503, 504) or attempt == self.attempts:
                    try:
                        msg = r.json().get("error", {}).get("message", r.text)
                    except ValueError:
                        msg = r.text
                    raise ApiError(r.status_code, msg[:500])
                print(f"  HTTP {r.status_code}; retrying in {delay:.0f}s")
            time.sleep(delay)
            delay *= 2
        raise AssertionError("unreachable")

    def get_json(self, url, params=None):
        return self._send("GET", url, params=params).json()

    def post_json(self, url, body):
        return self._send("POST", url, json=body).json()

    def get_text(self, url):
        r = self._send("GET", url)
        r.encoding = r.encoding or "utf-8"
        return r.text


# ---------------------------------------------------------------------------
# Parsing helpers (pure, tested)
# ---------------------------------------------------------------------------

def parse_iso_duration(s: str) -> float:
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?", s or "")
    if not m:
        return 0.0
    d, h, mi, sec = m.groups()
    return int(d or 0) * 86400 + int(h or 0) * 3600 + int(mi or 0) * 60 + float(sec or 0)


def analytics_day(published: str) -> str:
    """The YouTube Analytics date a video's first data lands on.

    Analytics days run on Pacific Time (UTC-8, or UTC-7 in summer), so a video published before
    08:00 UTC starts its data on the previous UTC date. Querying from the UTC date drops that first
    day: for a Short whose only reported day so far is its first, the curve comes back empty
    (John Carter, published 01:41 UTC, 2026-12-08 pull). UTC-8 is used all year; in summer that can
    ask for one day before the upload, which holds no data and does no harm.
    """
    dt = datetime.fromisoformat(published.replace("Z", "+00:00"))
    return (dt - timedelta(hours=8)).date().isoformat()


def analytics_rows(resp: dict[str, Any]) -> list[dict[str, Any]]:
    names = [h["name"] for h in resp.get("columnHeaders", [])]
    return [dict(zip(names, row)) for row in resp.get("rows") or []]


def fmt_ts(seconds: float) -> str:
    seconds = max(0.0, seconds)
    m, s = divmod(seconds, 60)
    return f"{int(m)}:{s:04.1f}"


def interpolate(points: list[tuple[float, float]], x: float) -> float | None:
    """Linear interpolation over (x, y) points sorted by x; clamps to the ends."""
    if not points:
        return None
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0) if x1 > x0 else y1
    return points[-1][1]


def analyze_retention(curve: list[dict[str, float]], duration: float, fmt: str, n_drops: int = 5) -> dict[str, Any]:
    """Hook retention, steepest drops and rewatch spikes from a 100-point retention curve.

    `curve` items: {"ratio": elapsedVideoTimeRatio, "watch": audienceWatchRatio}. The watch value
    is the share of the video's viewers still watching at that point; on Shorts it can exceed 1.0
    because of replays. Drops are measured in points of that share, over a 3-point (3% of runtime)
    window, and must not overlap. The hook window and the outro (last 5%) are reported separately.
    """
    pts = sorted((c["ratio"], c["watch"]) for c in curve if c.get("watch") is not None)
    if len(pts) < 5 or duration <= 0:
        return {"hook": None, "drops": [], "spikes": [], "points": len(pts)}
    hook_s = min(HOOK_SECONDS[fmt], duration * 0.5)
    timed = [(r * duration, w) for r, w in pts]
    hook_ratio = interpolate(timed, hook_s)
    start = timed[0][1]

    win = 3
    outro_t = duration * (1 - OUTRO_SHARE)
    cands = []
    for i in range(win, len(timed)):
        t0, w0 = timed[i - win]
        t1, w1 = timed[i]
        if t0 < hook_s or t1 > outro_t:
            continue
        cands.append((w0 - w1, t0, t1, i))
    drops, used = [], []
    for loss, t0, t1, i in sorted(cands, reverse=True):
        if loss <= 0 or len(drops) >= n_drops:
            break
        if any(abs(i - j) < win for j in used):
            continue
        used.append(i)
        drops.append({"t0": round(t0, 2), "t1": round(t1, 2), "loss": round(loss, 4)})
    drops.sort(key=lambda d: d["t0"])

    spikes = []
    for (t0, w0), (t1, w1) in zip(timed, timed[1:]):
        if w1 > w0 and t1 <= outro_t:
            spikes.append({"t0": round(t0, 2), "t1": round(t1, 2), "gain": round(w1 - w0, 4)})
    spikes = sorted(sorted(spikes, key=lambda s: -s["gain"])[:3], key=lambda s: s["t0"])

    return {
        "hook": {"seconds": round(hook_s, 2), "start": round(start, 4), "at_hook": round(hook_ratio, 4)},
        "drops": drops,
        "spikes": spikes,
        "points": len(pts),
        "at_quarters": {q: round(interpolate(timed, duration * q / 100), 4) for q in (25, 50, 75)},
    }


def reach_file_name(report: dict[str, Any]) -> str:
    """<start YYYYMMDD>__<createTime digits>__<id>.csv, so a later backfill of the same day sorts last."""
    start = re.sub(r"\D", "", report.get("startTime", ""))[:8] or "00000000"
    created = re.sub(r"\D", "", report.get("createTime", ""))[:14] or "0"
    return f"{start}__{created}__{report['id']}.csv"


def aggregate_reach(files: Iterable[Path]) -> tuple[dict[str, dict[str, Any]], str]:
    """Total impressions and impression-weighted CTR per video from reach CSVs.

    YouTube can post a day more than once (historical backfill); only the newest file per day is
    used. Column order isn't fixed, so columns are read by header name. The CSV's CTR scale (0-1
    or 0-100) isn't documented: values above 1 are taken as percent. Returns (per-video, scale).
    """
    newest: dict[str, Path] = {}
    for f in files:
        day = f.name.split("__", 1)[0]
        if day not in newest or f.name > newest[day].name:
            newest[day] = f
    imp: dict[str, float] = {}
    clicks: dict[str, float] = {}
    days: dict[str, set[str]] = {}
    ctrs: list[float] = []
    rows = []
    for day, f in sorted(newest.items()):
        with f.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                vid = (row.get("video_id") or "").strip()
                try:
                    n = float(row.get("video_thumbnail_impressions") or 0)
                    c = float(row.get("video_thumbnail_impressions_ctr") or 0)
                except ValueError:
                    continue
                if not vid or n <= 0:
                    continue
                rows.append((vid, n, c, day))
                ctrs.append(c)
    scale = "percent" if any(c > 1 for c in ctrs) else "fraction"
    div = 100.0 if scale == "percent" else 1.0
    for vid, n, c, day in rows:
        imp[vid] = imp.get(vid, 0) + n
        clicks[vid] = clicks.get(vid, 0) + n * c / div
        days.setdefault(vid, set()).add(day)
    out = {
        v: {"impressions": int(imp[v]), "ctr": round(clicks[v] / imp[v], 5), "days": len(days[v]),
            "first_day": min(days[v]), "last_day": max(days[v])}
        for v in imp
    }
    return out, scale


def load_draft_captions(draft: Path) -> tuple[list[dict[str, Any]], float]:
    """Text segments (start, end, text) of a CapCut draft, and the draft's duration in seconds."""
    d = json.loads(draft.read_text(encoding="utf-8"))
    texts = {m["id"]: m for m in d.get("materials", {}).get("texts", [])}
    caps = []
    for tr in d.get("tracks", []):
        if tr.get("type") != "text":
            continue
        for s in tr.get("segments", []):
            m = texts.get(s.get("material_id"))
            if m is None:
                continue
            try:
                text = json.loads(m["content"])["text"]
            except (KeyError, ValueError, TypeError):
                text = m.get("recognize_text", "")
            text = " ".join(str(text).split())
            if not text:
                continue
            start = s["target_timerange"]["start"] / US
            caps.append({"start": start, "end": start + s["target_timerange"]["duration"] / US,
                         "text": text, "subtitle": m.get("type") == "subtitle"})
    if any(c["subtitle"] for c in caps):
        caps = [c for c in caps if c["subtitle"]]
    caps.sort(key=lambda c: c["start"])
    duration = d.get("duration", 0) / US
    return caps, duration or (caps[-1]["end"] if caps else 0.0)


def load_caption_file(path: Path) -> tuple[list[dict[str, Any]], float]:
    """Lines (start, end, text) of a tools/captions `captions.json`, and its duration in seconds.

    The fallback when captions were burned in as an overlay video (Gods of Egypt Short): the CapCut
    draft then has no text track to read lines from.
    """
    d = json.loads(path.read_text(encoding="utf-8"))
    caps = [{"start": float(c["start"]), "end": float(c["end"]), "text": " ".join(str(c["text"]).split()),
             "subtitle": False}
            for c in d.get("captions", []) if str(c.get("text", "")).strip()]
    caps.sort(key=lambda c: c["start"])
    return caps, float(d.get("duration") or (caps[-1]["end"] if caps else 0.0))


def captions_between(caps: list[dict[str, Any]], t0: float, t1: float, pad: float = 1.0) -> list[dict[str, Any]]:
    return [c for c in caps if c["end"] > t0 - pad and c["start"] < t1 + pad]


def is_capcut_draft(path: Path) -> bool:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(d, dict) and "tracks" in d and "materials" in d


def newest_draft(project: Path) -> Path | None:
    drafts = [p for p in (project / "capcut").glob("*.json") if is_capcut_draft(p)]
    return max(drafts, key=lambda p: p.stat().st_mtime) if drafts else None


def merge_generated(existing: str | None, generated: str, title: str) -> str:
    block = f"{GEN_START}\n{generated.strip()}\n{GEN_END}"
    if existing and GEN_START in existing and GEN_END in existing:
        before, rest = existing.split(GEN_START, 1)
        after = rest.split(GEN_END, 1)[1]
        return before + block + after
    notes = "\n\n## Notes\n\nWritten by hand (Claude, Gemini, the user). `postmortem` never rewrites this section.\n"
    return f"# Post-mortem: {title}\n\n{block}{notes}"


# ---------------------------------------------------------------------------
# Pull
# ---------------------------------------------------------------------------

def fetch_channel(client: Client) -> dict[str, Any]:
    resp = client.get_json(f"{DATA_API}/channels", {"part": "snippet,contentDetails,statistics", "mine": "true"})
    items = resp.get("items") or []
    if not items:
        raise SystemExit("This login has no YouTube channel. Re-run auth and pick the channel's account.")
    ch = items[0]
    return {
        "id": ch["id"],
        "title": ch["snippet"]["title"],
        "published": ch["snippet"].get("publishedAt", "")[:10],
        "uploads": ch["contentDetails"]["relatedPlaylists"]["uploads"],
        "subscribers": int(ch.get("statistics", {}).get("subscriberCount", 0) or 0),
        "views": int(ch.get("statistics", {}).get("viewCount", 0) or 0),
    }


def fetch_videos(client: Client, uploads: str) -> list[dict[str, Any]]:
    ids, token = [], None
    while True:
        params = {"part": "contentDetails", "playlistId": uploads, "maxResults": 50}
        if token:
            params["pageToken"] = token
        resp = client.get_json(f"{DATA_API}/playlistItems", params)
        ids += [it["contentDetails"]["videoId"] for it in resp.get("items", [])]
        token = resp.get("nextPageToken")
        if not token:
            break
    videos = []
    for i in range(0, len(ids), 50):
        resp = client.get_json(f"{DATA_API}/videos", {"part": "snippet,contentDetails,statistics,status",
                                                      "id": ",".join(ids[i:i + 50])})
        for v in resp.get("items", []):
            videos.append({
                "id": v["id"],
                "title": v["snippet"]["title"],
                "published": v["snippet"].get("publishedAt", ""),
                "privacy": v.get("status", {}).get("privacyStatus", ""),
                "duration": parse_iso_duration(v["contentDetails"].get("duration", "")),
                "public_stats": {k: int(x) for k, x in v.get("statistics", {}).items() if str(x).isdigit()},
            })
    return videos


def analytics_query(client: Client, start: str, end: str, **params) -> list[dict[str, Any]]:
    base = {"ids": "channel==MINE", "startDate": start, "endDate": end}
    return analytics_rows(client.get_json(ANALYTICS_API, {**base, **params}))


def fetch_video_totals(client: Client, start: str, end: str) -> dict[str, dict[str, Any]]:
    out, index = {}, 1
    while True:
        rows = analytics_query(client, start, end, metrics=VIDEO_TOTAL_METRICS, dimensions="video",
                               sort="-views", maxResults=200, startIndex=index)
        for r in rows:
            out[r.pop("video")] = r
        if len(rows) < 200:
            return out
        index += 200


def fetch_retention(client: Client, video_id: str, start: str, end: str) -> list[dict[str, float]]:
    common = {"dimensions": "elapsedVideoTimeRatio", "filters": f"video=={video_id}"}
    try:
        rows = analytics_query(client, start, end, metrics="audienceWatchRatio,relativeRetentionPerformance", **common)
    except ApiError as e:
        if e.status != 400:
            raise
        rows = analytics_query(client, start, end, metrics="audienceWatchRatio", **common)
    return [{"ratio": r["elapsedVideoTimeRatio"], "watch": r["audienceWatchRatio"],
             **({"relative": r["relativeRetentionPerformance"]} if "relativeRetentionPerformance" in r else {})}
            for r in rows]


def fetch_traffic(client: Client, video_id: str, start: str, end: str) -> dict[str, dict[str, Any]]:
    rows = analytics_query(client, start, end, metrics="views,estimatedMinutesWatched",
                           dimensions="insightTrafficSourceType", filters=f"video=={video_id}", sort="-views")
    return {r.pop("insightTrafficSourceType"): r for r in rows}


def download_reach(client: Client, out_dir: Path) -> int:
    """Download every reach report not already saved. Reports expire after 30-60 days, so pull often."""
    jobs = client.get_json(f"{REPORTING_API}/jobs").get("jobs", [])
    new = 0
    for job in jobs:
        rtype = job.get("reportTypeId")
        if rtype not in REACH_REPORT_TYPES:
            continue
        folder = out_dir / rtype
        folder.mkdir(parents=True, exist_ok=True)
        have = {p.name.rsplit("__", 1)[-1] for p in folder.glob("*.csv")}
        token = None
        while True:
            resp = client.get_json(f"{REPORTING_API}/jobs/{job['id']}/reports", {"pageToken": token} if token else None)
            for rep in resp.get("reports", []):
                if f"{rep['id']}.csv" in have:
                    continue
                (folder / reach_file_name(rep)).write_text(client.get_text(rep["downloadUrl"]), encoding="utf-8")
                new += 1
            token = resp.get("nextPageToken")
            if not token:
                break
    return new


def linked_projects(ch_dir: Path) -> dict[str, dict[str, Any]]:
    out = {}
    for f in ch_dir.glob("projects/*/*/youtube.json"):
        try:
            vid = json.loads(f.read_text(encoding="utf-8"))["video_id"]
        except (OSError, ValueError, KeyError):
            continue
        out[vid] = {"project": f.parent.relative_to(ch_dir).as_posix(),
                    "format": "short" if f.parent.parent.name == "shorts" else "long"}
    return out


def pull_channel(client: Client, channel: str, ch_dir: Path, today: date | None = None) -> dict[str, Any]:
    today = today or datetime.now(timezone.utc).date()
    end = today.isoformat()
    info = fetch_channel(client)
    start = info["published"] or "2005-04-23"
    print(f"Channel: {info['title']} ({info['id']})")

    videos = fetch_videos(client, info["uploads"])
    print(f"  {len(videos)} uploads")
    totals = fetch_video_totals(client, start, end)
    links = linked_projects(ch_dir)
    for v in videos:
        v["analytics"] = totals.get(v["id"], {})
        link = links.get(v["id"])
        v["project"] = link["project"] if link else None
        v["format"] = link["format"] if link else ("short" if 0 < v["duration"] <= SHORTS_MAX_SECONDS else "long")
        v["format_source"] = "project" if link else "length"
        v["retention"], v["traffic"] = [], {}
        if not v["analytics"].get("views"):
            continue
        vstart = analytics_day(v["published"]) if v["published"] else start
        v["retention"] = fetch_retention(client, v["id"], vstart, end)
        v["traffic"] = fetch_traffic(client, v["id"], vstart, end)
        v["retention_summary"] = analyze_retention(v["retention"], v["duration"], v["format"])

    out_dir = ch_dir / "analytics"
    try:
        n_new = download_reach(client, out_dir / "reach")
        print(f"  reach reports: {n_new} new")
    except ApiError as e:
        print(f"  reach reports skipped ({e}). Is the YouTube Reporting API enabled, and did you run reach-job?")
    reach, scale = aggregate_reach((out_dir / "reach").glob("*/*.csv"))
    for v in videos:
        v["reach"] = reach.get(v["id"])

    snapshot = {"pulled": datetime.now(timezone.utc).isoformat(timespec="seconds"), "channel_slug": channel,
                "channel": info, "range": [start, end], "reach_ctr_scale": scale, "videos": videos}
    (out_dir / "history").mkdir(parents=True, exist_ok=True)
    text = json.dumps(snapshot, indent=2, ensure_ascii=False)
    (out_dir / "latest.json").write_text(text, encoding="utf-8")
    (out_dir / "history" / f"{end}.json").write_text(text, encoding="utf-8")
    (out_dir / "OVERVIEW.md").write_text(render_overview(snapshot), encoding="utf-8")
    return snapshot


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------

def _pct(x: Any, digits: int = 1) -> str:
    return "–" if x is None else f"{100 * float(x):.{digits}f}%"


def render_overview(snap: dict[str, Any]) -> str:
    ch = snap["channel"]
    lines = [
        f"# Analytics overview: {ch['title']}",
        "",
        f"Pulled {snap['pulled']} for {snap['range'][0]} to {snap['range'][1]} by `tools/analytics/youtube_analytics.py pull`. "
        "YouTube's numbers run 2-3 days behind. CTR comes from the daily reach reports and covers only the days downloaded.",
        "",
        f"Subscribers {ch['subscribers']:,} · lifetime views {ch['views']:,}",
        "",
        "| Published | Format | Title | Live views | Analytics views | Avg view | Avg % | Hook kept | Impressions | CTR | Subs +/- | Project |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for v in sorted(snap["videos"], key=lambda v: v["published"], reverse=True):
        a, r, rs = v.get("analytics") or {}, v.get("reach") or {}, v.get("retention_summary") or {}
        hook = rs.get("hook")
        hook_txt = f"{_pct(hook['at_hook'], 0)} @{hook['seconds']:.0f}s" if hook else "–"
        subs = f"+{a.get('subscribersGained', 0)}/-{a.get('subscribersLost', 0)}" if a else "–"
        fmt = v["format"] + ("" if v["format_source"] == "project" else "?")
        title = v["title"].replace("|", "/")
        if v["privacy"] != "public":
            title += f" ({v['privacy']})"
        live = (v.get("public_stats") or {}).get("viewCount")
        live_txt = f"{live:,}" if live is not None else "–"
        avd = fmt_ts(a["averageViewDuration"]) if a.get("averageViewDuration") is not None else "–"
        avp = f"{a['averageViewPercentage']:.0f}%" if a.get("averageViewPercentage") is not None else "–"
        lines.append(
            f"| {v['published'][:10]} | {fmt} | {title} | {live_txt} | {a.get('views', 0):,} | {avd} | {avp} | {hook_txt} | "
            f"{r.get('impressions', 0):,} | {_pct(r.get('ctr'))} | {subs} | {v['project'] or 'not linked'} |"
        )
    lines += [
        "",
        "`format?` means the format was guessed from length; run `link <project> <video>` to tie a video to its project.",
        "Hook kept = share of viewers still watching at 30 s (long) or 3 s (Shorts); Shorts can pass 100% from replays.",
        "Live views come from the YouTube Data API (near-realtime); Analytics views and all other metrics come from the Analytics/Reporting APIs (2-3 day lag).",
        "",
    ]
    return "\n".join(lines)


def render_postmortem(v: dict[str, Any], snap: dict[str, Any], caps: list[dict[str, Any]] | None,
                      draft: Path | None, draft_duration: float | None) -> str:
    a, r, rs = v.get("analytics") or {}, v.get("reach") or {}, v.get("retention_summary") or {}
    dur = v["duration"]
    L = [
        f"Video: [{v['title']}](https://youtu.be/{v['id']}) · {v['format']} · {fmt_ts(dur)} · {v['privacy']} · "
        f"published {v['published'][:10]}",
        f"Data pulled {snap['pulled']} (YouTube runs 2-3 days behind). Measured numbers; the readings under "
        "each drop are [observed] guesses until someone watches the cut.",
        "",
        "## Totals",
        "",
        f"- Views {a.get('views', 0):,} · watch time {a.get('estimatedMinutesWatched', 0):,} min · "
        f"avg view {fmt_ts(a.get('averageViewDuration') or 0)} ({a.get('averageViewPercentage', 0):.0f}%)",
        f"- Likes {a.get('likes', 0)} · comments {a.get('comments', 0)} · shares {a.get('shares', 0)} · "
        f"subs +{a.get('subscribersGained', 0)}/-{a.get('subscribersLost', 0)}",
    ]
    if r:
        L.append(f"- Impressions {r['impressions']:,} · CTR {_pct(r['ctr'])} ({r['days']} days, {r['first_day']}–{r['last_day']}; "
                 f"CSV scale read as {snap.get('reach_ctr_scale')})")
    else:
        L.append("- Impressions / CTR: no reach data yet (run `reach-job` once, then `pull` after ~2 days)")
    if v.get("traffic"):
        L += ["", "## Traffic sources", "", "| Source | Views | Watch min |", "|---|---:|---:|"]
        L += [f"| {k} | {t.get('views', 0):,} | {t.get('estimatedMinutesWatched', 0):,} |" for k, t in v["traffic"].items()]

    L += ["", "## Retention", ""]
    hook = rs.get("hook")
    if not hook:
        L.append("No retention curve yet. YouTube needs more views, or the data hasn't landed (2-3 days).")
        return "\n".join(L)
    q = rs.get("at_quarters", {})
    L.append(f"- Still watching at {hook['seconds']:.0f} s (hook): **{_pct(hook['at_hook'])}** (first point {_pct(hook['start'])})")
    L.append(f"- At 25% / 50% / 75% of runtime: {_pct(q.get(25))} / {_pct(q.get(50))} / {_pct(q.get(75))}")
    if v["format"] == "short":
        L.append("- Shorts: values above 100% mean replays. The 'viewed vs swiped away' split is only in Studio.")

    if caps is None:
        L += ["", "No CapCut draft found, so drops are timestamps only. Pass `--draft <draft_content.json>` "
              "(the draft you exported the upload from)."]
    else:
        L += ["", f"Lines on screen come from `{draft.name}`" + (
            f" ({fmt_ts(draft_duration)} long)." if draft_duration else ".")]
        if draft_duration and abs(draft_duration - dur) > 1.0:
            L.append(f"**Warning:** the draft is {fmt_ts(draft_duration)} but the upload is {fmt_ts(dur)}. "
                     "It's probably not the cut you uploaded, so the lines below may be off.")

    def lines_at(t0: float, t1: float) -> str:
        if caps is None:
            return ""
        hits = captions_between(caps, t0, t1)
        return " / ".join(f"“{c['text']}”" for c in hits) or "(no caption on screen)"

    L += ["", "### Steepest drops (3% windows, hook and last 5% excluded)", ""]
    if rs["drops"]:
        L += ["| # | From | To | Viewers lost | On screen |", "|---|---|---|---:|---|"]
        for n, d in enumerate(rs["drops"], 1):
            L.append(f"| {n} | {fmt_ts(d['t0'])} | {fmt_ts(d['t1'])} | {100 * d['loss']:.1f} pts | {lines_at(d['t0'], d['t1'])} |")
    else:
        L.append("No drops outside the hook and outro.")
    if rs["spikes"]:
        L += ["", "### Rewatched moments (curve goes up)", "", "| From | To | Gain | On screen |", "|---|---|---:|---|"]
        for s in rs["spikes"]:
            L.append(f"| {fmt_ts(s['t0'])} | {fmt_ts(s['t1'])} | +{100 * s['gain']:.1f} pts | {lines_at(s['t0'], s['t1'])} |")

    L += ["", "### Watch-list for Gemini", "",
          "Watch each window in the final export and say what's on screen and in the audio when viewers leave. "
          "Cut a review proxy per window (AGENTS.md media rules) rather than attaching the full export:", "", "```"]
    windows = [(f"hook", 0.0, hook["seconds"] + 2)] + [
        (f"drop{n}", max(0.0, d["t0"] - 5), min(dur, d["t1"] + 3)) for n, d in enumerate(rs["drops"], 1)]
    for name, t0, t1 in windows:
        L.append(f"ffmpeg -ss {t0:.1f} -to {t1:.1f} -i <final_export.mp4> -vf scale=-2:540,fps=24 "
                 f"-c:v libx264 -crf 31 -c:a aac -b:a 64k {name}.mp4")
    L.append("```")
    return "\n".join(L)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_auth(args) -> int:
    channel_dir(args.channel)
    creds = load_credentials(args.channel)
    info = fetch_channel(GoogleClient(creds))
    print(f"Logged in. '{args.channel}' -> YouTube channel '{info['title']}' ({info['id']}).")
    print(f"Token saved to {token_path(args.channel)} (outside the repo).")
    print("If that's the wrong channel, delete the token file and run auth again, picking the other account.")
    return 0


def cmd_reach_job(args) -> int:
    channel_dir(args.channel)
    client = GoogleClient(load_credentials(args.channel))
    jobs = client.get_json(f"{REPORTING_API}/jobs").get("jobs", [])
    for rtype in REACH_REPORT_TYPES:
        existing = [j for j in jobs if j.get("reportTypeId") == rtype]
        if existing:
            print(f"{rtype}: job already exists ({existing[0]['id']}, created {existing[0].get('createTime', '?')}).")
            continue
        job = client.post_json(f"{REPORTING_API}/jobs", {"reportTypeId": rtype, "name": f"ra-tuberunner {rtype}"})
        print(f"{rtype}: job created ({job['id']}). YouTube posts the first reports within ~48 h, "
              f"plus the previous 30 days. Run `pull` at least every 3-4 weeks so none expire.")
    return 0


def cmd_pull(args) -> int:
    ch_dir = channel_dir(args.channel)
    client = GoogleClient(load_credentials(args.channel))
    snap = pull_channel(client, args.channel, ch_dir)
    print(f"Wrote {(ch_dir / 'analytics' / 'OVERVIEW.md').relative_to(REPO_ROOT)} ({len(snap['videos'])} videos).")
    return 0


def cmd_link(args) -> int:
    ctx = project_context(args.project)
    vid = parse_video_id(args.video)
    path = args.project / "youtube.json"
    path.write_text(json.dumps({"video_id": vid, "url": f"https://youtu.be/{vid}"}, indent=2) + "\n", encoding="utf-8")
    print(f"Linked {ctx['format']} project '{ctx['name']}' to {vid} ({path}).")
    return 0


def cmd_postmortem(args) -> int:
    project = args.project
    ctx = project_context(project)
    link = project / "youtube.json"
    if not link.exists():
        raise SystemExit(f"No {link}. Run: link {project} <video-id-or-url>")
    vid = json.loads(link.read_text(encoding="utf-8"))["video_id"]
    latest = ctx["channel_dir"] / "analytics" / "latest.json"
    if not latest.exists():
        raise SystemExit(f"No analytics pulled yet. Run: pull --channel {ctx['channel']}")
    snap = json.loads(latest.read_text(encoding="utf-8"))
    v = next((x for x in snap["videos"] if x["id"] == vid), None)
    if v is None:
        raise SystemExit(f"{vid} isn't in the last pull ({snap['pulled']}). Run pull again.")
    v["format"] = ctx["format"]
    v["retention_summary"] = analyze_retention(v.get("retention", []), v["duration"], ctx["format"])

    draft = args.draft or newest_draft(project)
    caps, ddur, source = None, None, draft
    if draft:
        caps, ddur = load_draft_captions(draft)
        if not args.draft:
            print(f"Using the newest CapCut draft in capcut/: {draft.name}. Pass --draft if the upload came from another.")
    cap_file = project / "captions" / "captions.json"
    if not caps and cap_file.exists():
        # Burned-in caption overlay: the draft has no text track, so read the lines tools/captions rendered.
        # The draft's length (the exported timeline) still drives the length check when there is one.
        caps, cap_dur = load_caption_file(cap_file)
        ddur, source = ddur or cap_dur, cap_file
        print(f"No caption text in the draft; reading lines from {cap_file.relative_to(project).as_posix()}.")
    out = project / "POSTMORTEM.md"
    existing = out.read_text(encoding="utf-8") if out.exists() else None
    out.write_text(merge_generated(existing, render_postmortem(v, snap, caps, source, ddur), ctx["name"]), encoding="utf-8")
    print(f"Wrote {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn, hlp in (("auth", cmd_auth, "log in once per channel"),
                          ("reach-job", cmd_reach_job, "one-time: start the daily impressions/CTR reports"),
                          ("pull", cmd_pull, "fetch the channel's analytics")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("--channel", required=True, help="channel folder name, under niches/<niche>/channels/")
        p.set_defaults(fn=fn)
    p = sub.add_parser("link", help="tie a project folder to its uploaded video")
    p.add_argument("project", type=Path)
    p.add_argument("video", help="video id or YouTube URL")
    p.set_defaults(fn=cmd_link)
    p = sub.add_parser("postmortem", help="write POSTMORTEM.md for a linked project from the last pull")
    p.add_argument("project", type=Path)
    p.add_argument("--draft", type=Path, help="the CapCut draft_content.json the upload was exported from")
    p.set_defaults(fn=cmd_postmortem)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
