# Copyright Core: Cutting Rules for Every Channel

**Who reads this:** every agent or editor cutting third-party footage or audio (film/TV clips, news or broadcast footage, other creators' video) for any channel in this workspace.
**What it is:** the cross-channel minimum. It covers how YouTube Content ID matches video and audio, and how we cut so that no match can form. Each channel's `COPYRIGHT_SAFETY.md` adds its own gates on top. A channel's rules may be stricter. A channel may relax only the *targets* in rules 3 and 4, and its `CHANNEL.md` must say so explicitly. Rules 1 and 5 apply everywhere. If two rules disagree, the stricter one wins.

## Cutting rules

These rules keep YouTube Content ID from matching either the video or the audio track:

1. **Hard ceiling (< 2 seconds continuous):** Never let any single uninterrupted source clip (video or original source audio) play for 2.0 seconds or longer. (Lowered from 5.0 s by user decision, 2026-12-05.) Cutting a shot into pieces doesn't reset the count: clips played in a row that move forward with less than 1.0 s of source between them count as one clip.
2. **No minimum forward skip** (user decision, 2026-12-11). There is no minimum distance between two clips from the same source beyond what rule 1 counts as one clip. Short skips can still be matched (seen once, in a 2026-12-04 claim on a recap channel), so the Private upload (rule 6) is what catches it. The number is kept so old logs still read.
3. **Recommended compilation setup (~1.5-second cuts):** Aim for a ~1.5 s median clip (~1.0s to 1.9s per clip) across the entire video so footage constantly advances and never lingers on one continuous source shot.
4. **Original dialogue (`orig`) clips:** Keep each original-audio clip strictly under 2.0 seconds (ideally 1.0-1.9s punchy lines; split longer exchanges into separate lines), trimmed cleanly at natural sentence or silence boundaries (never mid-word).
5. **Automated enforcement:** the tools in `.agents/skills/video-editor/scripts/` apply the same rules. `chatcut_check.py <projectId>` reads a ChatCut timeline, if a video is cut there. `check.py` (`copyright_cut_safety`) runs on a `timeline.json`. Each fails if any clip has source or timeline duration `>= 2.0s` (`clip_ge_2s`; the limit is `MAX_CLIP_S`) or if consecutive forward clips from the same source with `< 1.0s` gap total `>= 2.0s` (`contiguous_run_ge_2s`).
6. **Test the final cut before publishing:** run the checker that fits (`check.py` or `chatcut_check.py`) on the final cut, then upload the exact exported file as Private and wait for YouTube Studio's Checks to finish. Our checkers only see the timeline; Checks is the only real Content ID test, and the only test of anything done after export. `REWIND?` lines are warnings for possible same-shot repeats; they are editorial and don't fail the check.
