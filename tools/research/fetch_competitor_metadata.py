"""Fetch and analyze competitor video descriptions, tags, hashtags, chapters, and categories.

Uses the same catalog and top/recent selection as fetch_competitor_videos.py, but only reads
metadata (no video download), so it is cheap enough to run on 50+ videos.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import yt_dlp

from fetch_competitor_scripts import DEFAULT_NICHE, _is_transient_network_error, research_dir
from fetch_competitor_titles import _numeric_summary
from fetch_competitor_videos import (
    DEFAULT_CONTENT_TYPE,
    derive_channel_slug,
    load_or_fetch_catalog,
    select_top_and_recent,
)
from fetch_competitor_videos import DEFAULT_CACHE_DIR as CATALOG_CACHE_DIR

DEFAULT_TOP_N = 25
DEFAULT_RECENT_N = 25
DEFAULT_CACHE_DIR = Path(".cache") / "metadata"
YOUTUBE_TAGS_CHAR_LIMIT = 500  # YouTube Studio's limit on the combined tags field
BOILERPLATE_MIN_SHARE = 0.5  # a description line used in >= 50% of videos counts as template text

_HASHTAG = re.compile(r"(?<![\w&])#([^\W_][\w]*)", re.UNICODE)
_MENTION = re.compile(r"(?<![\w@])@([A-Za-z0-9_.-]{3,})")
_URL = re.compile(r"https?://[^\s)>\]]+")
_TIMESTAMP_LINE = re.compile(r"^\s*(?:\d{1,2}:)?\d{1,2}:\d{2}\b", re.MULTILINE)
_CTA_KEYWORDS = (
    "subscribe",
    "like",
    "comment",
    "notification",
    "bell",
    "patreon",
    "membership",
    "join",
    "merch",
    "sponsor",
    "discord",
    "instagram",
    "tiktok",
    "twitter",
    "facebook",
    "business",
    "email",
    "copyright",
    "fair use",
    "disclaimer",
)

KEEP_FIELDS = (
    "id",
    "title",
    "description",
    "tags",
    "categories",
    "chapters",
    "upload_date",
    "duration",
    "view_count",
    "like_count",
    "comment_count",
    "channel",
    "webpage_url",
    "language",
)


# --------------------------------------------------------------------------- fetching


def _default_metadata_extractor(video_url: str) -> dict[str, Any]:
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(video_url, download=False)
    return info or {}


def compact_metadata(info: dict[str, Any]) -> dict[str, Any]:
    """Keep only the fields this research needs, with chapters reduced to title + start."""
    out = {key: info.get(key) for key in KEEP_FIELDS}
    out["tags"] = list(info.get("tags") or [])
    out["categories"] = list(info.get("categories") or [])
    out["chapters"] = [
        {"title": ch.get("title"), "start_time": ch.get("start_time")}
        for ch in (info.get("chapters") or [])
        if isinstance(ch, dict)
    ]
    out["description"] = info.get("description") or ""
    return out


def fetch_video_metadata(
    video_id: str,
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    refresh: bool = False,
    extractor: Callable[[str], dict[str, Any]] | None = None,
    retries: int = 3,
) -> dict[str, Any]:
    """Return compact metadata for one video, using a per-video JSON cache."""
    cache_file = cache_dir / f"{video_id}.json"
    if not refresh and cache_file.is_file():
        try:
            return json.loads(cache_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass

    extract = extractor or _default_metadata_extractor
    url = f"https://www.youtube.com/watch?v={video_id}"
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            meta = compact_metadata(extract(url))
            break
        except Exception as exc:  # yt-dlp raises many error types
            last_exc = exc
            if attempt < retries and _is_transient_network_error(exc):
                time.sleep(2 * attempt)
                continue
            raise
    else:  # pragma: no cover - loop always breaks or raises
        raise RuntimeError(f"metadata fetch failed for {video_id}") from last_exc

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return meta


# --------------------------------------------------------------------------- analysis


def analyze_description(text: str) -> dict[str, Any]:
    """Structural features of one description."""
    text = text or ""
    lines = [ln.strip() for ln in text.splitlines()]
    non_empty = [ln for ln in lines if ln]
    lowered = text.lower()
    urls = _URL.findall(text)
    domains = []
    for url in urls:
        host = urlparse(url).netloc.lower()
        domains.append(host[4:] if host.startswith("www.") else host)
    first_line = non_empty[0] if non_empty else ""
    timestamp_lines = len(_TIMESTAMP_LINE.findall(text))
    return {
        "chars": len(text),
        "words": len(text.split()),
        "lines": len(non_empty),
        "first_line": first_line[:200],
        "first_line_chars": len(first_line),
        "url_count": len(urls),
        "domains": domains,
        "hashtags": [h.lower() for h in _HASHTAG.findall(text)],
        "mentions": [m.lower().rstrip(".") for m in _MENTION.findall(text)],
        "timestamp_lines": timestamp_lines,
        "has_text_chapters": timestamp_lines >= 3,
        "cta_keywords": [kw for kw in _CTA_KEYWORDS if re.search(rf"\b{re.escape(kw)}\b", lowered)],
    }


def analyze_video_metadata(meta: dict[str, Any]) -> dict[str, Any]:
    """Description features plus tag, chapter, and category features for one video."""
    tags = [str(t).strip() for t in (meta.get("tags") or []) if str(t).strip()]
    title_lower = str(meta.get("title") or "").lower()
    return {
        **analyze_description(meta.get("description") or ""),
        "tag_count": len(tags),
        "tags_chars": sum(len(t) for t in tags) + max(0, len(tags) - 1),  # comma separators
        "tags_in_title_pct": (
            round(100 * sum(1 for t in tags if t.lower() in title_lower) / len(tags), 1) if tags else None
        ),
        "chapter_count": len(meta.get("chapters") or []),
        "category": (meta.get("categories") or [None])[0],
    }


def _share(records: list[dict[str, Any]], pred: Callable[[dict[str, Any]], bool]) -> float | None:
    return round(sum(1 for r in records if pred(r)) / len(records), 3) if records else None


def find_boilerplate_lines(descriptions: list[str], min_share: float = BOILERPLATE_MIN_SHARE) -> list[dict[str, Any]]:
    """Description lines reused across many videos: the channel's template/footer text."""
    if not descriptions:
        return []
    counts: Counter[str] = Counter()
    for desc in descriptions:
        counts.update({ln.strip() for ln in (desc or "").splitlines() if len(ln.strip()) >= 4})
    threshold = max(2, int(min_share * len(descriptions) + 0.999))
    return [
        {"line": line, "videos": n, "share": round(n / len(descriptions), 3)}
        for line, n in counts.most_common()
        if n >= threshold
    ]


def summarize_metadata(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Corpus-level summary of analyzed metadata records (each has 'meta' and 'analysis')."""
    analyses = [r["analysis"] for r in records]
    tag_video_counts: Counter[str] = Counter()
    for r in records:
        tag_video_counts.update({str(t).strip().lower() for t in (r["meta"].get("tags") or []) if str(t).strip()})
    hashtag_counts: Counter[str] = Counter()
    domain_counts: Counter[str] = Counter()
    cta_counts: Counter[str] = Counter()
    category_counts: Counter[str] = Counter()
    for a in analyses:
        hashtag_counts.update(set(a["hashtags"]))
        domain_counts.update(set(a["domains"]))
        cta_counts.update(a["cta_keywords"])
        if a["category"]:
            category_counts[a["category"]] += 1
    return {
        "videos": len(records),
        "description_chars": _numeric_summary([a["chars"] for a in analyses]),
        "description_lines": _numeric_summary([a["lines"] for a in analyses]),
        "first_line_chars": _numeric_summary([a["first_line_chars"] for a in analyses]),
        "share_with_links": _share(analyses, lambda a: a["url_count"] > 0),
        "share_with_hashtags": _share(analyses, lambda a: bool(a["hashtags"])),
        "share_with_chapters": _share(analyses, lambda a: a["chapter_count"] > 0 or a["has_text_chapters"]),
        "share_with_tags": _share(analyses, lambda a: a["tag_count"] > 0),
        "tag_count": _numeric_summary([a["tag_count"] for a in analyses]),
        "tags_chars": _numeric_summary([a["tags_chars"] for a in analyses]),
        "tags_in_title_pct": _numeric_summary(
            [a["tags_in_title_pct"] for a in analyses if a["tags_in_title_pct"] is not None]
        ),
        "top_tags": tag_video_counts.most_common(40),
        "top_hashtags": hashtag_counts.most_common(20),
        "top_domains": domain_counts.most_common(15),
        "cta_keywords": cta_counts.most_common(),
        "categories": category_counts.most_common(),
        "boilerplate_lines": find_boilerplate_lines([r["meta"].get("description") or "" for r in records]),
    }


# --------------------------------------------------------------------------- reporting


def _fmt_summary(stats: dict[str, Any] | None) -> str:
    if not stats:
        return "n/a"
    return f"median {stats['median']:g} (P10 {stats['p10']:g}, P90 {stats['p90']:g})"


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.0f}%"


def build_report_markdown(
    channel_title: str,
    channel_url: str,
    summary: dict[str, Any],
    records: list[dict[str, Any]],
) -> str:
    s = summary
    lines = [
        f"# Description & Tag Research: {channel_title}",
        "",
        f"**Channel:** {channel_url}  ",
        f"**Videos analyzed:** {s['videos']}  ",
        f"**Generated:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        "## Descriptions",
        "",
        f"- Length (chars): {_fmt_summary(s['description_chars'])}",
        f"- Non-empty lines: {_fmt_summary(s['description_lines'])}",
        f"- First line (chars, shown above the fold): {_fmt_summary(s['first_line_chars'])}",
        f"- With links: {_pct(s['share_with_links'])} | with hashtags: {_pct(s['share_with_hashtags'])} "
        f"| with chapters: {_pct(s['share_with_chapters'])}",
        "",
        "### Template lines (reused in at least half of descriptions)",
        "",
    ]
    if s["boilerplate_lines"]:
        lines += [f"- ({_pct(b['share'])}) `{b['line'][:160]}`" for b in s["boilerplate_lines"][:25]]
    else:
        lines.append("- none: every description is unique")
    lines += [
        "",
        "### Call-to-action and policy keywords (videos mentioning each)",
        "",
        ", ".join(f"{k} ({n})" for k, n in s["cta_keywords"]) or "none",
        "",
        "### Link domains",
        "",
        ", ".join(f"{d} ({n})" for d, n in s["top_domains"]) or "none",
        "",
        "## Tags",
        "",
        f"- Videos with tags: {_pct(s['share_with_tags'])}",
        f"- Tags per video: {_fmt_summary(s['tag_count'])}",
        f"- Tag field length (chars, YouTube limit {YOUTUBE_TAGS_CHAR_LIMIT}): {_fmt_summary(s['tags_chars'])}",
        f"- % of a video's tags that also appear in its title: {_fmt_summary(s['tags_in_title_pct'])}",
        "",
        "**Most-used tags (videos using each):** "
        + (", ".join(f"{t} ({n})" for t, n in s["top_tags"]) or "none"),
        "",
        "## Hashtags",
        "",
        ", ".join(f"#{h} ({n})" for h, n in s["top_hashtags"]) or "none",
        "",
        "## Categories",
        "",
        ", ".join(f"{c} ({n})" for c, n in s["categories"]) or "n/a",
        "",
        "## Per video",
        "",
        "| # | Sets | Views | Desc chars | Links | Hashtags | Tags | Chapters | First line |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(records, start=1):
        a, m = r["analysis"], r["meta"]
        first = a["first_line"].replace("|", "\\|")[:80]
        lines.append(
            f"| {i} | {'+'.join(r.get('sets') or [])} | {m.get('view_count') or 'n/a'} | {a['chars']} | "
            f"{a['url_count']} | {len(a['hashtags'])} | {a['tag_count']} | {a['chapter_count']} | {first} |"
        )
    lines.append("")
    return "\n".join(lines)


def build_descriptions_txt(records: list[dict[str, Any]]) -> str:
    parts = []
    for i, r in enumerate(records, start=1):
        m = r["meta"]
        parts.append(
            "=" * 80
            + f"\n#{i:02d} | Views: {m.get('view_count')} | Date: {m.get('upload_date')}\n"
            + f"Title: {m.get('title')}\nURL: {m.get('webpage_url')}\n"
            + f"Tags: {', '.join(m.get('tags') or []) or '(none)'}\n"
            + "-" * 80
            + f"\n{m.get('description') or '(no description)'}\n"
        )
    return "\n".join(parts)


# --------------------------------------------------------------------------- orchestration


def run_metadata_research(
    channel_url: str,
    *,
    content_type: str = DEFAULT_CONTENT_TYPE,
    top_n: int = DEFAULT_TOP_N,
    recent_n: int = DEFAULT_RECENT_N,
    max_scan: int = 0,
    niche: str = DEFAULT_NICHE,
    out_dir: Path | None = None,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    catalog_cache_dir: Path = CATALOG_CACHE_DIR,
    refresh_catalog: bool = False,
    refresh_metadata: bool = False,
    tab_fetcher: Callable[[str, int], tuple[str, list[dict[str, Any]]]] | None = None,
    extractor: Callable[[str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Select top/recent videos, fetch their metadata, and write manifest, descriptions, and report."""
    channel_title, catalog, _ = load_or_fetch_catalog(
        channel_url,
        content_type=content_type,
        max_scan=max_scan,
        cache_dir=catalog_cache_dir,
        refresh_catalog=refresh_catalog,
        tab_fetcher=tab_fetcher,
    )
    _, _, unique = select_top_and_recent(catalog, top_n=top_n, recent_n=recent_n)
    dest = out_dir or research_dir(niche, "metadata") / derive_channel_slug(channel_url, channel_title)
    dest.mkdir(parents=True, exist_ok=True)

    records: list[dict[str, Any]] = []
    for i, item in enumerate(unique, start=1):
        print(f"[{i}/{len(unique)}] metadata {item['id']}: {str(item.get('title') or '')[:70]}", flush=True)
        try:
            meta = fetch_video_metadata(
                item["id"], cache_dir=cache_dir, refresh=refresh_metadata, extractor=extractor
            )
        except Exception as exc:  # keep going; one private/removed video shouldn't stop the run
            print(f"[WARN] skipped {item['id']}: {exc}", flush=True)
            continue
        records.append(
            {
                "id": item["id"],
                "sets": item.get("sets") or [],
                "top_rank": item.get("top_rank"),
                "recent_rank": item.get("recent_rank"),
                "meta": meta,
                "analysis": analyze_video_metadata(meta),
            }
        )

    summary = summarize_metadata(records)
    manifest = {
        "channel_title": channel_title,
        "channel_url": channel_url,
        "content_type": content_type,
        "top_n": top_n,
        "recent_n": recent_n,
        "max_scan": max_scan,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "videos": records,
    }
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    (dest / "descriptions.txt").write_text(build_descriptions_txt(records), encoding="utf-8")
    (dest / "report.md").write_text(
        build_report_markdown(channel_title, channel_url, summary, records), encoding="utf-8"
    )
    print(f"[DONE] {len(records)} videos -> {dest}", flush=True)
    return manifest


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fetch and analyze competitor descriptions, tags, hashtags, and chapters (no video download)."
    )
    parser.add_argument("channel_url", help="YouTube channel URL (e.g. https://www.youtube.com/@SomeChannel)")
    parser.add_argument("--content-type", choices=("videos", "shorts", "all"), default=DEFAULT_CONTENT_TYPE,
                        help="Channel tab(s) to scan (default: %(default)s)")
    parser.add_argument("--top-n", type=int, default=DEFAULT_TOP_N,
                        help="Number of top-watched videos to include (default: %(default)s)")
    parser.add_argument("--recent-n", type=int, default=DEFAULT_RECENT_N,
                        help="Number of most-recent videos to include (default: %(default)s)")
    parser.add_argument("--max-scan", type=int, default=0,
                        help="Max catalog entries to scan per tab, 0 = all (default: %(default)s)")
    parser.add_argument("--niche", default=DEFAULT_NICHE,
                        help="Niche this research is for; output goes under niches/<niche>/research/metadata/ "
                        "(default: %(default)s)")
    parser.add_argument("--out-dir", type=Path, default=None,
                        help="Output folder (default: niches/<niche>/research/metadata/<channel_slug>)")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR,
                        help="Per-video metadata cache (default: %(default)s)")
    parser.add_argument("--refresh-catalog", action="store_true", help="Re-scan the channel catalog")
    parser.add_argument("--refresh-metadata", action="store_true", help="Re-fetch per-video metadata")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    run_metadata_research(
        args.channel_url,
        content_type=args.content_type,
        top_n=args.top_n,
        recent_n=args.recent_n,
        max_scan=args.max_scan,
        niche=args.niche,
        out_dir=args.out_dir,
        cache_dir=args.cache_dir,
        refresh_catalog=args.refresh_catalog,
        refresh_metadata=args.refresh_metadata,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
