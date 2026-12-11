"""Run check.py's copyright cut rules on a ChatCut timeline, the editor of record (user decision, 2026-12-09).

ChatCut saves each project as plain files: project.chatcutproject/timelines/<id>.json holds the placed
items (startFrame, durationFrames, sourceIn in microseconds) and assets/video/<id>.json holds each
asset's file path. This reads them straight from disk, so it checks what is really in the editor,
including every change the user made by hand, with the same rules as check.py:
clips < MAX_CLIP_S (2-second rule, near-continuous pieces counted as one), no reused source intervals,
plus a warning (never a fail) for possible same-shot rewinds.

Which clips count: picture or sound placed from a third-party file. By default that is any video asset
whose file lies outside this repo (our chapter cards, end card and renders live inside it). Use --film
to name the film by a piece of its path instead. Film sound on the timeline (an audio item cut from a
film asset) is checked the same way and listed, since long-form recaps carry none.

Usage (from the repo root):
  uv run python .agents/skills/video-editor/scripts/chatcut_check.py <projectId | project folder | timeline.json>
      [--timeline <id>] [--film <path text>] [--fps 30] [--cuts cuts.json]
      [--approved approved_clips.json] [--scenes film_log.tsv] [--report-only] [--json]

Clip ids are cN = Nth film clip in timeline order, counted from 1. --report-only prints the same
numbers but always exits 0 (for a cut that is logged rather than gated, e.g. a style test).

--approved lists the picture clips the user has approved to run 2 s or longer (Ra long-form only); film sound
is never excused. Slowed clips, transitions and --scenes (the 3-clip scene gap) are reported as warnings,
never fails: they are editorial rules (Ra: the channel's EDITING_RULES.md).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check import MAX_CLIP_S, _check_copyright_cuts, _check_duplicate_clips, _check_rewinds, _load_cuts  # noqa: E402

_US = 1_000_000
REPO_ROOT = Path(__file__).resolve().parents[4]
MAX_SLOW_CLIPS = 10  # EDITING_RULES: 7-10 slowed clips per video, never two in a row
SCENE_GAP_CLIPS = 3  # EDITING_RULES: clips from other scenes before a scene comes back
_APPROVED_TOL_S = 0.1
_SPEED_KEYS = ("speed", "playbackRate", "playbackSpeed", "rate")


def chatcut_projects_dir() -> Path:
    return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "ChatCut" / "projects"


def resolve(target: str, timeline_id: str | None) -> tuple[Path, Path]:
    """Return (project folder, timeline file) for a project id, a project folder or a timeline file."""
    p = Path(target)
    if p.suffix == ".json" and p.is_file():
        return p.parent.parent, p
    if p.is_dir():
        proj = p if p.name.endswith(".chatcutproject") else p / "project.chatcutproject"
    else:
        proj = chatcut_projects_dir() / target / "project.chatcutproject"
    if not proj.is_dir():
        raise SystemExit(f"No ChatCut project at {proj}")
    timelines = sorted((proj / "timelines").glob("*.json"))
    if timeline_id:
        hits = [t for t in timelines if t.stem.startswith(timeline_id)]
        if len(hits) != 1:
            raise SystemExit(f"Timeline {timeline_id!r} matches {len(hits)} files in {proj / 'timelines'}")
        return proj, hits[0]
    if not timelines:
        raise SystemExit(f"No timelines in {proj}")
    if len(timelines) > 1:
        print(f"Note: {len(timelines)} timelines; using the most recently saved. Pass --timeline to pick one.", file=sys.stderr)
    return proj, max(timelines, key=lambda t: t.stat().st_mtime)


def asset_paths(proj: Path) -> dict[str, str]:
    paths: dict[str, str] = {}
    for f in (proj / "assets" / "video").glob("*.json"):
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        paths[rec.get("id", f.stem)] = rec.get("path", "")
    return paths


def is_film(path: str, film: str | None) -> bool:
    if film:
        return film.lower() in path.lower()
    if not path:
        return False
    try:
        Path(path).resolve().relative_to(REPO_ROOT)
        return False  # our own render (chapter card, end card, overlay)
    except ValueError:
        return True


def _source_seconds(item: dict[str, Any], seconds: float) -> float:
    """Film seconds a placed item runs through: its length times its speed, following a speed curve if it has one."""
    v = next((item[k] for k in _SPEED_KEYS if item.get(k)), 1.0)
    if not isinstance(v, dict):
        return seconds * (float(v) if isinstance(v, (int, float)) and v > 0 else 1.0)
    points = sorted((p["sourceTimestamp"] / _US, float(p["rate"])) for p in v.get("points") or [])
    if not points:
        return seconds * float(v.get("rate") or 1.0)
    at = start = item.get("sourceIn", 0) / _US
    step = 0.005
    for _ in range(round(seconds / step)):
        nxt = next((k for k, q in enumerate(points) if q[0] > at), len(points))
        if nxt in (0, len(points)):
            rate = points[min(nxt, len(points) - 1)][1]
        else:
            (t0, r0), (t1, r1) = points[nxt - 1], points[nxt]
            rate = r0 + (r1 - r0) * (at - t0) / (t1 - t0)
        at += step * rate
    return at - start


def load_spans(timeline: dict[str, Any], paths: dict[str, str], film: str | None, fps: float, kind: str) -> list[dict[str, Any]]:
    items = [it for it in timeline.get(kind, []) if is_film(paths.get(it.get("assetId", ""), ""), film)]
    items.sort(key=lambda it: (it.get("startFrame", 0), it.get("trackId", "")))
    spans = []
    prefix = "c" if kind == "videoItems" else "a"
    for i, it in enumerate(items, 1):
        dur = it.get("durationFrames", 0) / fps
        used = _source_seconds(it, dur)
        src_in = it.get("sourceIn", 0) / _US
        spans.append({
            "id": f"{prefix}{i}",
            "item_id": it.get("id", ""),
            "source": paths.get(it.get("assetId", ""), it.get("assetId", "")),
            "in": src_in,
            "out": src_in + used,
            "duration": dur,
            "timeline_start": it.get("startFrame", 0) / fps,
            "speed": used / dur if dur else 1.0,
        })
    return spans


def load_approved(path: Path | None) -> list[dict[str, Any]]:
    """Clips the user approved to run 2 s or longer: {"long_clips": [{"in", "out", "on_screen_s", "line", "why", "approved"}]}."""
    if not path or not path.is_file():
        return []
    rows = json.loads(path.read_text(encoding="utf-8")).get("long_clips", [])
    for r in rows:
        if not (r.get("why") and r.get("approved")):
            raise SystemExit(f"{path.name}: the clip at {r.get('in')} needs both a reason (why) and the date the user approved it (approved).")
    return rows


def drop_approved(long_clips: list[dict[str, Any]], spans: list[dict[str, Any]], approved: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The long clips no approval covers. An approval covers its own film range, up to its own length on screen."""
    by_id = {s["id"]: s for s in spans}

    def covered(s: dict[str, Any]) -> bool:
        return any(r["in"] - _APPROVED_TOL_S <= s["in"] and s["out"] <= r["out"] + _APPROVED_TOL_S
                   and s["duration"] <= r.get("on_screen_s", r["out"] - r["in"]) + _APPROVED_TOL_S for r in approved)

    return [c for c in long_clips if not covered(by_id[c["id"]])]


def slow_clips(spans: list[dict[str, Any]]) -> tuple[list[str], list[tuple[str, str]]]:
    """Slowed clips, and the pairs of them that sit next to each other."""
    slow = [s["speed"] < 0.995 for s in spans]
    return ([s["id"] for s, x in zip(spans, slow) if x],
            [(a["id"], b["id"]) for a, b, x, y in zip(spans, spans[1:], slow, slow[1:]) if x and y])


def load_scenes(path: Path) -> list[tuple[float, float]]:
    """Scene ranges in film seconds, from the 'scene' rows of a film log (start, end, level, ...)."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [(float(r["start"]), float(r["end"])) for r in csv.DictReader(f, delimiter="\t") if r["level"] == "scene"]


def early_returns(spans: list[dict[str, Any]], scenes: list[tuple[float, float]]) -> tuple[list[str], list[str]]:
    """Clips whose scene was already used within the last SCENE_GAP_CLIPS clips, and clips in no logged scene."""
    def scene(s: dict[str, Any]) -> int | None:
        mid = (s["in"] + s["out"]) / 2
        return next((k for k, (a, b) in enumerate(scenes) if a <= mid < b), None)

    at = [scene(s) for s in spans]
    return ([s["id"] for i, s in enumerate(spans) if at[i] is not None and at[i] in at[max(0, i - SCENE_GAP_CLIPS):i]],
            [s["id"] for s, k in zip(spans, at) if k is None])


def transitions(timeline: dict[str, Any], proj: Path, film_items: set[str]) -> dict[str, int]:
    """How many joins between two film clips use each transition, most used first."""
    names = {}
    for f in (proj / "assets" / "pixel-transition").glob("*.json"):
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        names[rec.get("id", f.stem)] = rec.get("name") or rec.get("id", f.stem)
    count: dict[str, int] = {}
    for t in timeline.get("pixelTransitionItems", []):
        if t.get("enabled", True) and {t.get("incomingItemId"), t.get("outgoingItemId")} <= film_items:
            name = names.get(t.get("assetId", ""), t.get("assetId", "?"))
            count[name] = count.get(name, 0) + 1
    return dict(sorted(count.items(), key=lambda kv: -kv[1]))


def _tc(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:05.2f}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("target", help="ChatCut projectId, project folder, or timelines/<id>.json")
    ap.add_argument("--timeline", help="Timeline id (or prefix) when the project has several")
    ap.add_argument("--film", help="Text in the film's file path; default: any video asset outside this repo")
    ap.add_argument("--fps", type=float, default=30.0, help="Timeline frame rate (default 30)")
    ap.add_argument("--cuts", type=Path, help="Film shot-cut times (JSON {\"cuts\": [...]} or text), to sharpen the rewind warning")
    ap.add_argument("--approved", type=Path, help="The project's approved_clips.json: picture clips the user approved to run 2 s or longer")
    ap.add_argument("--scenes", type=Path, help="The film log (media/film_log.tsv), to count clips that break the 3-clip scene gap")
    ap.add_argument("--report-only", action="store_true", help="Print the numbers but always exit 0")
    ap.add_argument("--json", action="store_true", help="Print the full result as JSON")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    proj, tl_path = resolve(args.target, args.timeline)
    timeline = json.loads(tl_path.read_text(encoding="utf-8"))
    paths = asset_paths(proj)
    spans = load_spans(timeline, paths, args.film, args.fps, "videoItems")
    audio = load_spans(timeline, paths, args.film, args.fps, "audioItems")
    if not spans and not audio:
        raise SystemExit("No film clips found. Check --film, or that the film is a video asset outside the repo.")

    if args.approved and not args.approved.is_file():
        raise SystemExit(f"No approvals file at {args.approved}")
    long_clips, runs, stats = _check_copyright_cuts(spans)
    n_long = len(long_clips)
    long_clips = drop_approved(long_clips, spans, load_approved(args.approved))
    slow, slow_pairs = slow_clips(spans)
    early, unlogged = early_returns(spans, load_scenes(args.scenes)) if args.scenes else ([], [])
    joins = transitions(timeline, proj, {s["item_id"] for s in spans})
    dups = _check_duplicate_clips(spans)
    rewinds = _check_rewinds(spans, _load_cuts(args.cuts) if args.cuts else None)
    a_long, a_runs, _ = _check_copyright_cuts(audio)
    speeds = [s for s in spans if abs(s["speed"] - 1.0) > 1e-6]
    ok = not (long_clips or runs or dups or a_long or a_runs)
    films = sorted({s["source"] for s in spans + audio})

    if args.json:
        print(json.dumps({"pass": ok, "timeline": str(tl_path), "films": films, "clips": len(spans),
                          "film_audio_clips": len(audio), "stats": stats, "long_clips": long_clips,
                          "contiguous_runs": runs, "duplicates": dups,
                          "film_audio": {"long": a_long, "runs": a_runs},
                          "approved_long_clips": n_long - len(long_clips), "slowed": slow, "slowed_back_to_back": slow_pairs,
                          "transitions": joins, "scene_gap_breaks": early, "in_no_logged_scene": unlogged,
                          "speed_changed": [s["id"] for s in speeds], "possible_rewinds": rewinds}, indent=2))
        return 0 if ok or args.report_only else 1

    by_id = {s["id"]: s for s in spans + audio}
    end = max((s["timeline_start"] + s["duration"] for s in spans), default=0.0)
    print(f"{tl_path.parent.parent.name} / {timeline.get('name', tl_path.stem)}")
    print(f"Film: {', '.join(films)}")
    print(f"{len(spans)} film clips to {end:.2f} s; {len(audio)} film-audio clips. Ceiling < {MAX_CLIP_S} s.")
    durs = sorted(s["duration"] for s in spans)
    if durs:
        print(f"Clip length: min {durs[0]:.2f} s, median {durs[len(durs) // 2]:.2f} s, max {durs[-1]:.2f} s")
    if n_long > len(long_clips):
        print(f"{n_long - len(long_clips)} clip(s) run {MAX_CLIP_S:g} s or longer with the user's approval.")
    if len(spans) > 1:
        mix = ", ".join(f"{k} {v}" for k, v in joins.items()) or "none"
        print(f"Transitions on {sum(joins.values()) / (len(spans) - 1):.0%} of the cuts between film clips: {mix}")
    for c in long_clips + a_long:
        s = by_id[c["id"]]
        print(f"  LONG  {c['id']:>5} at {_tc(s['timeline_start'])}: {max(c['src_duration_s'], c['timeline_duration_s']):.2f} s")
    for r in runs + a_runs:
        print(f"  RUN   {' '.join(r['ids'])}: {r['run_src_s']:.2f} s of near-continuous source")
    for d in dups:
        print(f"  DUP   {d.get('a_id')} / {d.get('b_id')}: {d['overlap_s']:.2f} s shown twice")
    for s in speeds:
        print(f"  SPEED {s['id']:>5} at {_tc(s['timeline_start'])}: {s['speed']:.2f}x")
    if len(slow) > MAX_SLOW_CLIPS:
        print(f"  SLOW?  {len(slow)} slowed clips; the most is {MAX_SLOW_CLIPS}")
    for a, b in slow_pairs:
        print(f"  SLOW?  {a:>5} -> {b:<5} at {_tc(by_id[b]['timeline_start'])}: two slowed clips in a row")
    if args.scenes:
        print(f"  SCENE? {len(early)} of {len(spans)} clips go back to a scene used in the {SCENE_GAP_CLIPS} clips before (--json lists them)"
              + (f"; {len(unlogged)} sit in no logged scene" if unlogged else ""))
    for r in rewinds:
        later = "" if r["clips_apart"] == 1 else f" ({r['clips_apart']} clips later)"
        print(f"  REWIND? {r['a_id']:>5} -> {r['b_id']:<5} at {_tc(r['b_timeline_s'])}: jumps back {r['back_s']:.2f} s in the source{later}")
    if audio:
        print(f"  NOTE  {len(audio)} film-audio clip(s) on the timeline: long-form recaps carry none (brand/long-form.md §7).")
    verdict = "PASS" if ok else ("REPORT" if args.report_only else "FAIL")
    print(f"{verdict}: {len(long_clips) + len(a_long)} long clip(s), {len(runs) + len(a_runs)} contiguous run(s), "
          f"{len(dups)} reused interval(s)")
    return 0 if ok or args.report_only else 1


if __name__ == "__main__":
    raise SystemExit(main())
