#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PY:-python3}"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

SRC="$TMP/studio_project"
WORK="$TMP/work"
OUT="$TMP/deliverables"
mkdir -p \
  "$SRC/Meshes" \
  "$SRC/Textures" \
  "$SRC/UI" \
  "$SRC/Screenshots" \
  "$SRC/Movies" \
  "$SRC/AssetStore/BoughtPack" \
  "$SRC/HR"

echo "==> Creating synthetic studio project + redline traps in $SRC"
"$PY" - << EOF
import math, os
from pathlib import Path
from PIL import Image, ImageDraw

src = Path("$SRC")

# 1. Synthetic 3D OBJ: Stylized Paladin Shield / Crystal Obelisk (clean non-trivial mesh!)
def write_crystal_obj(path: Path):
    verts = []
    faces = []
    # Octagonal stepped tower / sentinel bust
    rings = [
        (0.0, 0.0, 0.0),   # bottom tip (idx 1)
    ]
    verts.append((0.0, 0.0, 0.0))
    levels = [(0.3, 0.85), (1.0, 1.05), (1.8, 0.72), (2.5, 0.95), (3.1, 0.45)]
    nseg = 12
    for y, rad in levels:
        for i in range(nseg):
            a = 2 * math.pi * i / nseg
            r = rad * (1.0 + 0.12 * math.cos(4 * a))
            verts.append((r * math.cos(a), y, r * math.sin(a)))
    verts.append((0.0, 3.6, 0.0))  # top apex
    top_idx = len(verts)

    # Bottom cap
    for i in range(nseg):
        faces.append((1, 2 + (i + 1) % nseg, 2 + i))
    # Side rings
    for lv in range(len(levels) - 1):
        b0 = 2 + lv * nseg
        b1 = 2 + (lv + 1) * nseg
        for i in range(nseg):
            ni = (i + 1) % nseg
            faces.append((b0 + i, b0 + ni, b1 + ni, b1 + i))
    # Top cap
    last_b = 2 + (len(levels) - 1) * nseg
    for i in range(nseg):
        faces.append((last_b + i, last_b + (i + 1) % nseg, top_idx))

    lines = ["# Synthetic Sentinel Crystal Mesh"]
    for v in verts:
        lines.append(f"v {v[0]:.4f} {v[1]:.4f} {v[2]:.4f}")
    for f in faces:
        lines.append("f " + " ".join(str(x) for x in f))
    path.write_text("\n".join(lines) + "\n")

write_crystal_obj(src / "Meshes" / "Sentinel_Guardian.obj")
write_crystal_obj(src / "Meshes" / "Tower_Obelisk.obj")

# 2. Synthetic 2D 512x512 stone tile texture
tex = Image.new("RGB", (512, 512), (52, 60, 68))
dr = ImageDraw.Draw(tex)
for row in range(0, 512, 64):
    off = 32 if (row // 64) % 2 else 0
    for col in range(-32, 512, 64):
        dr.rectangle((col + off + 3, row + 3, col + off + 61, row + 61), fill=(76, 84, 92), outline=(34, 42, 48), width=3)
tex.save(src / "Textures" / "T_StoneCourtyard_Diffuse.png")

# 3. Synthetic transparent UI diamond frame
ui = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
dr = ImageDraw.Draw(ui)
dr.polygon([(128, 16), (240, 128), (128, 240), (16, 128)], fill=(38, 62, 108, 220), outline=(224, 139, 32, 255))
dr.polygon([(128, 46), (210, 128), (128, 210), (46, 128)], fill=(20, 34, 62, 240), outline=(240, 244, 250, 255))
ui.save(src / "UI" / "UI_AbilityDiamond_Frame.png")

# 4. Synthetic 16:9 hero gameplay screenshot
hero = Image.new("RGB", (1280, 720), (26, 38, 54))
dr = ImageDraw.Draw(hero)
for y in range(0, 720, 48):
    dr.line([(0, y), (1280, y)], fill=(36, 52, 72), width=2)
for x in range(0, 1280, 48):
    dr.line([(x, 0), (x, 720)], fill=(36, 52, 72), width=2)
dr.ellipse((520, 220, 760, 460), fill=(48, 72, 98), outline=(224, 139, 32), width=4)
hero.save(src / "Screenshots" / "Hero_Courtyard_Combat.png")

# 5. Redline traps that MUST be skipped or flagged:
#    - Bought AssetStore pack (must be skipped in discover.py!)
Image.new("RGB", (256, 256), (200, 0, 0)).save(src / "AssetStore" / "BoughtPack" / "VendorTree.png")
#    - Sensitive HR folder (must be skipped in discover.py!)
(src / "HR" / "StaffPayroll.csv").write_text("name,salary\nSecretStaffMember,100000\n")
#    - Studio logo file (must be flagged & excluded from draft deck!)
Image.new("RGB", (256, 256), (0, 0, 0)).save(src / "UI" / "SecretStudio_Logo.png")
EOF

cat << 'EOF' > "$TMP/deny.txt"
SecretStudio
SecretStaffMember
VendorTree
EOF

echo "==> Step 1: discover.py"
"$PY" "$ROOT/scripts/discover.py" "$SRC" --out "$WORK" --game sentinel-arena

# Verify traps skipped
if grep -q "VendorTree" "$WORK/file-index.csv"; then
  echo "FAIL: AssetStore trap leaked into file-index.csv"; exit 1
fi
if grep -q "StaffPayroll" "$WORK/file-index.csv"; then
  echo "FAIL: HR trap leaked into file-index.csv"; exit 1
fi

echo "==> Step 2: extract_assets.py"
"$PY" "$ROOT/scripts/extract_assets.py" --work "$WORK" --title "Sentinel Arena"

test -f "$WORK/candidates.csv"
test -f "$WORK/deck.draft.json"
ls "$WORK/review/"*.jpg >/dev/null

# Populate picks.csv from non-flagged candidates (simulating human sign-off)
"$PY" - << EOF
import csv
from pathlib import Path
cands = list(csv.DictReader(open("$WORK/candidates.csv")))
with open("$WORK/picks.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["candidate_id","family","short_name","title","caption","series","series_order","cut_start","cut_end","drop_audio","notes"])
    for c in cands:
        if "studio_or_logo_likely" in (c.get("flags") or ""):
            continue
        stem = Path(c["rel_path"]).stem
        w.writerow([c["candidate_id"], c["family"], stem, stem.replace("_", " "), c["why_it_fits"], "", "", "", "", "", ""])
EOF

echo "==> Step 3a: build_deck.py"
mkdir -p "$OUT"
"$PY" "$ROOT/scripts/build_deck.py" "$WORK/deck.draft.json" --out "$OUT/sentinel-arena-2d-3d-asset-examples.pdf"

echo "==> Step 3b: build_kit.py"
"$PY" "$ROOT/scripts/build_kit.py" --work "$WORK" --out "$OUT/sentinel-arena-visuals"

echo "==> Step 4: verify_output.py"
"$PY" "$ROOT/scripts/verify_output.py" \
  --pdf "$OUT/sentinel-arena-2d-3d-asset-examples.pdf" \
  --kit "$OUT/sentinel-arena-visuals" \
  --deny-file "$TMP/deny.txt" \
  --report "$OUT/RUN-REPORT.md"

cat "$OUT/RUN-REPORT.md"
echo "==> ALL SELFTESTS PASSED!"
