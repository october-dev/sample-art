#!/usr/bin/env python3
"""Part 3b: Build a metadata-stripped visual sample kit from human-approved picks.csv.

Reads work/candidates.csv, work/picks.csv, and work/inventory.csv and writes:
  <out>/<game>/PackA/00_hero/samples/
  <out>/<game>/PackA/03_game_assets/samples/ + README.md
  <out>/<game>/PackA/14_gameplay_video_archive/samples/ + posters/ + README.md
  <out>/visuals.csv
  <out>/inventory.csv
  <out>/page-text.md
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

FAMILY_TO_LAYER = {
    "hero": "00_hero",
    "page": "01_game_design",
    "doc": "02_art_worldbuilding",
    "characters": "03_game_assets",
    "world": "03_game_assets",
    "items": "03_game_assets",
    "progression": "03_game_assets",
    "ui": "03_game_assets",
    "motion": "03_game_assets",
    "concept": "03_game_assets",
    "screen": "03_game_assets",
    "textures": "03_game_assets",
    "materials": "03_game_assets",
    "meshes": "03_game_assets",
    "native": "03_game_assets",
    "raw": "14_gameplay_video_archive",
    "showcase": "14_gameplay_video_archive",
}

VIDEO_EXTS = {"mp4", "mov", "webm", "avi", "mkv"}


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:48] or "asset"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def save_clean_png(src: Path, dst: Path, max_side: int = 2048) -> tuple[int, int]:
    im = Image.open(src)
    if im.mode in ("I;16", "I"):
        arr = np.array(im, dtype=np.float32)
        arr = ((arr - arr.min()) / max(1.0, float(arr.max() - arr.min())) * 255.0).astype(np.uint8)
        im = Image.fromarray(arr, mode="L")
    elif im.mode not in ("RGB", "RGBA", "L"):
        im = im.convert("RGBA")
    w, h = im.size
    if max(w, h) > max_side:
        scale = max_side / max(w, h)
        im = im.resize((int(round(w * scale)), int(round(h * scale))), Image.Resampling.LANCZOS)
    im.save(dst, format="PNG", optimize=True)
    if shutil.which("exiftool"):
        subprocess.run(["exiftool", "-overwrite_original", "-all=", str(dst)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return im.size


def probe_video(path: Path) -> tuple[int, int, float, str, str]:
    raw = subprocess.check_output(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        text=True,
    )
    info = json.loads(raw)
    w = h = 0
    fps = ""
    has_audio = "no"
    for s in info.get("streams", []):
        if s.get("codec_type") == "video":
            w = int(s.get("width", 0))
            h = int(s.get("height", 0))
            fr = s.get("r_frame_rate", "0/1")
            if "/" in fr:
                a, b = fr.split("/")
                fps = f"{float(a)/max(1.0, float(b)):.2f}"
        elif s.get("codec_type") == "audio":
            has_audio = "yes"
    dur = round(float(info.get("format", {}).get("duration", 0.0)), 2)
    return w, h, dur, fps, has_audio


def cut_clean_video(src: Path, dst: Path, start: str, end: str, drop_audio: bool) -> None:
    cmd = ["ffmpeg", "-y"]
    if start:
        cmd += ["-ss", start]
    cmd += ["-i", str(src)]
    if end:
        cmd += ["-to", end]
    cmd += ["-map_metadata", "-1"]
    if drop_audio:
        cmd += ["-an", "-c:v", "copy", "-movflags", "+faststart", str(dst)]
    else:
        cmd += ["-c", "copy", "-movflags", "+faststart", str(dst)]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    need_reencode = res.returncode != 0 or not dst.exists() or dst.stat().st_size > 80 * 1024 * 1024 or src.suffix.lower() != ".mp4"
    if need_reencode:
        cmd2 = ["ffmpeg", "-y"]
        if start:
            cmd2 += ["-ss", start]
        cmd2 += ["-i", str(src)]
        if end:
            cmd2 += ["-to", end]
        cmd2 += ["-map_metadata", "-1", "-c:v", "libx264", "-crf", "20"]
        cmd2 += ["-an"] if drop_audio else ["-c:a", "aac", "-b:a", "160k"]
        cmd2 += ["-movflags", "+faststart", str(dst)]
        subprocess.run(cmd2, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main() -> int:
    ap = argparse.ArgumentParser(description="Part 3b: Assemble metadata-stripped DataGame visual kit.")
    ap.add_argument("--work", required=True, help="Work directory holding candidates.csv and picks.csv")
    ap.add_argument("--out", required=True, help="Output kit directory")
    ap.add_argument("--picks", help="Path to picks.csv (default: <work>/picks.csv)")
    args = ap.parse_args()

    work = Path(args.work).resolve()
    cpath = work / "candidates.csv"
    ppath = Path(args.picks).resolve() if args.picks else (work / "picks.csv")
    inv_src = work / "inventory.csv"

    if not cpath.exists() or not ppath.exists():
        print("ERROR: missing candidates.csv or picks.csv", file=sys.stderr)
        return 2

    cands = {str(r["candidate_id"]): r for r in csv.DictReader(cpath.open(encoding="utf-8"))}
    picks = [r for r in csv.DictReader(ppath.open(encoding="utf-8")) if (r.get("candidate_id") or "").strip()]
    if not picks:
        print("ERROR: picks.csv has no selected rows.", file=sys.stderr)
        return 2

    out_root = Path(args.out).resolve()
    if out_root.exists():
        shutil.rmtree(out_root)
    out_root.mkdir(parents=True, exist_ok=True)

    first_cand = cands.get(str(picks[0]["candidate_id"]))
    game = first_cand["game"] if first_cand else "game"
    prefix = slugify(game)[:12]
    pack = out_root / game / "PackA"

    fam_seq: collections.Counter = collections.Counter()
    visual_rows: list[dict] = []

    with tempfile.TemporaryDirectory(prefix="sample_kit_") as tmpd:
        tmp_root = Path(tmpd)
        zip_cache: dict[str, zipfile.ZipFile] = {}

        for p in picks:
            cid = str(p["candidate_id"]).strip()
            c = cands.get(cid)
            if not c:
                print(f"WARNING: unknown candidate_id {cid}, skipping", file=sys.stderr)
                continue
            fam = (p.get("family") or c["family"]).strip().lower()
            layer = FAMILY_TO_LAYER.get(fam, "03_game_assets")
            layer_dir = pack / layer / ("samples/media" if layer == "01_game_design" else "samples")
            layer_dir.mkdir(parents=True, exist_ok=True)

            fam_seq[fam] += 1
            num = f"{fam_seq[fam]:02d}"
            short = slugify(p.get("short_name") or Path(c["rel_path"]).stem)
            title = (p.get("title") or Path(c["rel_path"]).stem.replace("_", " ")).strip()
            caption = (p.get("caption") or c.get("why_it_fits") or title).strip()
            ext = Path(c["rel_path"]).suffix.lstrip(".").lower()

            if ext in VIDEO_EXTS and shutil.which("ffmpeg"):
                src_vid = Path(c["path"])
                if c.get("container"):
                    zf = zip_cache.setdefault(c["container"], zipfile.ZipFile(c["container"], "r"))
                    src_vid = tmp_root / f"v_{cid}.{ext}"
                    src_vid.write_bytes(zf.read(c["rel_path"]))
                dst = layer_dir / f"{prefix}_{fam}_{num}_{short}.mp4"
                drop_audio = (p.get("drop_audio") or "").strip().lower() in ("yes", "true", "1")
                cut_clean_video(src_vid, dst, (p.get("cut_start") or "").strip(), (p.get("cut_end") or "").strip(), drop_audio)
                w, h, dur, fps, has_audio = probe_video(dst)
                visual_rows.append({
                    "file": str(dst.relative_to(out_root)), "game": game, "layer": layer, "family": fam,
                    "title": title, "caption": caption, "series": p.get("series", ""), "series_order": p.get("series_order", ""),
                    "origin": "studio", "source": c["source"], "source_path": c["rel_path"],
                    "width": w, "height": h, "duration_s": dur, "fps": fps, "has_audio": has_audio,
                    "bytes": dst.stat().st_size, "sha256": sha256_file(dst), "flag": c.get("flags", ""), "approved": "",
                })
                if layer == "14_gameplay_video_archive" and c.get("preview_path") and Path(c["preview_path"]).exists():
                    pdir = pack / "14_gameplay_video_archive" / "samples" / "posters"
                    pdir.mkdir(parents=True, exist_ok=True)
                    pdst = pdir / f"{dst.stem}_poster.png"
                    pw, ph = save_clean_png(Path(c["preview_path"]), pdst, max_side=2048)
                    visual_rows.append({
                        "file": str(pdst.relative_to(out_root)), "game": game, "layer": "posters", "family": "poster",
                        "title": f"{title} — Still Frame", "caption": f"Still frame from {dst.name}.",
                        "series": "", "series_order": "", "origin": "studio", "source": c["source"], "source_path": c["rel_path"],
                        "width": pw, "height": ph, "duration_s": "", "fps": "", "has_audio": "",
                        "bytes": pdst.stat().st_size, "sha256": sha256_file(pdst), "flag": "", "approved": "",
                    })
            else:
                src_img = Path(c["preview_path"])
                if not src_img.exists():
                    continue
                dst = layer_dir / f"{prefix}_{fam}_{num}_{short}.png"
                max_side = 3840 if fam == "hero" else 2048
                w, h = save_clean_png(src_img, dst, max_side=max_side)
                visual_rows.append({
                    "file": str(dst.relative_to(out_root)), "game": game, "layer": layer, "family": fam,
                    "title": title, "caption": caption, "series": p.get("series", ""), "series_order": p.get("series_order", ""),
                    "origin": "studio", "source": c["source"], "source_path": c["rel_path"],
                    "width": w, "height": h, "duration_s": "", "fps": "", "has_audio": "",
                    "bytes": dst.stat().st_size, "sha256": sha256_file(dst), "flag": c.get("flags", ""), "approved": "",
                })

        for zf in zip_cache.values():
            zf.close()

    # Write visuals.csv
    vfields = [
        "file", "game", "layer", "family", "title", "caption", "series", "series_order",
        "origin", "source", "source_path", "width", "height", "duration_s", "fps", "has_audio",
        "bytes", "sha256", "flag", "approved",
    ]
    with (out_root / "visuals.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=vfields)
        w.writeheader()
        w.writerows(visual_rows)

    if inv_src.exists():
        shutil.copy2(inv_src, out_root / "inventory.csv")

    # Layer READMEs with exact measured counts
    layer_counts = collections.Counter(r["layer"] for r in visual_rows)
    fam_counts = collections.Counter(r["family"] for r in visual_rows)

    if layer_counts["03_game_assets"]:
        r03_dir = pack / "03_game_assets"
        r03_dir.mkdir(parents=True, exist_ok=True)
        rows_md = "\n".join(
            f"| `{fam}` | {cnt} |"
            for fam, cnt in sorted(collections.Counter(r["family"] for r in visual_rows if r["layer"] == "03_game_assets").items())
        )
        (r03_dir / "README.md").write_text(
            f"# Layer 03 — Game Assets (`{game}`)\n\n"
            f"Delivered Samples ({layer_counts['03_game_assets']} files)\n\n"
            f"| Family | Files |\n|---|---:|\n{rows_md}\n",
            encoding="utf-8",
        )

    if layer_counts["14_gameplay_video_archive"]:
        r14_dir = pack / "14_gameplay_video_archive"
        r14_dir.mkdir(parents=True, exist_ok=True)
        (r14_dir / "README.md").write_text(
            f"# Layer 14 — Gameplay Video Archive (`{game}`)\n\n"
            f"Delivered Samples ({layer_counts['14_gameplay_video_archive']} videos + {layer_counts['posters']} posters)\n",
            encoding="utf-8",
        )

    # page-text.md scaffold
    pt_blocks = [f"# {game} — Sample Page Copy\n"]
    for fam, cnt in sorted(fam_counts.items()):
        pt_blocks.append(f"## {fam}\n- **Delivered sample files:** {cnt}\n- **Summary:** <Human writes 1-2 sentences describing what these assets show.>\n")
    (out_root / "page-text.md").write_text("\n".join(pt_blocks), encoding="utf-8")

    print(f"Built visual kit at {out_root}: {len(visual_rows)} files ({sum(r['bytes'] for r in visual_rows)/1e6:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
