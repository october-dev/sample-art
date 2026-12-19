# sample-art

An agent skill for Claude Code, Codex, Grok, Hermes, Antigravity, and other coding agents that turns a game studio's local art folders, engine repositories (Unreal Engine, Unity, Godot), 3D models, UI assets, or sample zip archives into a polished **16:9 `2D × 3D` Asset Showcase PDF** — plus an optional metadata-stripped visual sample kit — **entirely on your own machine**.

Companion Stage-2 skill to the October measurement suite: [measure-art](https://github.com/october-dev/measure-art) · [measure-code](https://github.com/october-dev/measure-code) · [measure-data](https://github.com/october-dev/measure-data) · [measure-disk](https://github.com/october-dev/measure-disk) · [measure-studio](https://github.com/october-dev/measure-studio) · **sample-art**

> **Why separate from `measure-art`?**
> `measure-art` is strictly pre-NDA and counts-only (zero pixels read, zero file names emitted, stdlib-only). `sample-art` runs at Stage 2 once a studio wants to share visual proof of craft under NDA — with explicit human approval gates, metadata stripping, and automated redline checks.

## What it produces

1. **A 16:9 `2D × 3D` Asset Showcase PDF (`960 × 540 pt`)**
   - Dark-navy (`#141D33`) & warm-cream (`#F6F2EA`) editorial slide design with amber (`#E08B20`) pipeline arrows (`→`) and vertical pair dividers (`|`)
   - Cover collage, 3-pillar overview card, section dividers, multi-stage pipeline slides (2, 3, 4, or 6 panels), 2×2 / 3×3 curated plates, and measured inventory cards
   - Automatic studio-lit **3D clay sculpts, amber topology wireframes, and front+side turnarounds** rendered directly from native UE 4/5 `.uasset` StaticMeshes (`FMeshDescription`), `.obj`, `.stl`, and `.ply` files — no Blender or Unreal Editor required
   - Automatic full-resolution **`UTexture2D` decoding** from UE `.uasset` compressed chunks (clean alpha masks, 1K/2K diffuse/RMO/16-bit heightmaps) alongside UE editor viewport previews and gameplay video stills
2. **Optional DataGame Visual Sample Kit**
   - Standardized layer folders (`00_hero/`, `03_game_assets/`, `14_gameplay_video_archive/` + `posters/`), `visuals.csv` with SHA-256 hashes, `inventory.csv`, `page-text.md`, layer READMEs, and `RUN-REPORT.md`
   - All images, videos, and PDFs stripped of EXIF/XMP/Author/Creator metadata

## Install

Requires Python 3.9+, `Pillow`, `numpy`, and a Chromium-based browser (Chrome, Brave, Chromium, or Edge) for headless PDF rendering. Optional recommended CLI tools: `ffmpeg`/`ffprobe`, `exiftool`, and `poppler` (`pdfinfo`, `pdftotext`, `pdftoppm`).

```bash
pip install pillow numpy
```

- **Claude Code:**
  ```bash
  git clone https://github.com/october-dev/sample-art ~/.claude/skills/sample-art
  ```
- **Codex:**
  ```bash
  git clone https://github.com/october-dev/sample-art ~/.codex/skills/sample-art
  ```
- **Antigravity, Grok, Hermes, and other agents:** clone anywhere and tell the agent: *"Read `<path>/SKILL.md` and follow it."*

## Use

In your coding agent:

> Use sample-art on ~/Projects/MyGame (or ~/samples/my-game-15pct.zip) to build a 2D × 3D asset showcase PDF. Exclude AssetStore and PartnerCo; keep our studio and staff names in ./deny.txt.

Or run the pipeline directly:

```bash
SKILL=~/.claude/skills/sample-art

# 1. Read-only discovery & inventory (opens no pixels)
python3 $SKILL/scripts/discover.py ~/Projects/MyGame \
  --out ./sample-work --game my-game

# 2. Extract visuals, render 3D meshes, build numbered contact sheets + draft storyboard
python3 $SKILL/scripts/extract_assets.py \
  --work ./sample-work --title "My Game"

# --- STOP: Human inspects sample-work/review/*.jpg & curates deck.json / picks.csv ---

# 3a. Build the 16:9 Showcase PDF
python3 $SKILL/scripts/build_deck.py ./sample-work/deck.json \
  --out ./deliverables/my-game-2d-3d-asset-examples.pdf

# 3b. (Optional) Build the metadata-stripped visual sample kit
python3 $SKILL/scripts/build_kit.py \
  --work ./sample-work --out ./deliverables/my-game-visuals

# 4. Run 6-point verification gate (hashes, zero denied names, zero metadata, 16:9 PDF)
python3 $SKILL/scripts/verify_output.py \
  --pdf ./deliverables/my-game-2d-3d-asset-examples.pdf \
  --kit ./deliverables/my-game-visuals \
  --deny-file ./deny.txt \
  --report ./deliverables/RUN-REPORT.md
```

## Supported formats

| Source | What `sample-art` extracts |
|---|---|
| **Unreal Engine `.uasset`** | Full-res compressed `UTexture2D` PNGs (with alpha), native `FMeshDescription` 3D meshes (rendered to clay + wireframe + turnaround with exact vert/tri counts), and embedded UE viewport PNG thumbnails |
| **3D Interchange (`.obj`, `.stl`, `.ply`)** | Studio 3-point clay sculpts, amber topology wireframes, dual-angle turnarounds, exact vert/tri counts |
| **2D Art & UI (`.png`, `.jpg`, `.webp`, `.tga`, `.tif`, `.psd`, `.ico`)** | Clean alpha preservation, 16-bit heightmap normalization, 2×2 / 3×3 contact and deck plates |
| **Video (`.mp4`, `.mov`, `.webm`, `.mkv`)** | `ffprobe` metadata + `ffmpeg` representative stills + metadata-stripped cuts (`≤ 80 MB`) + poster frames |

## Privacy & redlines

- **Read-only on sources.** Never modifies or moves anything in source folders or archives.
- **Zero network calls.** Runs completely offline. Cloud placeholders are skipped without downloading.
- **Automatic exclusions:** skips `AssetStore`, `ThirdParty`, `Plugins`, `Packages`, `Megascans`, `StarterContent`, `HR`, `Finance`, `Contracts`, `Mail`, and caches, plus any custom `--exclude-file`.
- **Two human `STOP` gates:** nothing is packaged or shared before a person inspects the numbered contact sheets and reviews the final PDF.
- **Automated 6-point verification (`verify_output.py`):** checks SHA-256 parity, scans PDF text (`pdftotext`) and all kit files against your local `deny.txt` (studio/staff/partner names), confirms hidden Author/Creator/Artist metadata is stripped, checks 16:9 PDF & size limits, checks README count parity, and lists all candidate flags.

## Test

```bash
bash tests/selftest.sh
```

Builds a synthetic studio project (3D `.obj` meshes, 2D PBR textures, transparent UI masks, gameplay frames, plus deliberate AssetStore / HR / studio-logo / staff-name redline traps), runs the entire 4-step pipeline end to end, and asserts that traps are excluded, the 16:9 `960 × 540 pt` PDF renders cleanly, zero banned terms or metadata leak, and all 6 verification checks PASS.

## License

MIT
