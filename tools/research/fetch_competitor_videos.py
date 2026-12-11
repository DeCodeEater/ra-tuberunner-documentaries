"""Fetch, download, and analyze a competitor YouTube channel's top-watched and most-recent videos."""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import re
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import yt_dlp

from fetch_competitor_scripts import (
    DEFAULT_NICHE,
    _extract_video_id,
    _flatten_entries,
    _format_duration,
    _is_transient_network_error,
    research_dir,
    strip_emoji,
)
from fetch_competitor_thumbnails import (
    download_thumbnail,
    generate_contact_sheets,
    slugify_title,
)
from fetch_competitor_titles import export_title_analysis, normalize_title

DEFAULT_CONTENT_TYPE = "videos"
DEFAULT_TOP_N = 5
DEFAULT_RECENT_N = 5
DEFAULT_MAX_HEIGHT = 360
DEFAULT_CACHE_DIR = Path(".cache") / "videos"

_CHANNEL_TABS = ("videos", "shorts", "streams", "featured", "playlists", "live")
_ANALYZE_REF_SCRIPT = (
    Path(__file__).resolve().parents[2]  # repo root (this file is tools/research/)
    / ".agents"
    / "skills"
    / "video-analyzer"
    / "scripts"
    / "analyze_reference.py"
)


def normalize_channel_base_url(url: str) -> str:
    """Strip trailing slashes and YouTube channel tab suffixes from a channel URL."""
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        raise ValueError("Channel URL must not be empty.")
    for tab in _CHANNEL_TABS:
        suffix = f"/{tab}"
        if cleaned.lower().endswith(suffix):
            cleaned = cleaned[: -len(suffix)].rstrip("/")
            break
    return cleaned


def build_tab_urls(channel_url: str, content_type: str = DEFAULT_CONTENT_TYPE) -> list[tuple[str, str]]:
    """Return ordered (tab_name, tab_url) pairs for videos, shorts, or all."""
    base = normalize_channel_base_url(channel_url)
    normalized_type = (content_type or DEFAULT_CONTENT_TYPE).strip().lower()
    if normalized_type == "videos":
        return [("videos", f"{base}/videos")]
    if normalized_type == "shorts":
        return [("shorts", f"{base}/shorts")]
    if normalized_type == "all":
        return [("videos", f"{base}/videos"), ("shorts", f"{base}/shorts")]
    raise ValueError(f"Unsupported content_type '{content_type}'. Choose from: videos, shorts, all.")


def derive_channel_slug(channel_url: str, channel_title: str = "") -> str:
    """Derive a clean lowercase filesystem slug from a channel @handle or title."""
    base = normalize_channel_base_url(channel_url)
    parsed = urlparse(base)
    parts = [p for p in parsed.path.split("/") if p]
    for part in parts:
        if part.startswith("@") and len(part) > 1:
            return slugify_title(part[1:], max_len=60)
    if len(parts) >= 2 and parts[0] in {"c", "user", "channel"}:
        return slugify_title(parts[1], max_len=60)
    if channel_title:
        return slugify_title(channel_title, max_len=60)
    return slugify_title(base, max_len=60)


def build_format_selector(max_height: int = DEFAULT_MAX_HEIGHT) -> str:
    """Build a compact MP4-first yt-dlp format selector capped at max_height."""
    if max_height <= 0:
        raise ValueError("max_height must be positive.")
    return (
        f"bestvideo[height<={max_height}][ext=mp4]+bestaudio[ext=m4a]/"
        f"best[height<={max_height}][ext=mp4]/"
        f"best[height<={max_height}]/"
        "worst"
    )


def _fetch_tab_entries(tab_url: str, max_scan: int = 0) -> tuple[str, list[dict[str, Any]]]:
    """Scan one YouTube channel tab via flat yt-dlp playlist extraction."""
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
        playlist_info = ydl.extract_info(tab_url, download=False) or {}

    channel_title = strip_emoji(
        str(
            playlist_info.get("channel")
            or playlist_info.get("uploader")
            or playlist_info.get("title")
            or "Unknown Channel"
        )
    ).strip()

    raw_entries = _flatten_entries(list(playlist_info.get("entries") or []))
    entries: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for entry in raw_entries:
        vid_id = _extract_video_id(entry)
        if not vid_id or vid_id in seen_ids:
            continue
        seen_ids.add(vid_id)
        view_count = entry.get("view_count")
        timestamp = entry.get("timestamp") or entry.get("release_timestamp")
        entries.append(
            {
                "tab_rank": len(entries) + 1,
                "id": vid_id,
                "title": normalize_title(str(entry.get("title") or "")),
                "view_count": int(view_count) if view_count is not None else None,
                "duration": entry.get("duration"),
                "timestamp": int(timestamp) if timestamp is not None else None,
                "url": f"https://www.youtube.com/watch?v={vid_id}",
            }
        )
    return channel_title, entries


def list_channel_catalog(
    channel_url: str,
    content_type: str = DEFAULT_CONTENT_TYPE,
    max_scan: int = 0,
    tab_fetcher: Callable[[str, int], tuple[str, list[dict[str, Any]]]] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Scan channel tab(s) for content_type and return (channel_title, ordered_videos)."""
    fetcher = tab_fetcher or _fetch_tab_entries
    tab_urls = build_tab_urls(channel_url, content_type)

    channel_title = "Unknown Channel"
    merged_by_id: dict[str, dict[str, Any]] = {}

    for tab_order, (tab_name, tab_url) in enumerate(tab_urls):
        title, items = fetcher(tab_url, max_scan)
        if title and title != "Unknown Channel" and channel_title == "Unknown Channel":
            channel_title = title
        for item in items:
            vid_id = item["id"]
            if vid_id in merged_by_id:
                continue
            merged_by_id[vid_id] = {
                **item,
                "content_type": item.get("content_type") or tab_name,
                "_tab_order": tab_order,
                "_tab_rank": int(item.get("tab_rank") or item.get("upload_rank") or len(merged_by_id) + 1),
            }

    catalog = list(merged_by_id.values())
    has_timestamps = any(item.get("timestamp") is not None for item in catalog)
    if len(tab_urls) > 1:
        if has_timestamps:
            catalog.sort(
                key=lambda x: (
                    -(x["timestamp"] if x.get("timestamp") is not None else -1),
                    x["_tab_rank"],
                    x["_tab_order"],
                )
            )
        else:
            catalog.sort(key=lambda x: (x["_tab_rank"], x["_tab_order"]))
    else:
        catalog.sort(key=lambda x: x["_tab_rank"])

    cleaned_catalog: list[dict[str, Any]] = []
    for rank, item in enumerate(catalog, start=1):
        rec = {k: v for k, v in item.items() if not k.startswith("_") and k != "tab_rank"}
        rec["upload_rank"] = rank
        cleaned_catalog.append(rec)

    return channel_title, cleaned_catalog


def load_or_fetch_catalog(
    channel_url: str,
    *,
    content_type: str = DEFAULT_CONTENT_TYPE,
    max_scan: int = 0,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    refresh_catalog: bool = False,
    tab_fetcher: Callable[[str, int], tuple[str, list[dict[str, Any]]]] | None = None,
) -> tuple[str, list[dict[str, Any]], Path]:
    """Load channel catalog from disk cache or fetch fresh via yt-dlp."""
    preliminary_slug = derive_channel_slug(channel_url)
    cache_file = cache_dir / f"{preliminary_slug}_{content_type}_catalog.json"

    if not refresh_catalog and cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if (
                isinstance(cached, dict)
                and isinstance(cached.get("videos"), list)
                and cached.get("max_scan") == max_scan
                and cached.get("content_type") == content_type
            ):
                channel_title = str(cached.get("channel_title") or "Unknown Channel")
                print(
                    f"[INFO] Loaded {len(cached['videos'])} cached entries from {cache_file}",
                    flush=True,
                )
                return channel_title, cached["videos"], cache_file
        except (OSError, json.JSONDecodeError):
            pass

    print(
        f"[INFO] Scanning channel catalog ({content_type}): {normalize_channel_base_url(channel_url)}",
        flush=True,
    )
    channel_title, videos = list_channel_catalog(
        channel_url,
        content_type=content_type,
        max_scan=max_scan,
        tab_fetcher=tab_fetcher,
    )
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(
        json.dumps(
            {
                "channel_title": channel_title,
                "channel_url": normalize_channel_base_url(channel_url),
                "content_type": content_type,
                "max_scan": max_scan,
                "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
                "videos": videos,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"[INFO] Cached {len(videos)} entries to {cache_file}", flush=True)
    return channel_title, videos, cache_file


def select_top_and_recent(
    videos: list[dict[str, Any]],
    top_n: int = DEFAULT_TOP_N,
    recent_n: int = DEFAULT_RECENT_N,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Select top-N most watched and top-N most recent videos with deduplicated union."""
    top_limit = max(0, top_n)
    recent_limit = max(0, recent_n)

    by_views = sorted(
        videos,
        key=lambda v: (
            -(int(v["view_count"]) if v.get("view_count") is not None else -1),
            int(v.get("upload_rank") or 0),
        ),
    )
    by_recent = sorted(videos, key=lambda v: int(v.get("upload_rank") or 0))

    top_slice = by_views[:top_limit]
    recent_slice = by_recent[:recent_limit]

    top_rank_by_id = {v["id"]: idx for idx, v in enumerate(top_slice, start=1)}
    recent_rank_by_id = {v["id"]: idx for idx, v in enumerate(recent_slice, start=1)}

    unified_by_id: dict[str, dict[str, Any]] = {}
    for item in [*top_slice, *recent_slice]:
        vid_id = item["id"]
        if vid_id in unified_by_id:
            continue
        sets: list[str] = []
        if vid_id in top_rank_by_id:
            sets.append("top_watched")
        if vid_id in recent_rank_by_id:
            sets.append("most_recent")
        unified_by_id[vid_id] = {
            **item,
            "sets": sets,
            "top_rank": top_rank_by_id.get(vid_id),
            "recent_rank": recent_rank_by_id.get(vid_id),
        }

    top_records = [unified_by_id[v["id"]] for v in top_slice]
    recent_records = [unified_by_id[v["id"]] for v in recent_slice]
    unique_records = list(unified_by_id.values())
    return top_records, recent_records, unique_records


def _default_video_downloader(
    url: str,
    dest_path: Path,
    max_height: int,
) -> Path:
    """Download a single video as a compact MP4 capped at max_height via yt-dlp."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    stem_path = dest_path.with_suffix("")
    opts: dict[str, Any] = {
        "format": build_format_selector(max_height),
        "merge_output_format": "mp4",
        "outtmpl": f"{stem_path}.%(ext)s",
        "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
        "quiet": True,
        "no_warnings": True,
        "overwrites": True,
        "retries": 5,
        "fragment_retries": 5,
        "socket_timeout": 30,
        "source_address": "0.0.0.0",
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])

    if dest_path.is_file() and dest_path.stat().st_size > 0:
        return dest_path

    candidates = sorted(
        p for p in dest_path.parent.glob(f"{dest_path.stem}.*") if p.is_file() and p.stat().st_size > 0
    )
    if candidates:
        if candidates[0] != dest_path:
            candidates[0].replace(dest_path)
        return dest_path
    raise RuntimeError(f"yt-dlp completed but output file missing: {dest_path}")


def download_single_video(
    record: dict[str, Any],
    videos_dir: Path,
    *,
    max_height: int = DEFAULT_MAX_HEIGHT,
    refresh_videos: bool = False,
    downloader: Callable[[str, Path, int], Path] | None = None,
) -> tuple[Path, bool]:
    """Download one video if not already on disk; returns (path, cached)."""
    video_id = record["id"]
    slug = slugify_title(str(record.get("title") or "video"), max_len=50)
    dest_path = videos_dir / f"{video_id}_{slug}.mp4"

    if not refresh_videos and dest_path.is_file() and dest_path.stat().st_size > 0:
        return dest_path, True

    dl_fn = downloader or _default_video_downloader
    retry_delays = (2, 5, 10)
    for attempt, delay in enumerate(retry_delays, start=1):
        try:
            actual_path = dl_fn(record["url"], dest_path, max_height)
            return actual_path, False
        except Exception as exc:
            if not _is_transient_network_error(exc) or attempt == len(retry_delays):
                raise
            print(
                f"[WARN] Transient error downloading {video_id} "
                f"(attempt {attempt}/{len(retry_delays)}): {exc}; retrying in {delay}s...",
                flush=True,
            )
            time.sleep(delay)
    return dest_path, False


def load_analyze_reference_fn() -> Callable[..., dict[str, Any]]:
    """Dynamically load analyze_reference from the local video-analyzer skill."""
    if not _ANALYZE_REF_SCRIPT.is_file():
        raise FileNotFoundError(f"analyze_reference.py not found at {_ANALYZE_REF_SCRIPT}")
    spec = importlib.util.spec_from_file_location("video_reference_analyze", _ANALYZE_REF_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load module spec from {_ANALYZE_REF_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.analyze_reference


def _format_aspect_ratio(width: int | None, height: int | None) -> str | None:
    """Reduce pixel dimensions to a compact W:H aspect ratio string."""
    if not width or not height or width <= 0 or height <= 0:
        return None
    divisor = math.gcd(int(width), int(height))
    return f"{int(width) // divisor}:{int(height) // divisor}"


def extract_compact_metrics(payload: dict[str, Any]) -> dict[str, Any]:
    """Extract compact pacing, geometry, and loudness fields from analyze_reference output."""
    source = payload.get("source") or {}
    shots = payload.get("shots") or {}
    audio = payload.get("audio") or {}
    loudness = audio.get("loudness") or {}
    width = source.get("width")
    height = source.get("height")
    return {
        "duration_s": source.get("duration_s"),
        "aspect_ratio": _format_aspect_ratio(width, height),
        "width": width,
        "height": height,
        "cuts_per_min": shots.get("cuts_per_min"),
        "median_shot_s": shots.get("median_s"),
        "p10_shot_s": shots.get("p10_s"),
        "p90_shot_s": shots.get("p90_s"),
        "integrated_lufs": loudness.get("integrated_lufs"),
        "loudness_range_lu": loudness.get("lra_lu"),
        "active_audio_share": audio.get("active_audio_share"),
    }


def _median_of(values: list[float | int | None]) -> float | None:
    """Compute rounded median ignoring None values."""
    clean = [float(v) for v in values if v is not None]
    if not clean:
        return None
    return round(float(statistics.median(clean)), 2)


def compute_set_aggregates(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute median view, size, pacing, and loudness metrics for a set of records."""
    metrics_list = [r.get("metrics") or {} for r in records if not r.get("error")]
    return {
        "count": len(records),
        "analyzed_count": sum(1 for r in records if r.get("metrics")),
        "median_views": _median_of([r.get("view_count") for r in records]),
        "median_duration_s": _median_of(
            [
                (r.get("metrics") or {}).get("duration_s")
                if (r.get("metrics") or {}).get("duration_s") is not None
                else r.get("duration")
                for r in records
            ]
        ),
        "median_file_size_mb": _median_of([r.get("file_size_mb") for r in records]),
        "median_cuts_per_min": _median_of([m.get("cuts_per_min") for m in metrics_list]),
        "median_shot_s": _median_of([m.get("median_shot_s") for m in metrics_list]),
        "median_integrated_lufs": _median_of([m.get("integrated_lufs") for m in metrics_list]),
        "median_active_audio_share": _median_of([m.get("active_audio_share") for m in metrics_list]),
    }


def _fmt_num(val: float | int | None, suffix: str = "", digits: int = 2) -> str:
    """Format a float or int cleanly for Markdown tables."""
    if val is None:
        return "n/a"
    if isinstance(val, int) or float(val).is_integer():
        return f"{int(round(float(val)))}{suffix}"
    return f"{float(val):.{digits}f}{suffix}"


def _fmt_views(val: float | int | None) -> str:
    """Format view counts with thousands separators."""
    if val is None:
        return "n/a"
    return f"{int(round(float(val))):,}"


def _render_set_table(records: list[dict[str, Any]], rank_key: str) -> list[str]:
    """Build a Markdown table for either Top Watched or Most Recent records."""
    lines = [
        "| Rank | Title | Views | Duration | Size | Cuts/min | Med Shot | LUFS | Artifacts |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for rec in records:
        rank = rec.get(rank_key)
        both_tag = " `[both]`" if len(rec.get("sets") or []) == 2 else ""
        title_clean = str(rec.get("title") or "Untitled").replace("|", "\\|")
        views_str = _fmt_views(rec.get("view_count"))
        metrics = rec.get("metrics") or {}
        dur_val = metrics.get("duration_s") if metrics.get("duration_s") is not None else rec.get("duration")
        dur_str = _format_duration(dur_val)
        size_str = _fmt_num(rec.get("file_size_mb"), " MB")
        cpm_str = _fmt_num(metrics.get("cuts_per_min"), "", 1)
        shot_str = _fmt_num(metrics.get("median_shot_s"), "s", 2)
        lufs_str = _fmt_num(metrics.get("integrated_lufs"), "", 1)

        if rec.get("error"):
            artifacts = f"ERROR: {rec['error']}"
        else:
            links: list[str] = []
            if rec.get("video_path"):
                links.append(f"[mp4]({rec['video_path']})")
            if rec.get("contact_sheet_path"):
                links.append(f"[sheet]({rec['contact_sheet_path']})")
            if rec.get("metrics_path"):
                links.append(f"[metrics]({rec['metrics_path']})")
            if rec.get("thumbnail_path"):
                links.append(f"[thumb]({rec['thumbnail_path']})")
            artifacts = " / ".join(links) if links else "n/a"

        lines.append(
            f"| #{rank} | [{title_clean}]({rec['url']}){both_tag} | {views_str} | "
            f"{dur_str} | {size_str} | {cpm_str} | {shot_str} | {lufs_str} | {artifacts} |"
        )
    return lines


def build_summary_markdown(manifest: dict[str, Any]) -> str:
    """Render summary.md comparing Top Watched and Most Recent videos."""
    channel = manifest["channel"]
    config = manifest["config"]
    aggs = manifest["aggregates"]
    top_agg = aggs["top_watched"]
    rec_agg = aggs["most_recent"]
    all_agg = aggs["all_unique"]

    assets = manifest.get("assets") or {}
    lines: list[str] = [
        f"# Competitor Video Research: {channel['title']}",
        "",
        f"- **Channel URL:** {channel['url']}",
        f"- **Content Type:** `{config['content_type']}`",
        f"- **Resolution Cap:** `{config['max_height']}p` MP4",
        f"- **Unique Videos Downloaded:** {len(manifest['videos'])} "
        f"(Top {config['top_n']} Watched + Top {config['recent_n']} Recent, "
        f"Overlap: {manifest['overlap_count']})",
    ]
    if assets.get("thumbnail_sheets"):
        sheet_links = ", ".join(f"[{Path(p).name}]({p})" for p in assets["thumbnail_sheets"])
        lines.append(f"- **Thumbnail Contact Sheets:** {sheet_links}")
    if assets.get("titles_report_path"):
        lines.append(
            f"- **Title Analysis:** [analysis_report.md]({assets['titles_report_path']}) / "
            f"[top_titles.txt]({assets.get('titles_list_path', '')})"
        )
    lines.extend(
        [
            "",
            "## Comparison: Top Watched vs Most Recent",
            "",
            "| Metric | Top Watched | Most Recent | All Unique |",
            "| --- | --- | --- | --- |",
            f"| Count | {top_agg['count']} | {rec_agg['count']} | {all_agg['count']} |",
            f"| Median Views | {_fmt_views(top_agg['median_views'])} | {_fmt_views(rec_agg['median_views'])} | {_fmt_views(all_agg['median_views'])} |",
            f"| Median Duration (s) | {_fmt_num(top_agg['median_duration_s'], 's', 1)} | {_fmt_num(rec_agg['median_duration_s'], 's', 1)} | {_fmt_num(all_agg['median_duration_s'], 's', 1)} |",
            f"| Median File Size | {_fmt_num(top_agg['median_file_size_mb'], ' MB')} | {_fmt_num(rec_agg['median_file_size_mb'], ' MB')} | {_fmt_num(all_agg['median_file_size_mb'], ' MB')} |",
            f"| Median Cuts/min | {_fmt_num(top_agg['median_cuts_per_min'], '', 1)} | {_fmt_num(rec_agg['median_cuts_per_min'], '', 1)} | {_fmt_num(all_agg['median_cuts_per_min'], '', 1)} |",
            f"| Median Shot Length | {_fmt_num(top_agg['median_shot_s'], 's', 2)} | {_fmt_num(rec_agg['median_shot_s'], 's', 2)} | {_fmt_num(all_agg['median_shot_s'], 's', 2)} |",
            f"| Median Loudness (LUFS) | {_fmt_num(top_agg['median_integrated_lufs'], '', 1)} | {_fmt_num(rec_agg['median_integrated_lufs'], '', 1)} | {_fmt_num(all_agg['median_integrated_lufs'], '', 1)} |",
            f"| Median Active Audio Share | {_fmt_num(top_agg['median_active_audio_share'], '', 3)} | {_fmt_num(rec_agg['median_active_audio_share'], '', 3)} | {_fmt_num(all_agg['median_active_audio_share'], '', 3)} |",
            "",
        ]
    )

    by_id = {v["id"]: v for v in manifest["videos"]}
    top_records = [by_id[entry["id"]] for entry in manifest["top_watched"] if entry["id"] in by_id]
    recent_records = [by_id[entry["id"]] for entry in manifest["most_recent"] if entry["id"] in by_id]

    if top_records:
        lines.append(f"## Top {config['top_n']} Most Watched")
        lines.append("")
        lines.extend(_render_set_table(top_records, "top_rank"))
        lines.append("")
    if recent_records:
        lines.append(f"## Top {config['recent_n']} Most Recent")
        lines.append("")
        lines.extend(_render_set_table(recent_records, "recent_rank"))
        lines.append("")
    return "\n".join(lines)


def run_competitor_video_research(
    channel_url: str,
    *,
    content_type: str = DEFAULT_CONTENT_TYPE,
    top_n: int = DEFAULT_TOP_N,
    recent_n: int = DEFAULT_RECENT_N,
    max_height: int = DEFAULT_MAX_HEIGHT,
    max_scan: int = 0,
    out_dir: Path | None = None,
    niche: str = DEFAULT_NICHE,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    skip_analysis: bool = False,
    with_thumbnails: bool = False,
    with_titles: bool = False,
    include_all_assets: bool = False,
    refresh_catalog: bool = False,
    refresh_videos: bool = False,
    refresh_analysis: bool = False,
    tab_fetcher: Callable[[str, int], tuple[str, list[dict[str, Any]]]] | None = None,
    video_downloader: Callable[[str, Path, int], Path] | None = None,
    analyzer: Callable[..., dict[str, Any]] | None = None,
    thumbnail_downloader: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fetch catalog, download deduplicated top/recent videos, analyze locally, and write manifest/summary."""
    want_thumbnails = with_thumbnails or include_all_assets
    want_titles = with_titles or include_all_assets

    channel_title, catalog, _ = load_or_fetch_catalog(
        channel_url,
        content_type=content_type,
        max_scan=max_scan,
        cache_dir=cache_dir,
        refresh_catalog=refresh_catalog,
        tab_fetcher=tab_fetcher,
    )
    channel_slug = derive_channel_slug(channel_url, channel_title)
    dest_root = out_dir if out_dir is not None else (research_dir(niche, "videos") / channel_slug)
    videos_dir = dest_root / "videos"
    analysis_root = dest_root / "analysis"
    dest_root.mkdir(parents=True, exist_ok=True)
    videos_dir.mkdir(parents=True, exist_ok=True)

    top_records, recent_records, unique_records = select_top_and_recent(
        catalog, top_n=top_n, recent_n=recent_n
    )
    overlap_count = sum(1 for r in unique_records if len(r["sets"]) == 2)
    print(
        f"[INFO] Selected {len(top_records)} top + {len(recent_records)} recent -> "
        f"{len(unique_records)} unique videos (overlap: {overlap_count})",
        flush=True,
    )

    analyze_fn: Callable[..., dict[str, Any]] | None = None
    if not skip_analysis:
        analyze_fn = analyzer or load_analyze_reference_fn()

    thumb_dl_fn = thumbnail_downloader or download_thumbnail
    thumbs_dir = dest_root / "thumbnails"
    thumb_cache_dir = cache_dir.parent / "thumbnails"
    thumb_sheet_records: list[dict[str, Any]] = []

    processed_records: list[dict[str, Any]] = []
    for idx, rec in enumerate(unique_records, start=1):
        entry = {
            "id": rec["id"],
            "title": rec["title"],
            "url": rec["url"],
            "content_type": rec.get("content_type") or content_type,
            "upload_rank": rec.get("upload_rank"),
            "view_count": rec.get("view_count"),
            "duration": rec.get("duration"),
            "sets": list(rec["sets"]),
            "top_rank": rec["top_rank"],
            "recent_rank": rec["recent_rank"],
            "video_path": None,
            "file_size_mb": None,
            "metrics_path": None,
            "contact_sheet_path": None,
            "thumbnail_path": None,
            "metrics": None,
            "error": None,
        }

        if want_thumbnails:
            thumb_slug = slugify_title(str(rec.get("title") or "thumbnail"), max_len=50)
            thumb_dest = thumbs_dir / f"{idx:02d}_{rec['id']}_{thumb_slug}.jpg"
            try:
                thumb_info = thumb_dl_fn(rec["id"], thumb_dest, thumb_cache_dir)
                entry["thumbnail_path"] = thumb_dest.relative_to(dest_root).as_posix()
                thumb_sheet_records.append(
                    {
                        "rank": rec.get("top_rank") or rec.get("recent_rank") or idx,
                        "id": rec["id"],
                        "title": rec["title"],
                        "view_count": rec.get("view_count") or 0,
                        "width": int(thumb_info.get("width") or 0),
                        "height": int(thumb_info.get("height") or 0),
                        "path": str(thumb_dest),
                    }
                )
            except Exception as exc:
                print(f"[WARN] Failed downloading thumbnail for {rec['id']}: {exc}", flush=True)

        try:
            video_path, from_cache = download_single_video(
                rec,
                videos_dir,
                max_height=max_height,
                refresh_videos=refresh_videos,
                downloader=video_downloader,
            )
            entry["video_path"] = video_path.relative_to(dest_root).as_posix()
            entry["file_size_mb"] = round(video_path.stat().st_size / (1024 * 1024), 3)
            cache_tag = "cached" if from_cache else "downloaded"
            print(
                f"[INFO] [{idx}/{len(unique_records)}] {rec['id']} ({cache_tag}, "
                f"{entry['file_size_mb']} MB) | sets={','.join(entry['sets'])}",
                flush=True,
            )
        except Exception as exc:
            entry["error"] = str(exc)
            print(f"[WARN] Failed downloading {rec['id']}: {exc}", flush=True)
            processed_records.append(entry)
            continue

        if not skip_analysis and analyze_fn is not None:
            video_analysis_dir = analysis_root / rec["id"]
            metrics_file = video_analysis_dir / "reference_metrics.json"
            sheet_file = video_analysis_dir / "contact_sheet.jpg"
            try:
                if (
                    not refresh_analysis
                    and metrics_file.is_file()
                    and sheet_file.is_file()
                ):
                    raw_payload = json.loads(metrics_file.read_text(encoding="utf-8"))
                else:
                    raw_payload = analyze_fn(video_path, video_analysis_dir, cols=4, rows=4)
                entry["metrics"] = extract_compact_metrics(raw_payload)
                if metrics_file.is_file():
                    entry["metrics_path"] = metrics_file.relative_to(dest_root).as_posix()
                if sheet_file.is_file():
                    entry["contact_sheet_path"] = sheet_file.relative_to(dest_root).as_posix()
            except Exception as exc:
                entry["error"] = f"analysis failed: {exc}"
                print(f"[WARN] Failed analyzing {rec['id']}: {exc}", flush=True)

        processed_records.append(entry)

    assets: dict[str, Any] = {}
    if want_thumbnails and thumb_sheet_records:
        sheet_paths = generate_contact_sheets(
            thumb_sheet_records,
            thumbs_dir,
            cols=5,
            rows=2,
        )
        assets["thumbnail_sheets"] = [p.relative_to(dest_root).as_posix() for p in sheet_paths]

    if want_titles and unique_records:
        titles_dir = dest_root / "titles"
        _, top_titles_path, report_path = export_title_analysis(
            output_dir=titles_dir,
            channel_title=channel_title,
            channel_url=normalize_channel_base_url(channel_url),
            all_videos=unique_records,
            top_n=len(unique_records),
            recent_n=len(unique_records),
        )
        assets["titles_list_path"] = top_titles_path.relative_to(dest_root).as_posix()
        assets["titles_report_path"] = report_path.relative_to(dest_root).as_posix()

    by_id = {r["id"]: r for r in processed_records}
    top_resolved = [by_id[r["id"]] for r in top_records]
    recent_resolved = [by_id[r["id"]] for r in recent_records]

    manifest: dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "channel": {
            "title": channel_title,
            "slug": channel_slug,
            "url": normalize_channel_base_url(channel_url),
            "total_catalog_entries": len(catalog),
        },
        "config": {
            "content_type": content_type,
            "top_n": top_n,
            "recent_n": recent_n,
            "max_height": max_height,
            "max_scan": max_scan,
            "skip_analysis": skip_analysis,
            "with_thumbnails": want_thumbnails,
            "with_titles": want_titles,
        },
        "overlap_count": overlap_count,
        "assets": assets,
        "top_watched": [{"id": r["id"], "rank": r["top_rank"]} for r in top_records],
        "most_recent": [{"id": r["id"], "rank": r["recent_rank"]} for r in recent_records],
        "aggregates": {
            "top_watched": compute_set_aggregates(top_resolved),
            "most_recent": compute_set_aggregates(recent_resolved),
            "all_unique": compute_set_aggregates(processed_records),
        },
        "videos": processed_records,
    }

    manifest_path = dest_root / "manifest.json"
    summary_path = dest_root / "summary.md"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    summary_path.write_text(build_summary_markdown(manifest), encoding="utf-8")
    print(f"[OK] Wrote {manifest_path} and {summary_path}", flush=True)
    return {
        "out_dir": dest_root,
        "manifest_path": manifest_path,
        "summary_path": summary_path,
        "manifest": manifest,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser."""
    parser = argparse.ArgumentParser(
        description=(
            "Download a competitor YouTube channel's top-watched and most-recent videos "
            "in compact low-res MP4 format and run local pacing/audio/contact-sheet analysis."
        )
    )
    parser.add_argument(
        "channel_url",
        help="YouTube channel URL (e.g. https://www.youtube.com/@SomeChannel)",
    )
    parser.add_argument(
        "--content-type",
        choices=("videos", "shorts", "all"),
        default=DEFAULT_CONTENT_TYPE,
        help="Channel tab(s) to scan (default: %(default)s)",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=DEFAULT_TOP_N,
        help="Number of top-watched videos to include (default: %(default)s)",
    )
    parser.add_argument(
        "--recent-n",
        type=int,
        default=DEFAULT_RECENT_N,
        help="Number of most-recent videos to include (default: %(default)s)",
    )
    parser.add_argument(
        "--max-height",
        type=int,
        default=DEFAULT_MAX_HEIGHT,
        help="Maximum video vertical resolution in pixels (default: %(default)s)",
    )
    parser.add_argument(
        "--max-scan",
        type=int,
        default=0,
        help="Max playlist entries to scan per tab (0 = entire tab) (default: %(default)s)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Output folder (default: niches/<niche>/research/videos/<channel_slug>)",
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
        help="Catalog cache directory (default: %(default)s)",
    )
    parser.add_argument(
        "--skip-analysis",
        action="store_true",
        help="Download videos only without running local ffmpeg analysis",
    )
    parser.add_argument(
        "--with-thumbnails",
        action="store_true",
        help="Also download full-res thumbnails and generate a contact sheet",
    )
    parser.add_argument(
        "--with-titles",
        action="store_true",
        help="Also export title pattern analysis for the selected videos",
    )
    parser.add_argument(
        "--include-all-assets",
        action="store_true",
        help="Shorthand to enable both --with-thumbnails and --with-titles",
    )
    parser.add_argument(
        "--refresh-catalog",
        action="store_true",
        help="Bypass catalog cache and re-scan YouTube",
    )
    parser.add_argument(
        "--refresh-videos",
        action="store_true",
        help="Re-download MP4 files even if already present on disk",
    )
    parser.add_argument(
        "--refresh-analysis",
        action="store_true",
        help="Re-run local ffmpeg analysis even if outputs already exist",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    args = build_arg_parser().parse_args(argv)
    run_competitor_video_research(
        args.channel_url,
        content_type=args.content_type,
        top_n=args.top_n,
        recent_n=args.recent_n,
        max_height=args.max_height,
        max_scan=args.max_scan,
        out_dir=args.out_dir,
        niche=args.niche,
        cache_dir=args.cache_dir,
        skip_analysis=args.skip_analysis,
        with_thumbnails=args.with_thumbnails,
        with_titles=args.with_titles,
        include_all_assets=args.include_all_assets,
        refresh_catalog=args.refresh_catalog,
        refresh_videos=args.refresh_videos,
        refresh_analysis=args.refresh_analysis,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
