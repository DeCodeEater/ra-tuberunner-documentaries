# Copyright and Editorial Safety Rulebook (Documentary)

**Who reads this:** every AI agent and human working on a documentary video or script in this workspace.
**When:** read it in full at the start of every documentary project, then log each **Gate** checklist in the project's `EDIT_PLAN.md` (or `SCRIPT_NOTES.md` for script-only work) under `## Copyright Gate N` (`PASS`, `FAIL`, or `N/A (reason)`). Any `FAIL` blocks the next phase until fixed or explicitly accepted in writing by the user.

---

## 1. Core rules

1. **Public-domain / open-license archival photos only.** Source B-list photos from Wikimedia Commons, Library of Congress, national archives, or verified public-domain / open-license collections (minimum 800 px, target >= 1000 px). Zero watermarks (no Getty, Alamy, Shutterstock, AP/Reuters watermarked previews). Record every photo's source URL and license for the video's `-credits.txt` and description.
2. **Map attribution.** All maps built from `fetch_basemap.sh` / `make_map.py` use `historical-basemaps` by Andre Ourednik (`github.com/aourednik/historical-basemaps`) and must be credited in `-credits.txt` and the video description.
3. **AI-generated stills (C-list) boundaries.** Use AI stills only for atmosphere (empty streets, period rooms, generic silhouettes, objects, unsigned papers) when no real photo exists. **Never** generate a fake photo of a real identifiable person or fabricate photographic evidence of a real historical event. Disclose synthetic/altered media in YouTube Studio if any generated visual could appear realistic.
4. **No third-party video or music by default.** Dossier documentaries use procedural desk/paper/grain textures, synthesized SFX (`make_sfx_dossier.py`), archival stills, and SVG maps — never another YouTube channel's graphics, logos, or B-roll, and never unlicensed background music.
5. **If third-party moving video or audio clips are ever used:** [policies/copyright-core.md](../../policies/copyright-core.md) applies in full (no single uninterrupted source clip `>= 2.0 s`; `check.py` `copyright_cut_safety` must pass).
6. **Factual and YPP "Inauthentic content" hygiene.** Scripts must be original prose (never copied from Wikipedia or competitor transcripts), cite verifiable sources, explicitly state disputed or uncertain facts, treat victims respectfully with zero graphic gore, and rotate visual layouts via [_ledger.md](_ledger.md) so videos are never templated assembly-line repeats.

---

## 2. Phase gates

### Gate 0: Topic and ledger check (before research/scripting)
- [ ] **G0.1** Topic is checked against [_ledger.md](_ledger.md) to avoid repeating prior subjects.
- [ ] **G0.2** Core story relies on verifiable historical/public sources, maps, and archival stills rather than copyrighted third-party documentary footage.

### Gate 1: Script and fact integrity (Stage 2–4)
- [ ] **G1.1** `research.md` lists primary/reputable sources (encyclopaedias, museums, archives, university pages, major newspapers) with disputed points explicitly noted.
- [ ] **G1.2** Script is original narration — zero copied sentences from Wikipedia, articles, or competitor scripts.
- [ ] **G1.3** No graphic gore, sensationalized victim exploitation, or unverified claims stated as settled fact.
- [ ] **G1.4** Titles, descriptions, and tags contain no clickbait falsehoods or prohibited terms.

### Gate 2: Visual assets and composition (Stage 5–7)
- [ ] **G2.1** Every downloaded photo (`in/`) is watermark-free, >= 800 px on the long edge (target >= 1000 px), and its source/license is logged for `-credits.txt`.
- [ ] **G2.2** Every AI-generated asset is purely atmospheric/generic (never a faked real person or fabricated historical event photo).
- [ ] **G2.3** Layout plan rotates grammar/entrances/camera moves and introduces a new desk `--seed` compared to recent entries in [_ledger.md](_ledger.md).
- [ ] **G2.4** Any third-party moving clip (if used) obeys [policies/copyright-core.md](../../policies/copyright-core.md).

### Gate 3: Audio and loudness (Stage 7 mix)
- [ ] **G3.1** Narration is dry and clean; no unlicensed music is embedded in `mix.wav` (viewer adds licensed music separately using `voiceover-trimmed.mp3` if desired).
- [ ] **G3.2** All SFX come from `make_sfx_dossier.py` or verified royalty-free sources.
- [ ] **G3.3** `mix.wav` measures `-16` to `-18 LUFS` integrated with true peak `< -1 dBTP` via ffmpeg `loudnorm`.

### Gate 4: Post-render QC (before delivery)
- [ ] **G4.1** Contact sheet across the full final MP4 (`contact_sheets.py out.mp4 qa --fps 0.5`) visually inspected: zero watermarks, zero clipped labels, zero overlaps, no empty desk > 0.5 s, correct era map borders and highlighted nations.
- [ ] **G4.2** Output duration equals `voiceover-trimmed` duration + `1.0 s` tail; spot-check confirms visuals land on spoken word frames.
- [ ] **G4.3** Credits text (`<slug>-credits.txt`) includes every photo source/license and `historical-basemaps` attribution.

### Gate 5: Upload and Checks (before publishing)
- [ ] **G5.1** Upload the final export as **Private** first, wait for HD processing and YouTube Studio **Checks** to clear, and resolve any unexpected claim before making the video public.
- [ ] **G5.2** Mark YouTube Studio's altered/synthetic content disclosure if AI-generated atmospheric stills look photorealistic.
