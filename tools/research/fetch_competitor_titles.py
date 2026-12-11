"""Fetch, cache, and analyze competitor YouTube titles using yt-dlp."""

from __future__ import annotations

import argparse
import json
import re
import statistics
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import yt_dlp

from fetch_competitor_scripts import (
    DEFAULT_NICHE,
    _extract_video_id,
    _flatten_entries,
    _format_duration,
    research_dir,
    strip_emoji,
)
from fetch_competitor_thumbnails import slugify_title

DEFAULT_OUTPUT_DIR = research_dir(DEFAULT_NICHE, "titles") / "competitor"
DEFAULT_CACHE_DIR = Path(".cache") / "titles"
DEFAULT_TOP_N = 100
DEFAULT_RECENT_N = 100

_COMMON_ACRONYMS = frozenset(
    {
        "USA",
        "CIA",
        "FBI",
        "NASA",
        "WW2",
        "WWII",
        "WWI",
        "AI",
        "TV",
        "CEO",
        "VIP",
        "UFO",
        "DNA",
        "NPC",
        "PTSD",
        "USSR",
        "UK",
        "UN",
        "EU",
        "SCP",
        "NYC",
        "LA",
        "VR",
        "ATM",
        "POV",
        "IQ",
        "SWAT",
        "KGB",
        "SAS",
        "MI6",
        "NSA",
        "DEA",
        "ATF",
        "CDC",
        "WHO",
        "ISO",
    }
)

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
        "but",
        "by",
        "for",
        "from",
        "had",
        "has",
        "have",
        "he",
        "her",
        "hers",
        "him",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "it's",
        "just",
        "of",
        "on",
        "only",
        "or",
        "out",
        "she",
        "so",
        "that",
        "the",
        "their",
        "them",
        "then",
        "they",
        "this",
        "to",
        "up",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "why",
        "will",
        "with",
    }
)

_CONNECTOR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("but", re.compile(r"\bbut\b", re.IGNORECASE)),
    ("only_to", re.compile(r"\bonly to\b", re.IGNORECASE)),
    (
        "unaware_or_not_knowing",
        re.compile(
            r"\b(?:unaware|not knowing|unknowingly|without knowing)\b",
            re.IGNORECASE,
        ),
    ),
    ("so", re.compile(r"\bso\b", re.IGNORECASE)),
    ("after", re.compile(r"\bafter\b", re.IGNORECASE)),
    ("when", re.compile(r"\bwhen\b", re.IGNORECASE)),
    ("until", re.compile(r"\buntil\b", re.IGNORECASE)),
    ("where", re.compile(r"\bwhere\b", re.IGNORECASE)),
    ("while", re.compile(r"\bwhile\b", re.IGNORECASE)),
    (
        "to_save_or_in_order_to",
        re.compile(r"\b(?:in order to|to save|to survive|to escape|to stop)\b", re.IGNORECASE),
    ),
    ("causing", re.compile(r"\bcausing\b", re.IGNORECASE)),
    ("must_or_forced_to", re.compile(r"\b(?:must|forced to|has to|have to)\b", re.IGNORECASE)),
)

_TIME_WORLD_OPENER_RE = re.compile(
    r"^(?:in\s+(?:the\s+)?(?:future|\d{4}|this\s+world|a\s+world)|"
    r"\d+\s+years?\s+(?:after|later)|"
    r"every\s+time\b|"
    r"(?:a\s+)?(?:world|prison|town|island|city|planet|school|hotel|village)\s+where\b)",
    re.IGNORECASE,
)

_ANONYMOUS_PROTAGONIST_RE = re.compile(
    r"^(?:(?:a|an|the|two|three|four|five|young|old|poor|rich|blind|deaf|alone)\s+)?"
    r"(?:man|woman|girl|boy|teen|teens|kid|kids|child|children|couple|sisters|brothers|"
    r"family|mother|mom|father|dad|husband|wife|he|she|they)\b",
    re.IGNORECASE,
)

_THREAT_PHENOMENON_RE = re.compile(
    r"^(?:(?:a|an|the)\s+)?"
    r"(?:deadly|mysterious|prehistoric|giant|ancient|cursed|evil|alien|aliens|zombie|"
    r"zombies|vampire|vampires|monster|monsters|virus|parasite|creature|creatures|"
    r"rain|fog|earthquake|nuclear|super\s+soldiers)\b",
    re.IGNORECASE,
)

_ROLE_GROUP_RE = re.compile(
    r"^(?:(?:a|an|the|us|retired|underpaid|corrupt|evil|twisted|genius|famous|trapped|"
    r"desperate|wealthy|rich|toxic|rogue|secret|bunch\s+of)\s+)*"
    r"(?:soldier|soldiers|pilot|pilots|astronaut|astronauts|scientist|scientists|"
    r"doctor|doctors|hitman|assassin|criminal|criminals|thief|prisoner|prisoners|"
    r"inmate|inmates|worker|workers|police|cop|cops|government|cia|nasa|king|queen|"
    r"vikings|hunter|hunters|miner|miners|maid|driver|bus\s+driver|influencer|"
    r"influencers|tourist|tourists|survivor|survivors|human|humans|people|millions|"
    r"billionaire|billionaires|dictator|president|teacher|student|students|"
    r"guard|guards|crew|team|army|cult|clan)\b",
    re.IGNORECASE,
)

_WORLD_RULE_BODY_RE = re.compile(
    r"\b(?:in\s+future|in\s+\d{4}|in\s+this\s+world|world\s+where|prison\s+where|"
    r"every\s+time|years?\s+after)\b",
    re.IGNORECASE,
)

_IRONY_BODY_RE = re.compile(
    r"\b(?:unaware|not knowing|unknowingly|without knowing|thinking\s+it'?s|"
    r"secretly|hiding\s+as|is\s+actually|faking)\b",
    re.IGNORECASE,
)


def normalize_title(title: str) -> str:
    """Strip emoji, convert curly quotes/apostrophes to ASCII, and normalize whitespace."""
    cleaned = strip_emoji(title or "")
    cleaned = (
        cleaned.replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
    )
    return re.sub(r"\s+", " ", cleaned).strip()


def _extract_all_caps_words(normalized: str) -> list[str]:
    """Return emphasis ALL-CAPS words (>=3 letters), excluding known acronyms."""
    found: list[str] = []
    for raw_token in normalized.split():
        token = raw_token.strip(".,!?:;\"'()[]{}—–-/")
        if not token:
            continue
        letter_count = sum(1 for ch in token if ch.isalpha())
        if letter_count >= 3 and token.isupper() and token not in _COMMON_ACRONYMS:
            found.append(token)
    return found


def _classify_opener(normalized: str) -> str:
    """Classify the opening subject/frame of a title."""
    if _TIME_WORLD_OPENER_RE.match(normalized):
        return "time_or_world_setting"
    if _ANONYMOUS_PROTAGONIST_RE.match(normalized):
        return "anonymous_protagonist"
    if _THREAT_PHENOMENON_RE.match(normalized):
        return "threat_or_phenomenon"
    if _ROLE_GROUP_RE.match(normalized):
        return "role_or_group"
    return "other"


def _classify_archetype(normalized: str, opener_type: str, connectors: list[str]) -> str:
    """Assign the primary structural archetype of a Movie Recaps-style title."""
    conn_set = set(connectors)
    if opener_type == "time_or_world_setting" or _WORLD_RULE_BODY_RE.search(normalized):
        return "world_rule_dystopia"
    if "unaware_or_not_knowing" in conn_set or _IRONY_BODY_RE.search(normalized):
        return "dramatic_irony_trap"
    if "but" in conn_set or "only_to" in conn_set:
        return "premise_twist_but_only_to"
    if conn_set & {"so", "causing", "after", "when", "until"}:
        return "escalating_consequence"
    return "high_concept_hook"


def _compute_title_case_ratio(normalized: str) -> float:
    """Return share of non-stopword alphabetic tokens starting with an uppercase letter."""
    eligible = 0
    capitalized = 0
    for raw_token in normalized.split():
        token = raw_token.strip(".,!?:;\"'()[]{}—–-/$%0123456789")
        if not token or not any(ch.isalpha() for ch in token):
            continue
        if token.lower() in _STOPWORDS:
            continue
        eligible += 1
        first_alpha = next((ch for ch in token if ch.isalpha()), "")
        if first_alpha.isupper():
            capitalized += 1
    if eligible == 0:
        return 0.0
    return round(capitalized / eligible, 4)


def analyze_title(title: str) -> dict[str, Any]:
    """Compute structural, lexical, and formatting features for one video title."""
    normalized = normalize_title(title)
    words = normalized.split() if normalized else []
    all_caps_words = _extract_all_caps_words(normalized)

    punctuation = {
        "comma": "," in normalized,
        "colon": ":" in normalized,
        "dash": bool(re.search(r"(?:\s-\s|[\u2014\u2013])", normalized)),
        "ellipsis": "..." in normalized or "\u2026" in normalized,
        "question": "?" in normalized,
        "exclamation": "!" in normalized,
        "quote": '"' in normalized,
        "equals": "=" in normalized,
        "parens_or_brackets": any(ch in normalized for ch in "()[]"),
    }

    connectors = [name for name, pat in _CONNECTOR_PATTERNS if pat.search(normalized)]
    opener_type = _classify_opener(normalized)
    archetype = _classify_archetype(normalized, opener_type, connectors)
    title_case_ratio = _compute_title_case_ratio(normalized)

    return {
        "normalized_title": normalized,
        "word_count": len(words),
        "char_count": len(normalized),
        "has_number": bool(re.search(r"\d", normalized)),
        "has_all_caps_word": bool(all_caps_words),
        "all_caps_words": all_caps_words,
        "punctuation": punctuation,
        "connectors": connectors,
        "opener_type": opener_type,
        "archetype": archetype,
        "title_case_ratio": title_case_ratio,
    }


def _percentile(sorted_values: list[int | float], pct: float) -> float:
    """Compute linear-interpolated percentile (0..100) from sorted numeric values."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = (len(sorted_values) - 1) * (pct / 100.0)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = pos - lo
    return float(sorted_values[lo] * (1.0 - frac) + sorted_values[hi] * frac)


def _numeric_summary(values: list[int | float]) -> dict[str, float | int] | None:
    """Return min/p10/median/mean/p90/max summary for numeric values."""
    if not values:
        return None
    ordered = sorted(values)
    return {
        "min": ordered[0],
        "p10": round(_percentile(ordered, 10), 1),
        "median": round(float(statistics.median(ordered)), 1),
        "mean": round(float(statistics.mean(ordered)), 1),
        "p90": round(_percentile(ordered, 90), 1),
        "max": ordered[-1],
    }


def _group_breakdown(
    records: list[dict[str, Any]],
    extractor: Callable[[dict[str, Any]], list[str]],
) -> dict[str, dict[str, Any]]:
    """Aggregate count, share percentage, and median views for categorical tags."""
    total = len(records)
    buckets: dict[str, list[int | None]] = {}
    for rec in records:
        views = rec.get("view_count")
        for key in extractor(rec):
            buckets.setdefault(key, []).append(views)

    ordered = sorted(buckets.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    result: dict[str, dict[str, Any]] = {}
    for key, view_list in ordered:
        valid_views = [v for v in view_list if v is not None]
        result[key] = {
            "count": len(view_list),
            "pct": round((len(view_list) / total) * 100.0, 1) if total else 0.0,
            "median_views": int(round(statistics.median(valid_views))) if valid_views else None,
        }
    return result


def summarize_corpus(videos: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute aggregate title, view, length, archetype, and lexical metrics for a corpus."""
    enriched: list[dict[str, Any]] = []
    for item in videos:
        analysis = item.get("analysis") or analyze_title(str(item.get("title") or ""))
        enriched.append({**item, "analysis": analysis})

    count = len(enriched)
    if count == 0:
        return {
            "count": 0,
            "views": None,
            "duration_sec": None,
            "word_count": None,
            "char_count": None,
            "feature_rates": {},
            "opener_breakdown": {},
            "archetype_breakdown": {},
            "connector_breakdown": {},
            "top_words": [],
            "top_all_caps_words": [],
        }

    views = [int(r["view_count"]) for r in enriched if r.get("view_count") is not None]
    durations = [float(r["duration"]) for r in enriched if r.get("duration") is not None]
    word_counts = [int(r["analysis"]["word_count"]) for r in enriched]
    char_counts = [int(r["analysis"]["char_count"]) for r in enriched]

    punct_keys = tuple(enriched[0]["analysis"]["punctuation"].keys())
    feature_rates: dict[str, float] = {
        "has_number": round(
            sum(1 for r in enriched if r["analysis"]["has_number"]) / count * 100.0, 1
        ),
        "has_all_caps_word": round(
            sum(1 for r in enriched if r["analysis"]["has_all_caps_word"]) / count * 100.0, 1
        ),
        "title_case_dominant": round(
            sum(1 for r in enriched if r["analysis"]["title_case_ratio"] >= 0.8) / count * 100.0,
            1,
        ),
    }
    for pkey in punct_keys:
        feature_rates[f"punct_{pkey}"] = round(
            sum(1 for r in enriched if r["analysis"]["punctuation"][pkey]) / count * 100.0, 1
        )

    word_counter: Counter[str] = Counter()
    caps_counter: Counter[str] = Counter()
    for r in enriched:
        norm = r["analysis"]["normalized_title"]
        for raw_tok in norm.split():
            tok = raw_tok.strip(".,!?:;\"'()[]{}—–-/$%").lower()
            if len(tok) >= 2 and any(ch.isalpha() for ch in tok) and tok not in _STOPWORDS:
                word_counter[tok] += 1
        for cap_word in r["analysis"]["all_caps_words"]:
            caps_counter[cap_word] += 1

    return {
        "count": count,
        "views": _numeric_summary(views),
        "duration_sec": _numeric_summary(durations),
        "word_count": _numeric_summary(word_counts),
        "char_count": _numeric_summary(char_counts),
        "feature_rates": feature_rates,
        "opener_breakdown": _group_breakdown(enriched, lambda r: [r["analysis"]["opener_type"]]),
        "archetype_breakdown": _group_breakdown(enriched, lambda r: [r["analysis"]["archetype"]]),
        "connector_breakdown": _group_breakdown(enriched, lambda r: r["analysis"]["connectors"]),
        "top_words": [{"word": w, "count": c} for w, c in word_counter.most_common(25)],
        "top_all_caps_words": [{"word": w, "count": c} for w, c in caps_counter.most_common(15)],
    }


def list_channel_videos_in_order(
    channel_url: str,
    max_scan: int = 0,
) -> tuple[str, list[dict[str, Any]]]:
    """List channel videos in YouTube /videos upload order (newest first)."""
    opts: dict[str, Any] = {
        "extract_flat": "in_playlist",
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "source_address": "0.0.0.0",
        "socket_timeout": 30,
        "retries": 5,
    }
    if max_scan > 0:
        opts["playlistend"] = max_scan

    with yt_dlp.YoutubeDL(opts) as ydl:
        playlist_info = ydl.extract_info(channel_url, download=False) or {}

    channel_title = strip_emoji(
        str(
            playlist_info.get("channel")
            or playlist_info.get("uploader")
            or playlist_info.get("title")
            or "Unknown Channel"
        )
    ).strip()

    raw_entries = _flatten_entries(list(playlist_info.get("entries") or []))
    seen_ids: set[str] = set()
    videos: list[dict[str, Any]] = []

    for entry in raw_entries:
        vid_id = _extract_video_id(entry)
        if not vid_id or vid_id in seen_ids:
            continue
        seen_ids.add(vid_id)
        view_count = entry.get("view_count")
        videos.append(
            {
                "upload_rank": len(videos) + 1,
                "id": vid_id,
                "title": normalize_title(str(entry.get("title") or "")),
                "view_count": int(view_count) if view_count is not None else None,
                "duration": entry.get("duration"),
                "url": f"https://www.youtube.com/watch?v={vid_id}",
            }
        )

    return channel_title, videos


def _enrich_videos(videos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach title analysis dicts and normalized titles to each video record."""
    enriched: list[dict[str, Any]] = []
    for v in videos:
        analysis = analyze_title(str(v.get("title") or ""))
        enriched.append({**v, "title": analysis["normalized_title"], "analysis": analysis})
    return enriched


def _fmt_views(views: int | float | None) -> str:
    """Format a view count or return 'n/a'."""
    if views is None:
        return "n/a"
    return f"{int(round(views)):,}"


def _build_report_markdown(
    *,
    channel_title: str,
    channel_url: str,
    total_found: int,
    summary_all: dict[str, Any],
    summary_top: dict[str, Any],
    summary_recent: dict[str, Any],
    top_records: list[dict[str, Any]],
    recent_records: list[dict[str, Any]],
) -> str:
    """Render a clean Markdown report comparing Full Channel, Top-N, and Recent-N stats."""
    lines: list[str] = [
        f"# Title Analysis Report: {channel_title}",
        "",
        f"- **Channel URL:** {channel_url}",
        f"- **Total videos scanned:** {total_found}",
        f"- **Top-N slice:** {summary_top['count']} | **Recent-N slice:** {summary_recent['count']}",
        "",
        "## Corpus Comparison (All vs Top-N vs Recent-N)",
        "",
        "| Metric | All Videos | All-Time Top-N | Recent-N |",
        "| --- | --- | --- | --- |",
    ]

    def _stat_row(label: str, getter: Callable[[dict[str, Any]], str]) -> None:
        lines.append(
            f"| {label} | {getter(summary_all)} | {getter(summary_top)} | {getter(summary_recent)} |"
        )

    _stat_row("Count", lambda s: str(s["count"]))
    _stat_row(
        "Median views",
        lambda s: _fmt_views((s.get("views") or {}).get("median")),
    )
    _stat_row(
        "Max views",
        lambda s: _fmt_views((s.get("views") or {}).get("max")),
    )
    _stat_row(
        "Median duration (s)",
        lambda s: str((s.get("duration_sec") or {}).get("median", "n/a")),
    )
    _stat_row(
        "Words (min / median / p90 / max)",
        lambda s: (
            f"{s['word_count']['min']} / {s['word_count']['median']} / "
            f"{s['word_count']['p90']} / {s['word_count']['max']}"
            if s.get("word_count")
            else "n/a"
        ),
    )
    _stat_row(
        "Chars (min / median / p90 / max)",
        lambda s: (
            f"{s['char_count']['min']} / {s['char_count']['median']} / "
            f"{s['char_count']['p90']} / {s['char_count']['max']}"
            if s.get("char_count")
            else "n/a"
        ),
    )
    for feat_label, feat_key in (
        ("Title Case dominant (>=80%)", "title_case_dominant"),
        ("Contains number", "has_number"),
        ("Contains emphasis ALL-CAPS", "has_all_caps_word"),
        ("Contains comma", "punct_comma"),
        ("Contains colon", "punct_colon"),
        ("Contains dash", "punct_dash"),
        ("Contains ellipsis", "punct_ellipsis"),
        ("Contains quote", "punct_quote"),
    ):
        _stat_row(
            feat_label,
            lambda s, k=feat_key: f"{s['feature_rates'].get(k, 0.0)}%",
        )

    def _append_breakdown(title: str, key: str) -> None:
        lines.extend(
            [
                "",
                f"## {title}",
                "",
                "| Category | All (n / % / median views) | Top-N (n / % / median views) | Recent-N (n / % / median views) |",
                "| --- | --- | --- | --- |",
            ]
        )
        all_keys: list[str] = []
        for s in (summary_all, summary_top, summary_recent):
            for k in (s.get(key) or {}):
                if k not in all_keys:
                    all_keys.append(k)
        for cat in all_keys:
            cells = []
            for s in (summary_all, summary_top, summary_recent):
                entry = (s.get(key) or {}).get(cat)
                if entry:
                    cells.append(
                        f"{entry['count']} / {entry['pct']}% / {_fmt_views(entry['median_views'])}"
                    )
                else:
                    cells.append("0 / 0.0% / n/a")
            lines.append(f"| `{cat}` | {cells[0]} | {cells[1]} | {cells[2]} |")

    _append_breakdown("Archetype Breakdown", "archetype_breakdown")
    _append_breakdown("Opener Type Breakdown", "opener_breakdown")
    _append_breakdown("Connector Breakdown", "connector_breakdown")

    lines.extend(["", "## Top Recurring Content Words (All Videos)", ""])
    top_words_str = ", ".join(f"`{w['word']}` ({w['count']})" for w in summary_all["top_words"])
    lines.append(top_words_str or "None")

    lines.extend(["", "## Top ALL-CAPS Emphasis Words (All Videos)", ""])
    caps_str = ", ".join(
        f"`{w['word']}` ({w['count']})" for w in summary_all["top_all_caps_words"]
    )
    lines.append(caps_str or "None")

    lines.extend(["", "## Top 30 Videos by Views", ""])
    for idx, rec in enumerate(top_records[:30], start=1):
        a = rec["analysis"]
        lines.append(
            f"{idx:02d}. **{_fmt_views(rec.get('view_count'))} views** "
            f"({_format_duration(rec.get('duration'))}, {a['word_count']}w/{a['char_count']}c, "
            f"`{a['archetype']}`) — {rec['title']}"
        )

    lines.extend(["", "## 30 Most Recent Uploads", ""])
    for idx, rec in enumerate(recent_records[:30], start=1):
        a = rec["analysis"]
        lines.append(
            f"{idx:02d}. **{_fmt_views(rec.get('view_count'))} views** "
            f"({_format_duration(rec.get('duration'))}, {a['word_count']}w/{a['char_count']}c, "
            f"`{a['archetype']}`) — {rec['title']}"
        )

    lines.append("")
    return "\n".join(lines)


def export_title_analysis(
    output_dir: Path,
    channel_title: str,
    channel_url: str,
    all_videos: list[dict[str, Any]],
    top_n: int = DEFAULT_TOP_N,
    recent_n: int = DEFAULT_RECENT_N,
) -> tuple[Path, Path, Path]:
    """Write manifest.json, top_titles.txt, and analysis_report.md to output_dir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    enriched_all = _enrich_videos(all_videos)

    sorted_by_views = sorted(
        enriched_all,
        key=lambda v: v["view_count"] if v.get("view_count") is not None else -1,
        reverse=True,
    )
    top_records = sorted_by_views[: max(0, top_n)] if top_n > 0 else sorted_by_views
    recent_records = enriched_all[: max(0, recent_n)] if recent_n > 0 else enriched_all

    summary_all = summarize_corpus(enriched_all)
    summary_top = summarize_corpus(top_records)
    summary_recent = summarize_corpus(recent_records)

    manifest_path = output_dir / "manifest.json"
    manifest_payload = {
        "channel_title": strip_emoji(channel_title).strip(),
        "channel_url": channel_url,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_videos": len(enriched_all),
        "top_n": len(top_records),
        "recent_n": len(recent_records),
        "summary": {
            "all": summary_all,
            "top_n": summary_top,
            "recent_n": summary_recent,
        },
        "top_videos": top_records,
        "recent_videos": recent_records,
    }
    manifest_path.write_text(
        json.dumps(manifest_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    top_titles_path = output_dir / "top_titles.txt"
    top_lines = [
        f"Channel: {strip_emoji(channel_title).strip()} ({channel_url})",
        f"Total scanned: {len(enriched_all)} | Exported top: {len(top_records)}",
        "=" * 78,
        "",
    ]
    for rank, rec in enumerate(top_records, start=1):
        a = rec["analysis"]
        top_lines.extend(
            [
                f"#{rank:03d} | Views: {_fmt_views(rec.get('view_count'))} | "
                f"Duration: {_format_duration(rec.get('duration'))} | "
                f"{a['word_count']}w / {a['char_count']}c | {a['archetype']}",
                f"Title: {rec['title']}",
                f"URL: {rec['url']}",
                "",
            ]
        )
    top_titles_path.write_text("\n".join(top_lines), encoding="utf-8")

    report_path = output_dir / "analysis_report.md"
    report_md = _build_report_markdown(
        channel_title=strip_emoji(channel_title).strip(),
        channel_url=channel_url,
        total_found=len(enriched_all),
        summary_all=summary_all,
        summary_top=summary_top,
        summary_recent=summary_recent,
        top_records=top_records,
        recent_records=recent_records,
    )
    report_path.write_text(report_md, encoding="utf-8")

    return manifest_path, top_titles_path, report_path


def collect_channel_titles(
    *,
    channel_url: str,
    top_n: int = DEFAULT_TOP_N,
    recent_n: int = DEFAULT_RECENT_N,
    max_scan: int = 0,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    refresh: bool = False,
    channel_lister: Callable[[str, int], tuple[str, list[dict[str, Any]]]] | None = None,
) -> tuple[int, Path, Path, Path]:
    """Fetch (or load from cache) channel video titles and export analysis artifacts."""
    lister = channel_lister or list_channel_videos_in_order
    cache_key = slugify_title(channel_url, max_len=60)
    cache_file = cache_dir / f"{cache_key}_scan-{max_scan}.json"

    channel_title = ""
    videos: list[dict[str, Any]] = []
    loaded_from_cache = False

    if not refresh and cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and isinstance(cached.get("videos"), list):
                channel_title = str(cached.get("channel_title") or "Unknown Channel")
                videos = cached["videos"]
                loaded_from_cache = True
                print(
                    f"[INFO] Loaded {len(videos)} cached videos from {cache_file}",
                    flush=True,
                )
        except (OSError, json.JSONDecodeError):
            loaded_from_cache = False

    if not loaded_from_cache:
        print(f"[INFO] Scanning channel playlist: {channel_url}", flush=True)
        channel_title, videos = lister(channel_url, max_scan)
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(
            json.dumps(
                {
                    "channel_title": channel_title,
                    "channel_url": channel_url,
                    "max_scan": max_scan,
                    "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
                    "videos": videos,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        print(f"[INFO] Cached {len(videos)} videos to {cache_file}", flush=True)

    manifest_path, top_titles_path, report_path = export_title_analysis(
        output_dir=output_dir,
        channel_title=channel_title,
        channel_url=channel_url,
        all_videos=videos,
        top_n=top_n,
        recent_n=recent_n,
    )
    print(
        f"[OK] Exported {len(videos)} titles -> {manifest_path.name}, "
        f"{top_titles_path.name}, {report_path.name} in {output_dir}",
        flush=True,
    )
    return len(videos), manifest_path, top_titles_path, report_path


def build_arg_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Fetch, cache, and analyze competitor YouTube titles using yt-dlp."
    )
    parser.add_argument(
        "--url",
        required=True,
        help="YouTube channel/tab URL to scan",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=DEFAULT_TOP_N,
        help="Number of top-viewed videos to highlight (default: %(default)s)",
    )
    parser.add_argument(
        "--recent-n",
        type=int,
        default=DEFAULT_RECENT_N,
        help="Number of most recent uploads to compare (default: %(default)s)",
    )
    parser.add_argument(
        "--max-scan",
        type=int,
        default=0,
        help="Max playlist entries to scan (0 = entire channel) (default: %(default)s)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Destination folder for manifest, list, and report "
        "(default: niches/<niche>/research/titles/<channel_slug>)",
    )
    parser.add_argument(
        "--niche",
        default=DEFAULT_NICHE,
        help="Niche this competitor research is for (shared by every channel in it); "
        "output goes under niches/<niche>/research/ (default: %(default)s)",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE_DIR,
        help="Directory for caching channel listings (default: %(default)s)",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Bypass cache and re-fetch channel metadata from YouTube",
    )
    return parser


def main() -> int:
    """CLI entrypoint."""
    from fetch_competitor_videos import derive_channel_slug  # here, not at the top: that module imports this one

    args = build_arg_parser().parse_args()
    collect_channel_titles(
        channel_url=args.url,
        top_n=args.top_n,
        recent_n=args.recent_n,
        max_scan=args.max_scan,
        output_dir=args.output_dir
        or research_dir(args.niche, "titles") / derive_channel_slug(args.url),
        cache_dir=args.cache_dir,
        refresh=args.refresh,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
