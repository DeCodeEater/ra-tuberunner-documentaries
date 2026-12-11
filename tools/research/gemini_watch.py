"""Ask Gemini about a public YouTube video by URL, with no download (Gemini API, generateContent).

Gemini fetches the video itself, so this suits checking competitor numbers against the actual
upload: cut times in a window, transitions, on-screen text, music, zooms. It reads the picture as
frames sampled at `--fps` (Gemini's default is 1 per second, too coarse for cut timing; use 2-5 on
short windows) plus the audio track. Timestamps it gives are only as fine as that sampling, so
tag its answers [observed] and spot-check them before they become playbook rules (AGENTS.md).

Usage (from the repo root; the script reads plain environment variables, so pass --env-file):
    uv run --env-file .env python tools/research/gemini_watch.py "https://www.youtube.com/watch?v=ID" \
        --start 0 --end 120 --fps 4 --prompt "List every cut as MM:SS.s ..." \
        --out niches/documentary/research/<study>/gemini/ID_0-120.md

Writes the answer to `--out` (or prints it) and the full request/response record to `<out>.json`.
Only public (or unlisted) videos work. Free tier: about 8 hours of YouTube video per day.

Environment:
    GEMINI_API_KEY   required (aistudio.google.com/apikey)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

API_BASE = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = "gemini-flash-latest"  # free tier has no Pro quota
RESOLUTIONS = {"low": "MEDIA_RESOLUTION_LOW", "medium": "MEDIA_RESOLUTION_MEDIUM", "high": "MEDIA_RESOLUTION_HIGH"}

# transport(url, headers, body_bytes) -> (status, response_bytes)
Transport = Callable[[str, dict[str, str], bytes], tuple[int, bytes]]


class GeminiError(RuntimeError):
    pass


def urllib_transport(url: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=900) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def build_request(
    url: str,
    prompt: str,
    start: float | None = None,
    end: float | None = None,
    fps: float | None = None,
    resolution: str | None = None,
    temperature: float | None = None,
) -> dict[str, Any]:
    """The generateContent body: the YouTube URL as file data, then the question."""
    if "youtube.com/" not in url and "youtu.be/" not in url:
        raise GeminiError(f"not a YouTube URL: {url}")
    if start is not None and end is not None and end <= start:
        raise GeminiError("--end must be after --start")
    video: dict[str, Any] = {"fileData": {"fileUri": url}}
    meta: dict[str, Any] = {}
    if start is not None:
        meta["startOffset"] = f"{start:g}s"
    if end is not None:
        meta["endOffset"] = f"{end:g}s"
    if fps is not None:
        if not 0 < fps <= 24:
            raise GeminiError("--fps must be between 0 and 24")
        meta["fps"] = fps
    if meta:
        video["videoMetadata"] = meta
    body: dict[str, Any] = {"contents": [{"role": "user", "parts": [video, {"text": prompt}]}]}
    config: dict[str, Any] = {}
    if resolution:
        config["mediaResolution"] = RESOLUTIONS[resolution]
    if temperature is not None:
        config["temperature"] = temperature
    if config:
        body["generationConfig"] = config
    return body


def answer_text(response: dict[str, Any]) -> str:
    candidates = response.get("candidates") or []
    if not candidates:
        raise GeminiError(f"no answer: {json.dumps(response.get('promptFeedback', response))[:500]}")
    parts = candidates[0].get("content", {}).get("parts", [])
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not text:
        raise GeminiError(f"empty answer (finishReason={candidates[0].get('finishReason')})")
    return text


def generate(body: dict[str, Any], model: str, api_key: str, transport: Transport = urllib_transport) -> dict[str, Any]:
    url = f"{API_BASE}/models/{model}:generateContent"
    headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
    status, raw = transport(url, headers, json.dumps(body).encode())
    try:
        data = json.loads(raw or b"{}")
    except json.JSONDecodeError:
        raise GeminiError(f"HTTP {status}: {raw[:300]!r}") from None
    if status != 200:
        raise GeminiError(f"HTTP {status}: {data.get('error', {}).get('message', data)}")
    return data


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("url", help="YouTube watch/shorts URL (public or unlisted)")
    q = ap.add_mutually_exclusive_group(required=True)
    q.add_argument("--prompt", help="the question")
    q.add_argument("--prompt-file", type=Path, help="read the question from a file")
    ap.add_argument("--start", type=float, help="window start, seconds")
    ap.add_argument("--end", type=float, help="window end, seconds")
    ap.add_argument("--fps", type=float, help="frames sampled per second (Gemini default 1)")
    ap.add_argument("--resolution", choices=sorted(RESOLUTIONS), help="per-frame resolution (low = cheaper, longer videos)")
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--out", type=Path, help="write the answer here (and the record to <out>.json)")
    ap.add_argument("--force", action="store_true", help="overwrite --out")
    args = ap.parse_args(argv)

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("GEMINI_API_KEY is not set (run with: uv run --env-file .env python ...)", file=sys.stderr)
        return 2
    if args.out and args.out.exists() and not args.force:
        print(f"{args.out} exists; pass --force to overwrite", file=sys.stderr)
        return 2
    prompt = args.prompt if args.prompt is not None else args.prompt_file.read_text(encoding="utf-8")
    try:
        body = build_request(args.url, prompt, args.start, args.end, args.fps, args.resolution, args.temperature)
        response = generate(body, args.model, api_key)
        text = answer_text(response)
    except GeminiError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1

    usage = response.get("usageMetadata", {})
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        record = {"model": args.model, "request": body, "usage": usage, "modelVersion": response.get("modelVersion")}
        args.out.with_name(args.out.name + ".json").write_text(json.dumps(record, indent=2), encoding="utf-8")
        print(f"wrote {args.out} ({usage.get('totalTokenCount', '?')} tokens)")
    else:
        print(text)
        print(f"\n[{usage.get('totalTokenCount', '?')} tokens]", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
