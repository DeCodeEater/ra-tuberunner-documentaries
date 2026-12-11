"""Fetch and export top competitor YouTube transcripts using yt-dlp."""

from __future__ import annotations

import argparse
import contextlib
import html
import json
import re
import time
from pathlib import Path
from typing import Any

import yt_dlp

NICHES_ROOT = Path("niches")
DEFAULT_NICHE = "documentary"
DEFAULT_OUTPUT_NAME = "top-50.txt"
DEFAULT_CACHE_DIR = Path(".cache")
DEFAULT_LIMIT = 50

def research_dir(niche: str, kind: str) -> Path:
    """Return niches/<niche>/research/<kind>: competitor research, shared by every channel in the niche."""
    return NICHES_ROOT / niche / "research" / kind


DEFAULT_OUTPUT_PATH = research_dir(DEFAULT_NICHE, "scripts") / DEFAULT_OUTPUT_NAME

_EMOJI_PATTERN = re.compile(
    "["
    "\U0001f000-\U0001faff"
    "\U00002600-\U000027bf"
    "\U0000fe00-\U0000fe0f"
    "\U0000200d"
    "]+",
    flags=re.UNICODE,
)

_STAGE_NOISE_PATTERN = re.compile(
    r"\[\s*(?:music|applause|laughter|cheering|singing|silence|inaudible|background\s+music)\s*\]",
    flags=re.IGNORECASE,
)

_VIDEO_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
_VTT_TAG_PATTERN = re.compile(r"<[^>]+>")


def strip_emoji(text: str) -> str:
    """Remove emoji and pictograph codepoints while preserving regular text."""
    return _EMOJI_PATTERN.sub("", text)


def _clean_caption_fragment(text: str) -> str:
    """Unescape HTML entities, remove stage noise tags, strip emojis, and normalize spaces."""
    cleaned = html.unescape(text)
    cleaned = _STAGE_NOISE_PATTERN.sub("", cleaned)
    cleaned = strip_emoji(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def parse_json3_transcript(raw_json: str) -> str:
    """Parse a YouTube json3 subtitle payload into clean paragraphs."""
    payload = json.loads(raw_json)
    events = payload.get("events") or []

    paragraphs: list[list[str]] = []
    current_paragraph: list[str] = []
    prev_last_word_ms: int | None = None

    for event in events:
        segs = event.get("segs")
        if not segs:
            continue

        raw_chunk = "".join(str(seg.get("utf8", "")) for seg in segs)
        cleaned_chunk = _clean_caption_fragment(raw_chunk)
        if not cleaned_chunk:
            continue

        first_ms = int(event.get("tStartMs") or 0)
        max_offset_ms = max((int(seg.get("tOffsetMs") or 0) for seg in segs), default=0)
        last_ms = first_ms + max(0, max_offset_ms)

        if prev_last_word_ms is not None and (first_ms - prev_last_word_ms) >= 1800:
            if current_paragraph:
                paragraphs.append(current_paragraph)
                current_paragraph = []

        if current_paragraph and cleaned_chunk == current_paragraph[-1]:
            prev_last_word_ms = max(prev_last_word_ms or 0, last_ms)
            continue

        current_paragraph.append(cleaned_chunk)
        prev_last_word_ms = last_ms

    if current_paragraph:
        paragraphs.append(current_paragraph)

    formatted_paragraphs = [
        re.sub(r"[ \t]+", " ", " ".join(parts)).strip() for parts in paragraphs
    ]
    return "\n\n".join(p for p in formatted_paragraphs if p)


def _collapse_vtt_overlap(prev_line: str, curr_line: str) -> str | None:
    """Return non-overlapping addition for curr_line against prev_line, or None to skip."""
    if curr_line == prev_line or prev_line.startswith(curr_line):
        return None
    if curr_line.startswith(prev_line):
        return curr_line[len(prev_line) :].strip() or None

    prev_words = prev_line.split()
    curr_words = curr_line.split()
    max_overlap = min(len(prev_words), len(curr_words))
    for overlap in range(max_overlap, 2, -1):
        if prev_words[-overlap:] == curr_words[:overlap]:
            remainder = curr_words[overlap:]
            return " ".join(remainder) if remainder else None
    return curr_line


def parse_vtt_transcript(raw_vtt: str) -> str:
    """Parse a WebVTT subtitle payload into clean, deduplicated prose."""
    normalized = raw_vtt.replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n{2,}", normalized.strip())

    out_lines: list[str] = []
    for block in blocks:
        raw_lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not raw_lines:
            continue

        first_upper = raw_lines[0].upper()
        if (
            first_upper.startswith("WEBVTT")
            or first_upper.startswith("NOTE")
            or first_upper.startswith("STYLE")
            or first_upper.startswith("REGION")
        ):
            continue

        cue_lines: list[str] = []
        for idx, line in enumerate(raw_lines):
            if "-->" in line:
                continue
            if idx == 0 and len(raw_lines) > 1 and "-->" in raw_lines[1]:
                continue
            if re.match(r"^(?:Kind|Language):", line, flags=re.IGNORECASE):
                continue

            no_tags = _VTT_TAG_PATTERN.sub("", line)
            cleaned = _clean_caption_fragment(no_tags)
            if cleaned:
                cue_lines.append(cleaned)

        for cleaned in cue_lines:
            if not out_lines:
                out_lines.append(cleaned)
                continue

            prev = out_lines[-1]
            if cleaned.startswith(prev):
                out_lines[-1] = cleaned
                continue

            addition = _collapse_vtt_overlap(prev, cleaned)
            if addition:
                out_lines.append(addition)

    return re.sub(r"[ \t]+", " ", " ".join(out_lines)).strip()


def select_best_subtitle_lang(info: dict[str, Any]) -> tuple[str, str] | None:
    """Select the single best subtitle track as (source_type, lang_code)."""
    manual_subs = {
        k: v
        for k, v in (info.get("subtitles") or {}).items()
        if k != "live_chat" and v
    }
    auto_caps = {
        k: v
        for k, v in (info.get("automatic_captions") or {}).items()
        if k != "live_chat" and v
    }

    manual_pref = ["en", "en-orig", "en-US", "en-GB"]
    for lang in manual_pref:
        if lang in manual_subs:
            return ("manual", lang)
    for lang in sorted(manual_subs):
        if lang.startswith("en"):
            return ("manual", lang)

    auto_pref = ["en-orig", "en", "en-US", "en-GB"]
    for lang in auto_pref:
        if lang in auto_caps:
            return ("auto", lang)
    for lang in sorted(auto_caps):
        if lang.startswith("en"):
            return ("auto", lang)

    if manual_subs:
        return ("manual", next(iter(manual_subs)))
    if auto_caps:
        return ("auto", next(iter(auto_caps)))
    return None


def _extract_video_id(entry: dict[str, Any]) -> str | None:
    """Extract and validate an 11-character YouTube video ID from a playlist entry."""
    candidate = str(entry.get("id") or "").strip()
    if _VIDEO_ID_PATTERN.fullmatch(candidate):
        return candidate

    raw_url = str(entry.get("url") or "").strip()
    match = re.search(r"(?:/shorts/|v=)([A-Za-z0-9_-]{11})", raw_url)
    if match:
        return match.group(1)
    if _VIDEO_ID_PATTERN.fullmatch(raw_url):
        return raw_url
    return None


def _build_short_url(entry: dict[str, Any], video_id: str) -> str:
    """Build a canonical full YouTube URL for a playlist entry."""
    raw_url = str(entry.get("url") or "").strip()
    if raw_url.startswith("http://") or raw_url.startswith("https://"):
        return raw_url
    if raw_url.startswith("/"):
        return f"https://www.youtube.com{raw_url}"
    return f"https://www.youtube.com/shorts/{video_id}"


def _flatten_entries(entries: list[Any]) -> list[dict[str, Any]]:
    """Flatten nested yt-dlp playlist/tab entry trees into video entry dicts."""
    flattened: list[dict[str, Any]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        nested = item.get("entries")
        if isinstance(nested, list):
            flattened.extend(_flatten_entries(nested))
        else:
            flattened.append(item)
    return flattened


def list_channel_videos_by_views(channel_url: str) -> tuple[str, list[dict[str, Any]]]:
    """List channel videos sorted descending by view count."""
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
                "id": vid_id,
                "title": strip_emoji(str(entry.get("title") or "")).strip(),
                "view_count": int(view_count) if view_count is not None else None,
                "duration": entry.get("duration"),
                "url": _build_short_url(entry, vid_id),
            }
        )

    has_any_views = any(v["view_count"] is not None for v in videos)
    if videos and not has_any_views:
        print("[INFO] Flat playlist omitted view counts; fetching per-video counts...", flush=True)
        meta_opts: dict[str, Any] = {
            "skip_download": True,
            "quiet": True,
            "no_warnings": True,
            "ignoreerrors": True,
            "source_address": "0.0.0.0",
            "socket_timeout": 30,
            "retries": 5,
        }
        with yt_dlp.YoutubeDL(meta_opts) as ydl:
            for item in videos:
                info = ydl.extract_info(
                    f"https://www.youtube.com/watch?v={item['id']}",
                    download=False,
                )
                if info and info.get("view_count") is not None:
                    item["view_count"] = int(info["view_count"])
                time.sleep(0.5)

    videos.sort(
        key=lambda v: v["view_count"] if v["view_count"] is not None else -1,
        reverse=True,
    )
    return channel_title, videos


def _format_duration(seconds: int | float | None) -> str:
    """Format duration in seconds as 'Xm Ys (Ns)' or 'unknown'."""
    if seconds is None:
        return "unknown"
    total = int(round(float(seconds)))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours}h {mins}m {secs}s ({total}s)"
    if mins:
        return f"{mins}m {secs}s ({total}s)"
    return f"{secs}s"


def _format_upload_date(upload_date: str | None) -> str:
    """Format YYYYMMDD upload_date as YYYY-MM-DD."""
    if not upload_date or len(upload_date) != 8 or not upload_date.isdigit():
        return "unknown"
    return f"{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:8]}"


def _read_subtitle_file(sub_path: Path) -> str:
    """Read and parse a downloaded json3 or vtt subtitle file."""
    raw = sub_path.read_text(encoding="utf-8", errors="replace")
    if sub_path.suffix.lower() == ".json3":
        return parse_json3_transcript(raw)
    return parse_vtt_transcript(raw)


def _build_ydl_opts(sub_tmp_dir: Path) -> dict[str, Any]:
    """Build shared IPv4 yt-dlp options without downloading video or audio streams."""
    return {
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": False,
        "source_address": "0.0.0.0",
        "socket_timeout": 30,
        "retries": 5,
        "fragment_retries": 5,
        "sleep_interval_subtitles": 2,
        "subtitlesformat": "json3/vtt/best",
        "outtmpl": {"subtitle": str(sub_tmp_dir / "%(id)s.%(ext)s")},
    }


def _download_subtitle_fallback(
    ydl: yt_dlp.YoutubeDL,
    info: dict[str, Any],
    source_type: str,
    lang_code: str,
) -> str:
    """Fetch subtitle payload directly from info caption URL if disk write was skipped."""
    tracks = (
        info.get("subtitles") if source_type == "manual" else info.get("automatic_captions")
    ) or {}
    formats = tracks.get(lang_code) or []
    preferred: dict[str, Any] | None = None
    for wanted_ext in ("json3", "vtt"):
        for fmt in formats:
            if isinstance(fmt, dict) and fmt.get("ext") == wanted_ext and fmt.get("url"):
                preferred = fmt
                break
        if preferred is not None:
            break

    if preferred is None:
        return ""

    with ydl.urlopen(preferred["url"]) as resp:
        raw = resp.read().decode("utf-8", errors="replace")

    if preferred.get("ext") == "json3":
        return parse_json3_transcript(raw)
    return parse_vtt_transcript(raw)


def fetch_video_transcript(
    video_stub: dict[str, Any],
    cache_dir: Path,
    sleep_seconds: float = 1.5,
    ydl: yt_dlp.YoutubeDL | None = None,
) -> dict[str, Any] | None:
    """Fetch metadata and single-track transcript for one video with disk caching."""
    video_id = video_stub["id"]
    videos_cache_dir = cache_dir / "videos"
    sub_tmp_dir = cache_dir / "tmp_subs"
    videos_cache_dir.mkdir(parents=True, exist_ok=True)
    sub_tmp_dir.mkdir(parents=True, exist_ok=True)

    cache_file = videos_cache_dir / f"{video_id}.json"
    if cache_file.exists():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if cached.get("no_captions"):
            return None
        if cached.get("transcript"):
            return cached

    cm = (
        contextlib.nullcontext(ydl)
        if ydl is not None
        else yt_dlp.YoutubeDL(_build_ydl_opts(sub_tmp_dir))
    )
    with cm as active_ydl:
        watch_url = f"https://www.youtube.com/watch?v={video_id}"
        info = active_ydl.extract_info(watch_url, download=False, process=False)
        if not info:
            raise RuntimeError(f"Failed to extract video metadata for {video_id}")

        choice = select_best_subtitle_lang(info)
        title = strip_emoji(str(info.get("title") or video_stub.get("title") or "")).strip()
        view_count = info.get("view_count")
        if view_count is None:
            view_count = video_stub.get("view_count")
        duration = info.get("duration") or video_stub.get("duration")
        upload_date = _format_upload_date(info.get("upload_date"))
        canonical_url = video_stub.get("url") or f"https://www.youtube.com/shorts/{video_id}"

        if choice is None:
            payload = {
                "id": video_id,
                "title": title,
                "view_count": int(view_count) if view_count is not None else 0,
                "duration": duration,
                "upload_date": upload_date,
                "url": canonical_url,
                "no_captions": True,
                "transcript": "",
            }
            cache_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            time.sleep(sleep_seconds)
            return None

        source_type, lang_code = choice

        for stale in sub_tmp_dir.glob(f"{video_id}*"):
            stale.unlink(missing_ok=True)

        active_ydl.params["subtitleslangs"] = [lang_code]
        active_ydl.params["writesubtitles"] = source_type == "manual"
        active_ydl.params["writeautomaticsub"] = source_type == "auto"
        active_ydl.process_ie_result(dict(info), download=True)

        written_files = sorted(
            sub_tmp_dir.glob(f"{video_id}*"),
            key=lambda p: 0 if p.suffix.lower() == ".json3" else 1,
        )
        transcript = ""
        for sub_file in written_files:
            if sub_file.is_file():
                transcript = _read_subtitle_file(sub_file)
                if transcript:
                    break

        for sub_file in written_files:
            sub_file.unlink(missing_ok=True)

        if not transcript:
            transcript = _download_subtitle_fallback(active_ydl, info, source_type, lang_code)

        if not transcript:
            payload = {
                "id": video_id,
                "title": title,
                "view_count": int(view_count) if view_count is not None else 0,
                "duration": duration,
                "upload_date": upload_date,
                "url": canonical_url,
                "no_captions": True,
                "transcript": "",
            }
            cache_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            time.sleep(sleep_seconds)
            return None

        payload = {
            "id": video_id,
            "title": title,
            "view_count": int(view_count) if view_count is not None else 0,
            "duration": duration,
            "upload_date": upload_date,
            "url": canonical_url,
            "caption_source": f"{lang_code} ({source_type})",
            "no_captions": False,
            "transcript": transcript,
        }
        cache_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        time.sleep(sleep_seconds)
        return payload


def export_transcripts_txt(
    output_path: Path,
    channel_title: str,
    channel_url: str,
    total_found: int,
    skipped_count: int,
    records: list[dict[str, Any]],
) -> None:
    """Write ranked transcripts into a clean UTF-8 .txt research file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    lines: list[str] = [
        "COMPETITOR SCRIPT RESEARCH",
        f"Channel: {strip_emoji(channel_title)} ({channel_url})",
        f"Total Channel Shorts Found: {total_found}",
        f"Scripts Exported: {len(records)} (ranked by view count, highest to lowest)",
        f"Skipped (No Captions): {skipped_count}",
        "",
    ]

    for idx, rec in enumerate(records, start=1):
        transcript = strip_emoji(str(rec.get("transcript", ""))).strip()
        word_count = len(transcript.split())
        views_str = f"{int(rec.get('view_count') or 0):,}"
        dur_str = _format_duration(rec.get("duration"))
        date_str = str(rec.get("upload_date") or "unknown")
        title_str = strip_emoji(str(rec.get("title") or "Untitled")).strip()
        url_str = str(rec.get("url") or "")
        caption_src = str(rec.get("caption_source") or "unknown")

        lines.extend(
            [
                "=" * 80,
                f"#{idx:02d} | Views: {views_str} | Duration: {dur_str} | Words: {word_count} | Date: {date_str}",
                f"Title: {title_str}",
                f"URL: {url_str}",
                f"Caption Track: {caption_src}",
                "-" * 80,
                transcript,
                "",
            ]
        )

    output_text = strip_emoji("\n".join(lines).rstrip() + "\n")
    output_path.write_text(output_text, encoding="utf-8", newline="\n")


_TRANSIENT_NET_MARKERS = (
    "getaddrinfo failed",
    "ssleoferror",
    "unexpected_eof_while_reading",
    "transporterror",
    "timed out",
    "connectionerror",
    "timeouterror",
    "incomplete read",
    "remotedisconnected",
    "connection reset",
    "winerror",
)


def _is_transient_network_error(exc: Exception) -> bool:
    """Return True when an exception indicates a transient DNS/TLS/socket drop."""
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return True
    msg = f"{type(exc).__name__}: {exc}".lower()
    return any(marker in msg for marker in _TRANSIENT_NET_MARKERS)


def collect_top_transcripts(
    channel_url: str,
    limit: int,
    output_path: Path,
    cache_dir: Path,
) -> tuple[int, int, list[dict[str, Any]]]:
    """Fetch top-N most popular captioned transcripts from a YouTube channel tab."""
    print(f"[INFO] Listing videos from: {channel_url}", flush=True)
    channel_title, ranked_videos = list_channel_videos_by_views(channel_url)
    total_found = len(ranked_videos)
    print(f"[INFO] Channel '{channel_title}': found {total_found} unique videos", flush=True)

    collected: list[dict[str, Any]] = []
    skipped_count = 0
    extra_boundary_checked = 0
    boundary_flat_views: int | None = None
    retry_delays = (3, 8, 15, 30)

    sub_tmp_dir = cache_dir / "tmp_subs"
    sub_tmp_dir.mkdir(parents=True, exist_ok=True)

    shared_ydl = yt_dlp.YoutubeDL(_build_ydl_opts(sub_tmp_dir))
    try:
        for idx, stub in enumerate(ranked_videos, start=1):
            if len(collected) >= limit:
                stub_views = stub.get("view_count")
                if extra_boundary_checked >= 5 or (
                    boundary_flat_views is not None
                    and stub_views is not None
                    and stub_views < boundary_flat_views
                ):
                    break
                extra_boundary_checked += 1

            record: dict[str, Any] | None = None
            non_transient_failed = False

            for attempt, delay in enumerate(retry_delays, start=1):
                try:
                    record = fetch_video_transcript(
                        stub, cache_dir=cache_dir, ydl=shared_ydl
                    )
                    break
                except Exception as exc:
                    if not _is_transient_network_error(exc):
                        print(f"[WARN] Failed {stub['id']} ({idx}/{total_found}): {exc}", flush=True)
                        non_transient_failed = True
                        break
                    if attempt == len(retry_delays):
                        raise RuntimeError(
                            f"Network unreachable after {len(retry_delays)} attempts on "
                            f"{stub['id']} ({idx}/{total_found}): {exc}"
                        ) from exc
                    print(
                        f"[WARN] Transient network error on {stub['id']} "
                        f"(attempt {attempt}/{len(retry_delays)}): {exc}; retrying in {delay}s...",
                        flush=True,
                    )
                    shared_ydl.close()
                    time.sleep(delay)
                    shared_ydl = yt_dlp.YoutubeDL(_build_ydl_opts(sub_tmp_dir))

            if non_transient_failed:
                skipped_count += 1
                continue

            if record is None:
                skipped_count += 1
                print(f"[INFO] Skipped {stub['id']} (no usable captions)", flush=True)
                continue

            collected.append(record)
            if len(collected) == limit:
                boundary_flat_views = stub.get("view_count")

            words = len(record["transcript"].split())
            print(
                f"[INFO] [{len(collected)}/{limit}] Fetched {record['id']} "
                f"({record['view_count']:,} views, {words} words)",
                flush=True,
            )
    finally:
        shared_ydl.close()

    collected.sort(key=lambda r: int(r.get("view_count") or 0), reverse=True)
    top_records = collected[:limit]

    export_transcripts_txt(
        output_path=output_path,
        channel_title=channel_title,
        channel_url=channel_url,
        total_found=total_found,
        skipped_count=skipped_count,
        records=top_records,
    )
    print(f"[OK] Exported {len(top_records)} scripts to {output_path}", flush=True)
    return total_found, skipped_count, top_records


def build_arg_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Fetch and export top competitor YouTube transcripts using yt-dlp."
    )
    parser.add_argument(
        "--url",
        required=True,
        help="YouTube channel/tab URL to inspect",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        help="Maximum number of top-viewed transcripts to export (default: %(default)s)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Destination .txt file path "
        f"(default: niches/<niche>/research/scripts/{DEFAULT_OUTPUT_NAME})",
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
        help="Directory for caching per-video metadata/transcripts (default: %(default)s)",
    )
    return parser


def main() -> int:
    """CLI entrypoint."""
    args = build_arg_parser().parse_args()
    collect_top_transcripts(
        channel_url=args.url,
        limit=args.limit,
        output_path=args.output or research_dir(args.niche, "scripts") / DEFAULT_OUTPUT_NAME,
        cache_dir=args.cache_dir,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
