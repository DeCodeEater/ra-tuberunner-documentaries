"""Measure the music bed (BGM) of a narrated video: presence, level under voice, ducking, segments, tempo.

Method: narration is almost always mixed dead-centre, so it lives in the MID signal (L+R)/2 and
cancels out of the SIDE signal (L-R)/2. Most music beds are stereo, so SIDE is a usable proxy for
the bed. This is the same mid/side split from our earlier manual audits, made repeatable.

Limits (also written into every JSON result):
- A mono or near-mono mix has no SIDE signal, so the bed can't be separated (`mono_mix: true`).
- Most beds are partly mono. The analyzer learns the music's MID/SIDE balance from moments of
  music without voice (`music_mid_side_gap_db`) and corrects `bed_under_voice_db` with it. When
  under 5% of the runtime is music-only, that balance is a guess (`bed_estimate_reliable: false`).
- Stereo film audio and SFX also land in SIDE and read as "music".
- Track changes inside one continuous music segment are not detected.

Usage:
    uv run python tools/research/analyze_audio_bgm.py <video.mp4>
    uv run python tools/research/analyze_audio_bgm.py niches/<niche>/research/videos/<competitor>
The folder form analyzes every MP4 in <folder>/videos/, writes analysis/<video_id>/audio_bgm.json
(+ .png), and an audio_bgm_summary.md with per-video rows and medians.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE = 11025  # plenty for level/tempo work, keeps decoding fast
WINDOW_S = 0.1  # level frames
TEMPO_FRAME = 256  # ~23 ms at 11025 Hz, for the onset envelope
TEMPO_HOP = 64  # ~5.8 ms hop: fine lag resolution avoids octave errors from lag rounding
VOICE_GAP_DB = 6.0  # MID must beat SIDE by this much to count as voice
MUSIC_RANGE_DB = 40.0  # SIDE within this many dB of loud voice level counts as music present
MONO_SIDE_DB = -45.0  # overall SIDE this far below MID means a mono mix
MERGE_GAP_S = 1.5  # bridge music dropouts shorter than this
MIN_TEMPO_SEGMENT_S = 15.0
_VIDEO_ID = re.compile(r"^([A-Za-z0-9_-]{11})_")

LIMITATIONS = [
    "SIDE (L-R) is a proxy for the music bed; mono or centre-panned music is invisible to it.",
    "bed_under_voice_db is corrected for the music's mono part using music-only moments; "
    "trust it only when bed_estimate_reliable is true. side_gap_db is the raw MID-SIDE gap.",
    "Stereo film audio and SFX in SIDE read as music.",
    "Track changes inside one continuous music segment are not detected.",
    "ducking_db compares music-only stretches (intros, outros, non-narrated beats) with music under "
    "the voice. It shows the bed being louder when nobody talks; it doesn't prove fast sidechain "
    "ducking on every pause inside a sentence.",
]


def decode_stereo(path: Path, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Decode audio to float32 stereo samples shaped (n, 2) via ffmpeg."""
    cmd = [
        "ffmpeg", "-v", "error", "-i", str(path), "-vn",
        "-ac", "2", "-ar", str(sample_rate), "-f", "s16le", "-acodec", "pcm_s16le", "-",
    ]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    data = np.frombuffer(raw, dtype=np.int16)
    return (data[: len(data) - len(data) % 2].reshape(-1, 2).astype(np.float32)) / 32768.0


def _frame_db(signal: np.ndarray, frame: int) -> np.ndarray:
    n = len(signal) // frame
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    frames = signal[: n * frame].reshape(n, frame)
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1))
    return (20 * np.log10(rms + 1e-9)).astype(np.float32)


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """[start, end) index runs where mask is True."""
    runs, start = [], None
    for i, v in enumerate(mask):
        if v and start is None:
            start = i
        elif not v and start is not None:
            runs.append((start, i))
            start = None
    if start is not None:
        runs.append((start, len(mask)))
    return runs


def _merge_runs(runs: list[tuple[int, int]], max_gap: int) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for s, e in runs:
        if merged and s - merged[-1][1] <= max_gap:
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    return merged


def estimate_tempo(side: np.ndarray, sample_rate: int = SAMPLE_RATE) -> dict[str, float] | None:
    """Rough BPM from the autocorrelation of the SIDE onset envelope (60-180 BPM, biased to ~120)."""
    sq = np.concatenate([[0.0], np.cumsum(side.astype(np.float64) ** 2)])
    starts = np.arange(0, len(side) - TEMPO_FRAME, TEMPO_HOP)
    if len(starts) < 256:
        return None
    energy = (sq[starts + TEMPO_FRAME] - sq[starts]) / TEMPO_FRAME
    env = 10 * np.log10(energy + 1e-12)
    onset = np.maximum(0.0, np.diff(env))
    onset -= onset.mean()
    if not np.any(onset):
        return None
    n = len(onset)
    spectrum = np.fft.rfft(onset, 2 * n)
    ac = np.fft.irfft(spectrum * np.conj(spectrum))[:n]
    ac = np.convolve(ac, np.ones(5) / 5, mode="same")  # spread peaks that fall between lags
    frame_s = TEMPO_HOP / sample_rate
    lags = np.arange(n)
    with np.errstate(divide="ignore"):
        bpm = np.where(lags > 0, 60.0 / (lags * frame_s), 0.0)
    valid = (bpm >= 60) & (bpm <= 180)
    if not np.any(valid):
        return None
    weight = np.exp(-0.5 * (np.log2(np.where(valid, bpm, 120) / 120.0)) ** 2)
    score = np.where(valid, ac * weight, -np.inf)
    best = int(np.argmax(score))
    region = ac[valid]
    spread = float(region.std()) or 1.0
    return {
        "bpm": round(float(bpm[best]), 1),
        "confidence": round(float((ac[best] - np.median(region)) / spread), 2),
    }


def analyze_stereo(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> dict[str, Any]:
    """Core analysis on float stereo samples shaped (n, 2)."""
    left, right = samples[:, 0], samples[:, 1]
    mid, side = (left + right) / 2.0, (left - right) / 2.0
    frame = max(1, int(WINDOW_S * sample_rate))
    mid_db, side_db = _frame_db(mid, frame), _frame_db(side, frame)
    duration = len(samples) / sample_rate

    overall_mid = 10 * np.log10(np.mean(mid.astype(np.float64) ** 2) + 1e-18)
    overall_side = 10 * np.log10(np.mean(side.astype(np.float64) ** 2) + 1e-18)
    width_db = float(overall_side - overall_mid)
    result: dict[str, Any] = {
        "duration_s": round(duration, 2),
        "stereo_width_db": round(width_db, 1),
        "mono_mix": bool(width_db < MONO_SIDE_DB),
        "limitations": LIMITATIONS,
    }
    if result["mono_mix"] or len(mid_db) == 0:
        result["note"] = "Mono or near-mono mix: the music bed can't be separated from the voice."
        return result

    loud_ref = float(np.percentile(mid_db, 95))
    music = side_db > loud_ref - MUSIC_RANGE_DB
    gap = mid_db - side_db
    active = mid_db > loud_ref - 35.0  # not near-silent

    # Most beds are partly mono, so music also sits in MID. Learn this mix's music MID/SIDE gap
    # from the quietest-MID music moments (music without voice), then call a window "voice"
    # only when MID rises clearly above what the music alone would put there.
    music_gap = float(np.percentile(gap[music], 5)) if music.sum() >= 20 else None
    voice_threshold = VOICE_GAP_DB if music_gap is None else music_gap + VOICE_GAP_DB
    voice = active & (gap > voice_threshold)

    windows_per_s = 1.0 / WINDOW_S
    segments = _merge_runs(_runs(music), int(MERGE_GAP_S * windows_per_s))
    segments = [(s, e) for s, e in segments if (e - s) / windows_per_s >= 1.0]
    seg_lengths = [(e - s) / windows_per_s for s, e in segments]

    both = voice & music
    music_only = music & ~voice
    side_gap = float(np.median(gap[both])) if both.any() else None
    bed_gap = None
    if both.any():
        g = 0.0 if music_gap is None else music_gap
        mid_pow = 10 ** (mid_db[both].astype(np.float64) / 10)
        music_mid_pow = 10 ** ((side_db[both].astype(np.float64) + g) / 10)
        bed_pow = 10 ** (side_db[both].astype(np.float64) / 10) + music_mid_pow
        voice_pow = mid_pow - music_mid_pow
        ok = voice_pow > 0
        if ok.any():
            bed_gap = float(np.median(10 * np.log10(voice_pow[ok] / bed_pow[ok])))
    ducking = (
        float(np.median(side_db[music_only]) - np.median(side_db[both]))
        if both.any() and music_only.any()
        else None
    )

    tempos = []
    for s, e in segments:
        if (e - s) / windows_per_s >= MIN_TEMPO_SEGMENT_S:
            t = estimate_tempo(side[s * frame : e * frame], sample_rate)
            if t:
                tempos.append({"start_s": round(s / windows_per_s, 1), **t})

    result.update(
        {
            "voice_share": round(float(voice.mean()), 3),
            "music_share": round(float(music.mean()), 3),
            "voice_with_music_share": round(float(both.sum() / voice.sum()), 3) if voice.any() else None,
            "bed_under_voice_db": None if bed_gap is None else round(bed_gap, 1),
            "side_gap_db": None if side_gap is None else round(side_gap, 1),
            "music_mid_side_gap_db": None if music_gap is None else round(music_gap, 1),
            "music_only_share": round(float(music_only.mean()), 3),
            "bed_estimate_reliable": bool(music_gap is not None and music_only.mean() >= 0.05),
            "ducking_db": None if ducking is None else round(ducking, 1),
            "music_segments": len(segments),
            "music_segment_s": {
                "median": round(statistics.median(seg_lengths), 1) if seg_lengths else None,
                "max": round(max(seg_lengths), 1) if seg_lengths else None,
            },
            "music_starts_s": [round(s / windows_per_s, 1) for s, _ in segments][:50],
            "music_stops_s": [round(e / windows_per_s, 1) for _, e in segments][:50],
            "tempo_bpm_median": round(statistics.median(t["bpm"] for t in tempos), 1) if tempos else None,
            "tempo_by_segment": tempos[:20],
            "levels_1s": {  # compact curves for plotting / eyeballing
                "mid_db": [round(float(v), 1) for v in _downsample(mid_db, int(windows_per_s))],
                "side_db": [round(float(v), 1) for v in _downsample(side_db, int(windows_per_s))],
            },
        }
    )
    return result


def _downsample(values: np.ndarray, factor: int) -> np.ndarray:
    n = len(values) // factor
    if n == 0:
        return values
    return values[: n * factor].reshape(n, factor).mean(axis=1)


def render_plot(result: dict[str, Any], out_png: Path, width: int = 1200, height: int = 300) -> None:
    """MID (voice, white) and SIDE (music proxy, orange) level curves at 1 s resolution."""
    from PIL import Image, ImageDraw

    levels = result.get("levels_1s")
    if not levels or not levels["mid_db"]:
        return
    img = Image.new("RGB", (width, height), (16, 16, 16))
    draw = ImageDraw.Draw(img)
    lo, hi = -70.0, 0.0

    def y(db: float) -> float:
        return height - 20 - (min(max(db, lo), hi) - lo) / (hi - lo) * (height - 40)

    for db in (-60, -40, -20):
        draw.line([(0, y(db)), (width, y(db))], fill=(50, 50, 50))
        draw.text((4, y(db) - 12), f"{db} dB", fill=(120, 120, 120))
    for key, color in (("side_db", (217, 138, 43)), ("mid_db", (235, 235, 235))):
        vals = levels[key]
        step = width / max(1, len(vals) - 1)
        draw.line([(i * step, y(v)) for i, v in enumerate(vals)], fill=color, width=1)
    draw.text((width - 330, 6), "white = MID (voice)   orange = SIDE (music proxy)", fill=(200, 200, 200))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png)


def analyze_file(path: Path) -> dict[str, Any]:
    return {"file": str(path), **analyze_stereo(decode_stereo(path))}


def _video_id(path: Path) -> str:
    m = _VIDEO_ID.match(path.stem)
    return m.group(1) if m else path.stem


def _median(values: list[float | None]) -> float | None:
    vals = [v for v in values if v is not None]
    return round(statistics.median(vals), 2) if vals else None


def build_summary_markdown(folder: Path, results: dict[str, dict[str, Any]]) -> str:
    rows = list(results.items())
    keys = ("voice_share", "music_share", "bed_under_voice_db", "side_gap_db", "stereo_width_db", "ducking_db",
            "music_segments", "tempo_bpm_median")
    lines = [
        f"# Audio / BGM Analysis: {folder.name}",
        "",
        "Mid/side method: MID = voice, SIDE = stereo music bed. See `limitations` in each JSON.",
        "",
        "| Video | Mono? | Voice | Music | Bed under voice (dB) | Bed estimate reliable | Raw MID-SIDE gap (dB) | Ducking (dB) | Music segments | Median segment (s) | Tempo (BPM) |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for vid, r in rows:
        if r.get("mono_mix"):
            lines.append(f"| {vid} | yes | | | | | | | | | |")
            continue
        lines.append(
            f"| {vid} | no | {r['voice_share']:.0%} | {r['music_share']:.0%} | {r['bed_under_voice_db']} | "
            f"{'yes' if r['bed_estimate_reliable'] else 'no'} | {r['side_gap_db']} | {r['ducking_db']} | {r['music_segments']} | {r['music_segment_s']['median']} | {r['tempo_bpm_median']} |"
        )
    stereo = [r for _, r in rows if not r.get("mono_mix")]
    lines += ["", "## Medians (stereo mixes only)", ""]
    for key in keys:
        lines.append(f"- {key}: {_median([r.get(key) for r in stereo])}")
    lines += ["", f"Mono mixes skipped: {len(rows) - len(stereo)} of {len(rows)}", ""]
    return "\n".join(lines)


def analyze_folder(folder: Path, plot: bool = True) -> dict[str, dict[str, Any]]:
    videos = sorted((folder / "videos").glob("*.mp4")) or sorted(folder.glob("*.mp4"))
    if not videos:
        raise FileNotFoundError(f"no .mp4 files in {folder}/videos or {folder}")
    results: dict[str, dict[str, Any]] = {}
    for i, video in enumerate(videos, start=1):
        vid = _video_id(video)
        print(f"[{i}/{len(videos)}] {video.name}", flush=True)
        result = analyze_file(video)
        out_dir = folder / "analysis" / vid
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "audio_bgm.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        if plot:
            render_plot(result, out_dir / "audio_bgm.png")
        results[vid] = result
    (folder / "audio_bgm_summary.md").write_text(build_summary_markdown(folder, results), encoding="utf-8")
    print(f"[DONE] {len(results)} videos -> {folder / 'audio_bgm_summary.md'}", flush=True)
    return results


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Measure a narrated video's music bed with a mid/side split.")
    parser.add_argument("path", type=Path, help="A video file, or a research folder containing videos/*.mp4")
    parser.add_argument("--out", type=Path, default=None, help="JSON output for single-file mode (default: print)")
    parser.add_argument("--no-plot", action="store_true", help="Skip the PNG level plot")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.path.is_dir():
        analyze_folder(args.path, plot=not args.no_plot)
        return 0
    result = analyze_file(args.path)
    text = json.dumps(result, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        if not args.no_plot:
            render_plot(result, args.out.with_suffix(".png"))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
