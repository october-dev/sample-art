---
name: sample-art
description: Turn a game studio's local art folders, engine repositories (Unreal Engine .uasset/.umap, Unity, Godot), 3D models (.obj/.stl/.ply), 2D exports (PNG/JPG/TGA/PSD/Figma), or sample zip archives into a polished 16:9 2D x 3D Asset Showcase PDF and an optional metadata-stripped DataGame visual sample kit (visuals.csv, inventory.csv, layer READMEs, RUN-REPORT.md). Companion Stage-2 skill to measure-art (which counts only without opening art). Runs locally with zero network calls, read-only on sources, studio-owned assets only, human contact-sheet approval gates, metadata stripping, and automated redline verification. Use when a studio is ready to share visual examples, build a 2D/3D art showcase PDF, or package visual sample layers for an AI lab or data buyer.
---

# sample-art

Builds a polished **16:9 `2D × 3D` Asset Showcase PDF** (and optional metadata-stripped visual sample kit) **on the studio's own machine**. Companion Stage-2 skill to [measure-art](https://github.com/october-dev/measure-art): run `measure-art` first when you only want counts without touching images; run `sample-art` once you are ready to show real visual craft under NDA.

`<skill-dir>` below is the folder holding this `SKILL.md`.

## Requirements

- Python 3.9+ with `Pillow` and `numpy` (`pip install pillow numpy`)
- A Chromium-based browser (Chrome, Brave, Chromium, or Edge) for headless 16:9 PDF printing
- Recommended: `ffmpeg` / `ffprobe` (for gameplay video stills & cuts), `exiftool` (for stripping hidden EXIF/XMP/PDF metadata), and `poppler` (`pdfinfo`, `pdftotext`, `pdftoppm`) for verification

## Hard rules

1. **Sources are READ-ONLY.** Never write, move, rename, or delete inside source folders or archives. Put `--out` / `--work` completely outside the sources.
2. **Zero network calls.** Everything runs locally offline. Never download cloud-only placeholders (OneDrive/Dropbox/iCloud dataless files are skipped and counted).
3. **Skip non-art & bought packs.** Never open mail, chat, HR, finance, or contract folders. Never include Asset Store / Fab / Marketplace / Megascans / StarterContent / Plugins / ThirdParty / stock packs. If origin is unclear, flag the candidate and let the human decide.
4. **No studio logo, partner logo, staff name, or player name.** Exclude splash/ident videos and signed concept sheets. Game logos/crests are allowed; studio and publisher logos are not. Never write a person's name, studio name, or partner name in filenames, slide titles, captions, footers, or READMEs.
5. **No invented numbers or facts.** Every file count, vertex/triangle count, texture resolution, and video duration must come directly from measured script output (or an attached `measure-art` `measure.json`).
6. **STOP at both human approval gates.** Do not skip human review of exclusions or visual picks.

## Workflow

### Part 1 — Discover & inventory (opens no pixels)

Ask the human for:
- Read-only source folders or `.zip` archives (engine repo, art exports, Figma PNGs, gameplay recordings)
- Game title & lowercase slug (`--game`)
- Excluded folders / project names (Exhibit A, work-for-hire, partner projects) -> `--exclude-file`
- Local deny list of studio name, staff names, logins, and partner names (`deny.txt`, one per line — stays local, never shared)
- Optional `measure-art` `measure.json` path (for verified full-project totals)

Run Part 1:
```bash
python3 <skill-dir>/scripts/discover.py <source1> [<source2> ...] \
  --out ./sample-work \
  --game my-game \
  --exclude-file ./excludes.txt \
  [--measure-json ./measure-out/art/measure.json]
```

Print the family counts, top folders, skipped counts, and flagged count.

**STOP 1.** Confirm with the human that the folder scope, exclusions, and `deny.txt` are accurate before extracting any images or 3D meshes.

---

### Part 2 — Extract previews, render 3D meshes, build contact sheets

```bash
python3 <skill-dir>/scripts/extract_assets.py \
  --work ./sample-work \
  --title "My Game" \
  --max-per-family 16
```

What this automatically handles:
- **Unreal Engine `.uasset`:** extracts full-resolution compressed `UTexture2D` PNGs (clean transparency), decodes `FMeshDescription` 3D StaticMesh geometry into studio-lit clay sculpts + amber topology wireframes + dual-angle turnarounds (with exact vertex & triangle counts), and extracts embedded UE editor viewport previews (Blueprints, materials, UI shaders, sequences).
- **3D interchange (`.obj`, `.stl`, `.ply`):** renders studio-lit clay sculpts, amber wireframes, and turnarounds via `scripts/render_3d.py`.
- **2D images (`.png`, `.jpg`, `.webp`, `.tga`, `.tif`, `.psd`, `.ico`):** normalizes 16-bit heightmaps cleanly and keeps alpha transparency.
- **Videos (`.mp4`, `.mov`, `.webm`, `.mkv`):** probes duration/resolution/audio via `ffprobe` and extracts representative still frames via `ffmpeg`.

Outputs in `./sample-work/`:
- `review/<game>_<family>.jpg` — numbered contact sheets for visual inspection
- `candidates.csv` — measured resolution, triangle counts, durations, and flags
- `picks.csv` — blank pick sheet for the human to fill (if also building a visual kit)
- `deck.draft.json` — starter 16:9 storyboard JSON

Check 3D render angles visually (if a mesh's front faces the wrong axis, re-render that mesh with `scripts/render_3d.py <mesh> --out ... --wire ... --yaw <deg> --pitch -14`).

**STOP 2.** Human inspects `review/*.jpg`, removes anything with studio/publisher logos, signatures, player names, or third-party assets, and approves the selected assets (and `picks.csv` if delivering a visual kit).

---

### Part 3 — Curate `deck.json` & build the 16:9 Showcase PDF (+ optional visual kit)

Refine `./sample-work/deck.draft.json` into `./sample-work/deck.json` (see `<skill-dir>/templates/deck.example.json` for schema). Aim for **10 to 16 tight, visual-first slides** that tell a concrete pipeline story:
1. **Slide 1 (`cover`)**: Deep navy left panel (`2D × 3D`, eyebrow, amber rule, subtitle, optional game crest + measured totals) + right 50/50 collage (hero gameplay/environment top, flagship 3D sculpt bottom).
2. **Slide 2 (`overview`)**: Warm cream `#F6F2EA` background with 3 numbered white cards (`01`, `02`, `03`) explaining the studio's 2D/3D pipelines with measured counts.
3. **Section dividers (`section`)**: Left third navy title + right two-thirds full-bleed turnaround, lit arena, or UI screen.
4. **Pipeline slides (`pipeline`)**: 2, 3, 4, or 6 framed dark panels connected by amber `→` arrows (or vertical `|` dividers via `"divider_before": true` for paired before/after chains!). Use `"grid": [...]` for clean 2×2 or 3×3 plates (textures, shader spheres, props, input glyphs) and `"vsplit": [top, bot]` for uncropped dual stacks. Never upscale small thumbnails full-bleed; frame them neatly inside cards or 2×2 grids.
5. **Final slide**: Include a `"data_card"` summarizing verified inventory counts alongside real VFX/gameplay stills.

Build the PDF:
```bash
python3 <skill-dir>/scripts/build_deck.py ./sample-work/deck.json \
  --out ./deliverables/<game>-2d-3d-asset-examples.pdf
```

*(Optional)* Build the companion metadata-stripped visual kit (`00_hero/`, `03_game_assets/`, `14_gameplay_video_archive/` + `visuals.csv`, `inventory.csv`, `page-text.md`, layer READMEs):
```bash
python3 <skill-dir>/scripts/build_kit.py \
  --work ./sample-work \
  --out ./deliverables/<game>-visuals
```

---

### Part 4 — Verify redlines & inspect every PDF page

Run automated 6-point verification:
```bash
python3 <skill-dir>/scripts/verify_output.py \
  --pdf ./deliverables/<game>-2d-3d-asset-examples.pdf \
  [--kit ./deliverables/<game>-visuals] \
  --deny-file ./deny.txt \
  --report ./deliverables/RUN-REPORT.md
```

Render every page of the final PDF to PNG and visually inspect every single slide for cropped heads/weapons, overflowed text, seams, or stray debug/studio watermarks:
```bash
pdftoppm -png -r 120 ./deliverables/<game>-2d-3d-asset-examples.pdf ./sample-work/pdf_pages/page
```

Fix any visual blemishes, rebuild, and re-run `verify_output.py` until all 6 checks report **PASS**.

## What to share (and what stays local)

- **Share with buyer/partner (after human final sign-off):** `<game>-2d-3d-asset-examples.pdf`, `RUN-REPORT.md`, and (if built) `<game>-visuals/` with `approved=yes` filled in `visuals.csv`.
- **Keep local (never send):** `file-index.csv`, `candidates.csv`, `review/`, `extracted_previews/`, `deny.txt`, and `excludes.txt`.
