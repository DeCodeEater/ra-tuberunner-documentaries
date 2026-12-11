# Cutting Craft That Holds in Every Format

Format-specific style (rhythm, transitions, captions, mix) lives in the niche playbooks and the channel's brand files. The cutting numbers live in [policies/copyright-core.md](../../../../policies/copyright-core.md). This file holds only what applies everywhere.

## Picture

- **Every clip shows its line.** The named character, place or action is on screen while the line is said, never a shot picked by film position alone.
- **No same-shot rewinds:** never break up a long clip by playing its later half first and then jumping back to the earlier half. The copyright rules allow it, but the viewer sees the same shot twice. Instead, trim the clip below 2 s and let neighbours absorb the spare time, use two forward pieces far enough apart in the source, or cut to a different shot. The checkers warn with `REWIND?` (`same_shot_rewinds` in `check.py`). Pass `--cuts` with the film's shot-cut list to drop pairs in different shots; detected cut lists miss some cuts, so confirm each warning by eye.
- **The steps of one action stay in order.** Don't reorder travel, arrivals, multi-step action or cause → effect to satisfy a cutting rule. Cut in a matching shot from elsewhere in the source, or drop a beat.
- **After moving any clip within its shot, check the beat is still in frame.** A shift of a fraction of a second can lose the launch, the leap or the punch the line names.

## Narration

- **Measure, never stretch.** Run `tts.py` to measure each line's real length, then tighten the copy or extend the shots. Never speed up or time-compress the voice.
- **Fish whole-article synthesis** (`--whole-article`) keeps the tone consistent across sentences. Put phonetic spellings for years, decimals and tricky words in `spoken_text`, and keep `text` clean.
- **Instrumental beds only** under narration: no lyrics competing with the voice.

## Final check

A passing checker only proves the rules and the file are sound. Before upload, the other agent watches a light proxy of the export for the hook, framing, labels and the ending (AGENTS.md, cross-check).
