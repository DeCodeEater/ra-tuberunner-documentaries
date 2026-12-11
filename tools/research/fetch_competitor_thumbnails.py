"""Fetch, cache, and catalog top competitor YouTube thumbnails using yt-dlp and Pillow."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import time
import urllib.error
import urllib.request
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

import yt_dlp
from PIL import Image, ImageDraw, ImageFont, ImageOps

from fetch_competitor_scripts import (
    DEFAULT_NICHE,
    _format_duration,
    _is_transient_network_error,
    list_channel_videos_by_views,
    research_dir,
    strip_emoji,
)

DEFAULT_OUTPUT_DIR = research_dir(DEFAULT_NICHE, "thumbnails") / "competitor"
DEFAULT_CACHE_DIR = Path(".cache") / "thumbnails"
DEFAULT_LIMIT = 50
DEFAULT_COLS = 5
DEFAULT_ROWS = 5

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def slugify_title(text: str, max_len: int = 50) -> str:
    """Convert a video title into a clean ASCII-friendly filename slug."""
    cleaned = strip_emoji(text or "").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")
    if max_len > 0 and len(slug) > max_len:
        slug = slug[:max_len].rstrip("-")
    return slug or "untitled"


def build_thumbnail_candidate_urls(
    video_id: str,
    extra_urls: list[str] | None = None,
) -> list[str]:
    """Return ordered YouTube thumbnail candidate URLs from highest to lowest resolution."""
    candidates = [
        f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg",
        f"https://i.ytimg.com/vi/{video_id}/hq720.jpg",
        f"https://i.ytimg.com/vi/{video_id}/sddefault.jpg",
        f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
    ]
    seen = set(candidates)
    for url in extra_urls or []:
        clean = str(url or "").strip()
        if clean and clean not in seen:
            seen.add(clean)
            candidates.append(clean)
    return candidates


def _default_http_fetch(url: str, timeout: int) -> bytes:
    """Download raw bytes from a URL with a standard browser User-Agent."""
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _validate_and_encode_jpeg(raw: bytes) -> tuple[bytes, int, int]:
    """Decode raw image bytes with Pillow, validate integrity, and encode as RGB JPEG."""
    with Image.open(BytesIO(raw)) as im:
        im.load()
        width, height = im.size
        rgb = im.convert("RGB")
        buf = BytesIO()
        rgb.save(buf, format="JPEG", quality=92)
        return buf.getvalue(), width, height


def download_thumbnail(
    video_id: str,
    dest_path: Path,
    cache_dir: Path,
    extra_urls: list[str] | None = None,
    timeout: int = 20,
    http_fetcher: Callable[[str, int], bytes] | None = None,
) -> dict[str, Any]:
    """Download the best available thumbnail for video_id with disk caching."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    cache_img = cache_dir / f"{video_id}.jpg"
    cache_meta = cache_dir / f"{video_id}.meta.json"

    if cache_img.exists() and cache_meta.exists():
        try:
            meta = json.loads(cache_meta.read_text(encoding="utf-8"))
            with Image.open(cache_img) as im:
                im.load()
                width, height = im.size
            shutil.copy2(cache_img, dest_path)
            return {
                "width": int(meta.get("width") or width),
                "height": int(meta.get("height") or height),
                "source_url": str(meta.get("source_url") or ""),
                "bytes": dest_path.stat().st_size,
                "cached": True,
            }
        except Exception:
            cache_img.unlink(missing_ok=True)
            cache_meta.unlink(missing_ok=True)

    fetcher = http_fetcher or _default_http_fetch
    candidates = build_thumbnail_candidate_urls(video_id, extra_urls=extra_urls)
    best_fallback: tuple[bytes, int, int, str] | None = None
    last_error: Exception | None = None

    for url in candidates:
        raw: bytes | None = None
        for attempt, delay in enumerate((1.0, 3.0), start=1):
            try:
                raw = fetcher(url, timeout)
                break
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code in (400, 403, 404, 410):
                    break
                if attempt == 2:
                    break
                time.sleep(delay)
            except Exception as exc:
                last_error = exc
                if not _is_transient_network_error(exc) or attempt == 2:
                    break
                time.sleep(delay)

        if not raw:
            continue

        try:
            jpeg_bytes, width, height = _validate_and_encode_jpeg(raw)
        except Exception as exc:
            last_error = exc
            continue

        # Reject YouTube's 120x90 gray placeholder while higher-resolution candidates remain.
        if width < 320 or height < 180:
            if best_fallback is None or (width * height) > (best_fallback[1] * best_fallback[2]):
                best_fallback = (jpeg_bytes, width, height, url)
            continue

        cache_img.write_bytes(jpeg_bytes)
        meta_payload = {
            "id": video_id,
            "width": width,
            "height": height,
            "source_url": url,
            "bytes": len(jpeg_bytes),
        }
        cache_meta.write_text(
            json.dumps(meta_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        dest_path.write_bytes(jpeg_bytes)
        return {
            "width": width,
            "height": height,
            "source_url": url,
            "bytes": len(jpeg_bytes),
            "cached": False,
        }

    if best_fallback is not None:
        jpeg_bytes, width, height, url = best_fallback
        cache_img.write_bytes(jpeg_bytes)
        meta_payload = {
            "id": video_id,
            "width": width,
            "height": height,
            "source_url": url,
            "bytes": len(jpeg_bytes),
        }
        cache_meta.write_text(
            json.dumps(meta_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        dest_path.write_bytes(jpeg_bytes)
        return {
            "width": width,
            "height": height,
            "source_url": url,
            "bytes": len(jpeg_bytes),
            "cached": False,
        }

    raise RuntimeError(f"No valid thumbnail downloaded for {video_id}: {last_error}")


def _fetch_ytdlp_thumbnail_urls(video_id: str) -> list[str]:
    """Fetch explicit thumbnail URLs for a single video via yt-dlp as a fallback."""
    opts: dict[str, Any] = {
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "source_address": "0.0.0.0",
        "socket_timeout": 30,
        "retries": 3,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(
            f"https://www.youtube.com/watch?v={video_id}",
            download=False,
        ) or {}
    thumbs = list(info.get("thumbnails") or [])
    thumbs.sort(
        key=lambda t: (
            int(t.get("width") or 0) * int(t.get("height") or 0),
            int(t.get("preference") or 0),
        ),
        reverse=True,
    )
    return [str(t["url"]) for t in thumbs if isinstance(t, dict) and t.get("url")]


def _load_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    """Load a readable sans-serif TrueType font with cross-platform fallback."""
    candidates = (
        Path("C:/Windows/Fonts/segoeui.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("/System/Library/Fonts/Helvetica.ttc"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    )
    for font_path in candidates:
        if font_path.exists():
            try:
                return ImageFont.truetype(str(font_path), size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _truncate_text(text: str, max_chars: int) -> str:
    """Truncate text cleanly with ASCII ellipsis if it exceeds max_chars."""
    clean = strip_emoji(text or "").strip()
    if len(clean) <= max_chars:
        return clean
    return clean[: max(1, max_chars - 3)].rstrip() + "..."


def generate_contact_sheets(
    records: list[dict[str, Any]],
    output_dir: Path,
    cols: int = DEFAULT_COLS,
    rows: int = DEFAULT_ROWS,
    thumb_size: tuple[int, int] = (384, 216),
) -> list[Path]:
    """Render numbered contact sheet JPEGs for visual inspection of all thumbnails."""
    output_dir.mkdir(parents=True, exist_ok=True)
    per_page = max(1, cols * rows)
    cell_w, cell_h = thumb_size
    caption_h = 46
    gutter = 14
    margin = 18

    font_top = _load_font(14)
    font_sub = _load_font(12)
    created_paths: list[Path] = []

    for page_idx in range(0, len(records), per_page):
        chunk = records[page_idx : page_idx + per_page]
        sheet_num = (page_idx // per_page) + 1
        actual_rows = (len(chunk) + cols - 1) // cols

        canvas_w = margin * 2 + cols * cell_w + (cols - 1) * gutter
        canvas_h = margin * 2 + actual_rows * (cell_h + caption_h) + (actual_rows - 1) * gutter
        sheet = Image.new("RGB", (canvas_w, canvas_h), (18, 18, 22))
        draw = ImageDraw.Draw(sheet)

        for idx_in_page, rec in enumerate(chunk):
            r = idx_in_page // cols
            c = idx_in_page % cols
            x0 = margin + c * (cell_w + gutter)
            y0 = margin + r * (cell_h + caption_h + gutter)

            img_path = Path(rec["path"])
            if img_path.exists():
                with Image.open(img_path) as im:
                    fitted = ImageOps.pad(
                        im.convert("RGB"),
                        (cell_w, cell_h),
                        method=Image.Resampling.LANCZOS,
                        color=(12, 12, 14),
                    )
                sheet.paste(fitted, (x0, y0))
            else:
                draw.rectangle([x0, y0, x0 + cell_w, y0 + cell_h], fill=(40, 20, 20))

            draw.rectangle(
                [x0, y0 + cell_h, x0 + cell_w - 1, y0 + cell_h + caption_h - 1],
                fill=(28, 28, 34),
            )
            rank = int(rec.get("rank") or 0)
            views_str = f"{int(rec.get('view_count') or 0):,}"
            res_str = f"{rec.get('width', '?')}x{rec.get('height', '?')}"
            line1 = f"#{rank:02d} | {views_str} views | {res_str}"
            line2 = _truncate_text(str(rec.get("title") or "Untitled"), 48)

            draw.text((x0 + 8, y0 + cell_h + 5), line1, fill=(245, 208, 90), font=font_top)
            draw.text((x0 + 8, y0 + cell_h + 24), line2, fill=(230, 230, 235), font=font_sub)

        out_path = output_dir / f"contact_sheet_{sheet_num:02d}.jpg"
        sheet.save(out_path, format="JPEG", quality=90)
        created_paths.append(out_path)

    return created_paths


def export_manifest_and_index(
    output_dir: Path,
    channel_title: str,
    channel_url: str,
    total_found: int,
    records: list[dict[str, Any]],
) -> tuple[Path, Path]:
    """Write manifest.json and clean UTF-8 index.txt summarizing downloaded thumbnails."""
    output_dir.mkdir(parents=True, exist_ok=True)
    clean_channel = strip_emoji(channel_title).strip()

    manifest_records = []
    for rec in records:
        manifest_records.append(
            {
                "rank": int(rec["rank"]),
                "id": rec["id"],
                "title": strip_emoji(str(rec.get("title") or "")).strip(),
                "view_count": int(rec.get("view_count") or 0),
                "duration": rec.get("duration"),
                "url": rec.get("url") or "",
                "width": int(rec.get("width") or 0),
                "height": int(rec.get("height") or 0),
                "bytes": int(rec.get("bytes") or 0),
                "filename": rec.get("filename") or "",
                "source_url": rec.get("source_url") or "",
            }
        )

    manifest_payload = {
        "channel_title": clean_channel,
        "channel_url": channel_url,
        "total_channel_videos": total_found,
        "exported_count": len(manifest_records),
        "thumbnails": manifest_records,
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    lines: list[str] = [
        "COMPETITOR THUMBNAIL RESEARCH",
        f"Channel: {clean_channel} ({channel_url})",
        f"Total Channel Videos Found: {total_found}",
        f"Thumbnails Exported: {len(manifest_records)} (ranked by view count, highest to lowest)",
        "",
    ]
    for rec in manifest_records:
        views_str = f"{rec['view_count']:,}"
        dur_str = _format_duration(rec.get("duration"))
        res_str = f"{rec['width']}x{rec['height']}"
        lines.extend(
            [
                "=" * 80,
                f"#{rec['rank']:02d} | Views: {views_str} | Duration: {dur_str} | Resolution: {res_str}",
                f"Title: {rec['title']}",
                f"URL: {rec['url']}",
                f"File: {rec['filename']}",
            ]
        )

    index_path = output_dir / "index.txt"
    index_text = strip_emoji("\n".join(lines).rstrip() + "\n")
    index_path.write_text(index_text, encoding="utf-8", newline="\n")
    return manifest_path, index_path


def _canonical_video_url(stub: dict[str, Any], channel_url: str) -> str:
    """Normalize a video stub URL to watch?v= unless the source tab is Shorts."""
    vid = stub["id"]
    raw = str(stub.get("url") or "").strip()
    if "/shorts" in channel_url.lower() and "/shorts/" in raw:
        return raw
    if "watch?v=" in raw:
        return raw
    return f"https://www.youtube.com/watch?v={vid}"


def collect_top_thumbnails(
    channel_url: str,
    limit: int = DEFAULT_LIMIT,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    cols: int = DEFAULT_COLS,
    rows: int = DEFAULT_ROWS,
) -> tuple[int, list[dict[str, Any]], list[Path]]:
    """Fetch and export the top-N most-viewed video thumbnails from a YouTube channel."""
    print(f"[INFO] Listing videos from: {channel_url}", flush=True)
    channel_title, ranked_videos = list_channel_videos_by_views(channel_url)
    total_found = len(ranked_videos)
    print(f"[INFO] Channel '{channel_title}': found {total_found} unique videos", flush=True)

    selected = ranked_videos[: max(0, limit)]
    output_dir.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []

    for rank, stub in enumerate(selected, start=1):
        vid = stub["id"]
        title = strip_emoji(str(stub.get("title") or "Untitled")).strip()
        slug = slugify_title(title)
        filename = f"{rank:02d}_{vid}_{slug}.jpg"
        dest_path = output_dir / filename

        try:
            dl_info = download_thumbnail(vid, dest_path=dest_path, cache_dir=cache_dir)
        except Exception:
            extra_urls = _fetch_ytdlp_thumbnail_urls(vid)
            dl_info = download_thumbnail(
                vid,
                dest_path=dest_path,
                cache_dir=cache_dir,
                extra_urls=extra_urls,
            )

        record = {
            "rank": rank,
            "id": vid,
            "title": title,
            "view_count": int(stub.get("view_count") or 0),
            "duration": stub.get("duration"),
            "url": _canonical_video_url(stub, channel_url),
            "width": dl_info["width"],
            "height": dl_info["height"],
            "bytes": dl_info["bytes"],
            "filename": filename,
            "path": str(dest_path),
            "source_url": dl_info["source_url"],
        }
        records.append(record)
        cache_tag = "cached" if dl_info["cached"] else "fetched"
        print(
            f"[INFO] [{rank:02d}/{len(selected)}] {vid} ({record['view_count']:,} views) "
            f"{record['width']}x{record['height']} [{cache_tag}]",
            flush=True,
        )
        if not dl_info["cached"]:
            time.sleep(0.25)

    manifest_path, index_path = export_manifest_and_index(
        output_dir=output_dir,
        channel_title=channel_title,
        channel_url=channel_url,
        total_found=total_found,
        records=records,
    )
    sheet_paths = generate_contact_sheets(
        records=records,
        output_dir=output_dir,
        cols=cols,
        rows=rows,
    )
    print(
        f"[OK] Exported {len(records)} thumbnails, {manifest_path.name}, "
        f"{index_path.name}, and {len(sheet_paths)} contact sheet(s) to {output_dir}",
        flush=True,
    )
    return total_found, records, sheet_paths


def build_arg_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Fetch and catalog top competitor YouTube thumbnails using yt-dlp and Pillow."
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
        help="Maximum number of top-viewed thumbnails to download (default: %(default)s)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Destination folder for thumbnails, manifest, and contact sheets "
        "(default: niches/<niche>/research/thumbnails/<channel_slug>)",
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
        help="Directory for caching per-video thumbnails (default: %(default)s)",
    )
    parser.add_argument(
        "--cols",
        type=int,
        default=DEFAULT_COLS,
        help="Columns per contact sheet (default: %(default)s)",
    )
    parser.add_argument(
        "--rows",
        type=int,
        default=DEFAULT_ROWS,
        help="Rows per contact sheet (default: %(default)s)",
    )
    return parser


def main() -> int:
    """CLI entrypoint."""
    from fetch_competitor_videos import derive_channel_slug  # here, not at the top: that module imports this one

    args = build_arg_parser().parse_args()
    collect_top_thumbnails(
        channel_url=args.url,
        limit=args.limit,
        output_dir=args.output_dir
        or research_dir(args.niche, "thumbnails") / derive_channel_slug(args.url),
        cache_dir=args.cache_dir,
        cols=args.cols,
        rows=args.rows,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
