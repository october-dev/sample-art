#!/usr/bin/env python3
"""Part 2: Extract visual candidates, decode UE4/3D/video assets, and build contact sheets.

Reads file-index.csv produced by discover.py, extracts previews ONLY for candidate
files (supports PNG/JPG/TGA/PSD/ICO, MP4/MOV via ffmpeg, UE4 .uasset textures,
thumbnails, and FMeshDescription 3D meshes, plus .obj/.stl/.ply 3D models),
renders numbered contact sheets in review/, and writes candidates.csv + picks.csv
+ an initial deck.draft.json storyboard.
"""

from __future__ import annotations

import argparse
import collections
import csv
import io
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import render_3d  # noqa: E402

PNG_SIG = b"\x89PNG\r\n\x1a\n"
IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "tga", "tif", "tiff", "bmp", "ico", "psd", "gif"}
VIDEO_EXTS = {"mp4", "mov", "webm", "avi", "mkv"}
MESH_EXTS = {"obj", "stl", "ply"}


def read_member_bytes(row: dict, zip_cache: dict[str, zipfile.ZipFile]) -> bytes:
    container = row.get("container", "")
    if container:
        zf = zip_cache.get(container)
        if zf is None:
            zf = zipfile.ZipFile(container, "r")
            zip_cache[container] = zf
        return zf.read(row["rel_path"])
    return Path(row["path"]).read_bytes()


def extract_embedded_pngs(data: bytes) -> list[bytes]:
    out = []
    pos = 0
    while True:
        i = data.find(PNG_SIG, pos)
        if i == -1:
            break
        cur = i + 8
        valid = False
        while cur + 12 <= len(data):
            clen = struct.unpack_from(">I", data, cur)[0]
            ctype = data[cur + 4 : cur + 8]
            nxt = cur + 12 + clen
            if nxt > len(data):
                break
            cur = nxt
            if ctype == b"IEND":
                valid = True
                break
        if valid:
            out.append(data[i:cur])
            pos = cur
        else:
            pos = i + 8
    return out


def save_normalized_png(img_bytes: bytes, dst: Path, max_side: int = 2048) -> tuple[int, int]:
    im = Image.open(io.BytesIO(img_bytes))
    im.load()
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
    im.save(dst, format="PNG")
    return im.size


def probe_and_frame_video(src_path: Path, out_dir: Path, stem: str) -> Optional[dict]:
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        return None
    try:
        raw = subprocess.check_output(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(src_path)],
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
        dur = float(info.get("format", {}).get("duration", 0.0))
        times = [max(0.1, dur * f) for f in (0.12, 0.50, 0.85)] if dur > 0.5 else [0.0]
        frames = []
        for idx, t in enumerate(times):
            fp = out_dir / f"{stem}_f{idx}.png"
            subprocess.run(
                ["ffmpeg", "-y", "-ss", f"{t:.2f}", "-i", str(src_path), "-frames:v", "1", str(fp)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            if fp.exists():
                frames.append(fp)
        if not frames:
            return None
        # Stitch 3-frame contact preview for video
        mid_frame = frames[len(frames) // 2]
        return {
            "preview_path": str(mid_frame),
            "frames": [str(f) for f in frames],
            "width": w, "height": h,
            "duration_s": round(dur, 2),
            "fps": fps,
            "has_audio": has_audio,
        }
    except Exception:
        return None


def make_contact_sheet(items: list[dict], out_path: Path, cols: int = 4, thumb: int = 260, label_h: int = 44) -> None:
    if not items:
        return
    rows = math.ceil(len(items) / cols)
    W = cols * (thumb + 12) + 12
    H = rows * (thumb + label_h + 12) + 12
    sheet = Image.new("RGB", (W, H), (20, 29, 51))
    draw = ImageDraw.Draw(sheet)
    for idx, item in enumerate(items):
        r, c = divmod(idx, cols)
        x = 12 + c * (thumb + 12)
        y = 12 + r * (thumb + label_h + 12)
        draw.rectangle((x, y, x + thumb, y + thumb), fill=(14, 22, 41), outline=(42, 56, 86), width=1)
        try:
            im = Image.open(item["preview_path"]).convert("RGBA")
            bg = Image.new("RGBA", im.size, (22, 32, 54, 255))
            bg.alpha_composite(im)
            im = bg.convert("RGB")
            im.thumbnail((thumb - 6, thumb - 6), Image.Resampling.LANCZOS)
            sheet.paste(im, (x + (thumb - im.width) // 2, y + (thumb - im.height) // 2))
        except Exception:
            pass
        cid = item["candidate_id"]
        flag_tag = " [FLAG]" if item.get("flags") else ""
        line1 = f"#{cid}  {Path(item['rel_path']).stem[:26]}{flag_tag}"
        meta = f"{item.get('width','')}x{item.get('height','')}"
        if item.get("tris"):
            meta += f" | {item['tris']} tris"
        elif item.get("duration_s"):
            meta += f" | {item['duration_s']}s"
        draw.text((x + 2, y + thumb + 4), line1, fill=(224, 139, 32) if flag_tag else (240, 244, 252))
        draw.text((x + 2, y + thumb + 22), meta[:34], fill=(150, 166, 194))
    sheet.save(out_path, format="JPEG", quality=90)


def scaffold_draft_deck(game: str, title: str, candidates: list[dict], inv_rows: list[dict], out_path: Path) -> None:
    """Create a ready-to-edit 16:9 deck.draft.json storyboard from extracted candidates."""
    by_fam: dict[str, list[dict]] = collections.defaultdict(list)
    for c in candidates:
        if "studio_or_logo_likely" in (c.get("flags") or ""):
            continue
        by_fam[c["family"]].append(c)

    def pick_img(fams: list[str], fallback_all: bool = True) -> Optional[str]:
        for f in fams:
            if by_fam.get(f):
                return by_fam[f][0]["preview_path"]
        if fallback_all and candidates:
            for c in candidates:
                if "studio_or_logo_likely" not in (c.get("flags") or ""):
                    return c["preview_path"]
        return None

    hero_top = pick_img(["hero", "screen", "raw", "concept", "world"])
    mesh_cands = [c for c in candidates if c.get("tris") and "studio_or_logo_likely" not in (c.get("flags") or "")]
    mesh_cands.sort(key=lambda x: -int(x.get("tris") or 0))
    hero_bot = mesh_cands[0]["preview_path"] if mesh_cands else pick_img(["characters", "meshes", "items", "ui"])
    crest = next((c["preview_path"] for c in candidates if c["rel_path"].lower().endswith(".ico")), "")

    total_files = sum(int(r["files"]) for r in inv_rows)
    total_meshes = len(mesh_cands)
    total_videos = len([c for c in candidates if c.get("duration_s")])

    slides: list[dict] = [
        {
            "type": "cover",
            "eyebrow": f"{title.upper()} · VISUAL ASSET SAMPLE",
            "title_left": "2D",
            "title_right": "3D",
            "subtitle": f"How studio 3D meshes, 2D art, textures, UI, and gameplay connect inside the {title} sample",
            "crest": crest,
            "meta_lines": [
                f"{total_files} indexed studio files",
                f"{total_meshes} rendered 3D meshes · {len(candidates)} extracted previews · {total_videos} video captures",
            ],
            "top_image": hero_top or "",
            "bottom_image": hero_bot or "",
        },
        {
            "type": "overview",
            "eyebrow": "THREE WAYS 2D AND 3D MEET",
            "title": "ONE ASSET, THREE PIPELINES",
            "cards": [
                {
                    "num": "01",
                    "heading": "MESH TO GAME ACTOR",
                    "body": "Studio 3D geometry and wireframes feed textured engine models, character variants, and animated combat actors.",
                    "stat": f"{total_meshes} decoded 3D meshes\n{len(by_fam.get('characters', []))} character candidates",
                },
                {
                    "num": "02",
                    "heading": "TEXTURE TO WORLD",
                    "body": "High-resolution diffuse, PBR masks, and custom environment props assemble into lit shaders and playable levels.",
                    "stat": f"{len(by_fam.get('textures', []))} textures · {len(by_fam.get('materials', []))} shaders\n{len(by_fam.get('world', []))} world candidates",
                },
                {
                    "num": "03",
                    "heading": "ASSET TO INTERFACE",
                    "body": "Clean 2D UI masks, iconography, and balance tables connect 3D gameplay assets to live HUD and menus.",
                    "stat": f"{len(by_fam.get('ui', []))} UI previews\n{total_videos} gameplay/motion captures",
                },
            ],
        },
    ]

    # Section 1: 3D Meshes & Characters
    char_or_mesh = mesh_cands[:4] or by_fam.get("characters", [])[:4]
    if char_or_mesh:
        sec_hero = char_or_mesh[0].get("turnaround_path") or char_or_mesh[0]["preview_path"]
        slides.append({
            "type": "section",
            "eyebrow": "SECTION 1 · 3D MESHES + CHARACTERS",
            "title": "CHARACTERS\n& CREATURES",
            "subtitle": "Studio 3D geometry traced through topology wireframes and shaded in-engine previews.",
            "image": sec_hero,
            "fit": "contain",
        })
        for mc in mesh_cands[:2]:
            stem = Path(mc["rel_path"]).stem.replace("_", " ")
            panels = [
                {
                    "image": mc["preview_path"],
                    "label": "3D CLAY MESH",
                    "caption": f"Decoded geometry ({mc['verts']} verts · {mc['tris']} tris)",
                }
            ]
            if mc.get("wireframe_path"):
                panels.append({
                    "image": mc["wireframe_path"],
                    "label": "TOPOLOGY",
                    "caption": "Studio triangle mesh wireframe overlay",
                })
            if mc.get("thumb_path"):
                panels.append({
                    "image": mc["thumb_path"],
                    "label": "IN ENGINE",
                    "caption": "Shaded engine viewport preview",
                })
            if len(panels) >= 2:
                slides.append({
                    "type": "pipeline",
                    "eyebrow": "MESH TO ENGINE · 3D ASSET",
                    "title": stem.upper(),
                    "panels": panels,
                    "footer": mc["rel_path"],
                })

    # Section 2: World, Props, Textures & Materials
    world_items = (by_fam.get("textures", []) + by_fam.get("world", []) + by_fam.get("items", []) + by_fam.get("materials", []))[:8]
    if world_items:
        slides.append({
            "type": "section",
            "eyebrow": "SECTION 2 · WORLD + TEXTURES + PROPS",
            "title": "WORLD &\nMATERIALS",
            "subtitle": "Environment textures, PBR maps, shader materials, and custom 3D props.",
            "image": world_items[0]["preview_path"],
            "fit": "contain",
        })
        panels = []
        for wi in world_items[:4]:
            panels.append({
                "image": wi["preview_path"],
                "label": wi["family"].upper(),
                "caption": f"{Path(wi['rel_path']).stem} ({wi['width']}x{wi['height']})",
            })
        slides.append({
            "type": "pipeline",
            "eyebrow": "2D MAPS & PROPS · ENVIRONMENT",
            "title": "WORLD ASSETS AND SURFACES",
            "arrows": False,
            "panels": panels,
            "footer": f"{title} · Studio environment textures, materials, and props",
        })

    # Section 3: UI, Gameplay & Summary
    ui_vid = (by_fam.get("ui", []) + by_fam.get("screen", []) + by_fam.get("motion", []) + by_fam.get("raw", []))[:4]
    if ui_vid:
        slides.append({
            "type": "section",
            "eyebrow": "SECTION 3 · 2D UI + GAMEPLAY",
            "title": "INTERFACE\n& GAMEPLAY",
            "subtitle": "2D interface assets, icons, and unedited gameplay captures.",
            "image": ui_vid[0]["preview_path"],
            "fit": "contain",
            "framed": True,
        })
        panels = [
            {
                "data_card": {
                    "kicker": "INVENTORY.CSV · MEASURED",
                    "rows": [[r["family"], f"{r['files']} ({r['mb']} MB)"] for r in inv_rows[:7]],
                    "snippet": f"Game: {title}\nIndexed studio files: {total_files}\nExtracted previews: {len(candidates)}",
                },
                "label": "INVENTORY",
                "caption": "Measured counts across scanned studio folders",
            }
        ]
        for uv in ui_vid[:3]:
            cap = f"{Path(uv['rel_path']).stem}"
            if uv.get("duration_s"):
                cap += f" ({uv['duration_s']}s)"
            panels.append({
                "image": uv["preview_path"],
                "label": uv["family"].upper(),
                "caption": cap,
            })
        slides.append({
            "type": "pipeline",
            "eyebrow": "ARCHIVE OVERVIEW · INTERFACE & MOTION",
            "title": "UI, DATA AND GAMEPLAY",
            "panels": panels,
            "footer": f"{title} · Studio-provenance visual sample",
        })

    deck = {
        "title": f"{title} — 2D and 3D Asset Examples",
        "game": game,
        "slides": slides,
    }
    out_path.write_text(json.dumps(deck, indent=2), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="Part 2: Extract visual candidates & contact sheets.")
    ap.add_argument("--work", required=True, help="Work directory created by discover.py")
    ap.add_argument("--title", default="", help="Human-readable game title for draft storyboard")
    ap.add_argument("--max-per-family", type=int, default=16, help="Max candidates extracted per family")
    ap.add_argument("--yaw", type=float, default=25.0, help="Default 3D camera yaw (degrees)")
    ap.add_argument("--pitch", type=float, default=-14.0, help="Default 3D camera pitch (degrees)")
    args = ap.parse_args()

    work = Path(args.work).resolve()
    idx_path = work / "file-index.csv"
    inv_path = work / "inventory.csv"
    if not idx_path.exists():
        print(f"ERROR: run discover.py first; missing {idx_path}", file=sys.stderr)
        return 2

    rows = list(csv.DictReader(idx_path.open(encoding="utf-8")))
    inv_rows = list(csv.DictReader(inv_path.open(encoding="utf-8"))) if inv_path.exists() else []
    game = rows[0]["game"] if rows else "game"
    title = args.title or game.replace("-", " ").title()

    previews_dir = work / "extracted_previews"
    review_dir = work / "review"
    previews_dir.mkdir(parents=True, exist_ok=True)
    review_dir.mkdir(parents=True, exist_ok=True)

    # Prioritize visual candidates per family (prefer larger files = final exports / rich meshes)
    by_fam: dict[str, list[dict]] = collections.defaultdict(list)
    for r in rows:
        ext = r["extension"].lower()
        if ext in IMAGE_EXTS or ext in VIDEO_EXTS or ext in MESH_EXTS or ext == "uasset":
            by_fam[r["family"]].append(r)

    candidates: list[dict] = []
    zip_cache: dict[str, zipfile.ZipFile] = {}
    cid = 1

    with tempfile.TemporaryDirectory(prefix="sample_art_") as tmpd:
        tmp_root = Path(tmpd)
        for fam, fam_rows in sorted(by_fam.items()):
            # Sort largest first so high-res exports and detailed meshes float to top
            fam_rows.sort(key=lambda r: -int(r["bytes"]))
            extracted_in_fam = 0
            for r in fam_rows:
                if extracted_in_fam >= args.max_per_family:
                    break
                ext = r["extension"].lower()
                rel = r["rel_path"]
                safe_stem = f"c{cid:03d}_{Path(rel).stem}"
                safe_stem = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in safe_stem)[:64]

                try:
                    raw = read_member_bytes(r, zip_cache)
                except Exception:
                    continue

                if ext in IMAGE_EXTS:
                    dst = previews_dir / f"{safe_stem}.png"
                    try:
                        w, h = save_normalized_png(raw, dst)
                    except Exception:
                        continue
                    candidates.append({
                        "candidate_id": cid, "game": game, "family": fam,
                        "rel_path": rel, "source": r["source"], "container": r["container"], "path": r["path"],
                        "bytes": r["bytes"], "modified_date": r["modified_date"],
                        "width": w, "height": h, "verts": "", "tris": "",
                        "duration_s": "", "fps": "", "has_audio": "",
                        "preview_path": str(dst), "wireframe_path": "", "turnaround_path": "", "thumb_path": "",
                        "flags": r["flags"], "why_it_fits": f"{ext.upper()} image ({w}x{h})",
                    })
                    cid += 1
                    extracted_in_fam += 1

                elif ext in VIDEO_EXTS:
                    vid_path = Path(r["path"])
                    if r["container"]:
                        vid_path = tmp_root / f"{safe_stem}.{ext}"
                        vid_path.write_bytes(raw)
                    vinfo = probe_and_frame_video(vid_path, previews_dir, safe_stem)
                    if not vinfo:
                        continue
                    candidates.append({
                        "candidate_id": cid, "game": game, "family": fam,
                        "rel_path": rel, "source": r["source"], "container": r["container"], "path": r["path"],
                        "bytes": r["bytes"], "modified_date": r["modified_date"],
                        "width": vinfo["width"], "height": vinfo["height"], "verts": "", "tris": "",
                        "duration_s": vinfo["duration_s"], "fps": vinfo["fps"], "has_audio": vinfo["has_audio"],
                        "preview_path": vinfo["preview_path"], "wireframe_path": "", "turnaround_path": "", "thumb_path": "",
                        "flags": r["flags"], "why_it_fits": f"Video {vinfo['width']}x{vinfo['height']} ({vinfo['duration_s']}s)",
                    })
                    cid += 1
                    extracted_in_fam += 1

                elif ext in MESH_EXTS:
                    parsed = render_3d.load_mesh_bytes(ext, raw)
                    if parsed is None:
                        continue
                    verts, tris = parsed
                    clay_p = previews_dir / f"{safe_stem}_clay.png"
                    wire_p = previews_dir / f"{safe_stem}_wire.png"
                    turn_p = previews_dir / f"{safe_stem}_turnaround.png"
                    render_3d.render_mesh_view(verts, tris, yaw_deg=args.yaw, pitch_deg=args.pitch, width=760, height=760).save(clay_p)
                    render_3d.render_mesh_view(verts, tris, yaw_deg=args.yaw, pitch_deg=args.pitch, width=760, height=760, wireframe=True).save(wire_p)
                    render_3d.render_turnaround(verts, tris, views=((args.yaw, args.pitch), (args.yaw - 75.0, args.pitch))).save(turn_p)
                    candidates.append({
                        "candidate_id": cid, "game": game, "family": fam,
                        "rel_path": rel, "source": r["source"], "container": r["container"], "path": r["path"],
                        "bytes": r["bytes"], "modified_date": r["modified_date"],
                        "width": 760, "height": 760, "verts": len(verts), "tris": len(tris),
                        "duration_s": "", "fps": "", "has_audio": "",
                        "preview_path": str(clay_p), "wireframe_path": str(wire_p), "turnaround_path": str(turn_p), "thumb_path": "",
                        "flags": r["flags"], "why_it_fits": f"3D {ext.upper()} mesh ({len(verts)} verts, {len(tris)} tris)",
                    })
                    cid += 1
                    extracted_in_fam += 1

                elif ext == "uasset":
                    # 1) Try full-res compressed UTexture2D PNG
                    chunks = render_3d.extract_ue_compressed_chunks(raw)
                    handled = False
                    for ch in chunks:
                        if ch.startswith(PNG_SIG):
                            dst = previews_dir / f"{safe_stem}_tex.png"
                            try:
                                w, h = save_normalized_png(ch, dst)
                            except Exception:
                                continue
                            candidates.append({
                                "candidate_id": cid, "game": game, "family": fam,
                                "rel_path": rel, "source": r["source"], "container": r["container"], "path": r["path"],
                                "bytes": r["bytes"], "modified_date": r["modified_date"],
                                "width": w, "height": h, "verts": "", "tris": "",
                                "duration_s": "", "fps": "", "has_audio": "",
                                "preview_path": str(dst), "wireframe_path": "", "turnaround_path": "", "thumb_path": "",
                                "flags": r["flags"], "why_it_fits": f"Decoded UE UTexture2D ({w}x{h})",
                            })
                            cid += 1
                            extracted_in_fam += 1
                            handled = True
                            break
                        else:
                            parsed = render_3d.parse_ue_fmesh_blob(ch)
                            if parsed is not None:
                                verts, tris = parsed
                                clay_p = previews_dir / f"{safe_stem}_clay.png"
                                wire_p = previews_dir / f"{safe_stem}_wire.png"
                                turn_p = previews_dir / f"{safe_stem}_turnaround.png"
                                render_3d.render_mesh_view(verts, tris, yaw_deg=args.yaw, pitch_deg=args.pitch, width=760, height=760).save(clay_p)
                                render_3d.render_mesh_view(verts, tris, yaw_deg=args.yaw, pitch_deg=args.pitch, width=760, height=760, wireframe=True).save(wire_p)
                                render_3d.render_turnaround(verts, tris, views=((args.yaw, args.pitch), (args.yaw - 75.0, args.pitch))).save(turn_p)
                                # Also capture embedded UE editor thumbnail if present!
                                thumb_p_str = ""
                                emb = extract_embedded_pngs(raw)
                                if emb:
                                    tp = previews_dir / f"{safe_stem}_uethumb.png"
                                    try:
                                        save_normalized_png(emb[0], tp)
                                        thumb_p_str = str(tp)
                                    except Exception:
                                        pass
                                candidates.append({
                                    "candidate_id": cid, "game": game, "family": fam,
                                    "rel_path": rel, "source": r["source"], "container": r["container"], "path": r["path"],
                                    "bytes": r["bytes"], "modified_date": r["modified_date"],
                                    "width": 760, "height": 760, "verts": len(verts), "tris": len(tris),
                                    "duration_s": "", "fps": "", "has_audio": "",
                                    "preview_path": str(clay_p), "wireframe_path": str(wire_p),
                                    "turnaround_path": str(turn_p), "thumb_path": thumb_p_str,
                                    "flags": r["flags"], "why_it_fits": f"Decoded UE StaticMesh ({len(verts)} verts, {len(tris)} tris)",
                                })
                                cid += 1
                                extracted_in_fam += 1
                                handled = True
                                break
                    # 2) Fallback: embedded UE editor PNG thumbnail (blueprints, materials, UI shaders, sequences)
                    if not handled:
                        emb = extract_embedded_pngs(raw)
                        if emb:
                            dst = previews_dir / f"{safe_stem}_thumb.png"
                            try:
                                w, h = save_normalized_png(emb[0], dst)
                            except Exception:
                                continue
                            candidates.append({
                                "candidate_id": cid, "game": game, "family": fam,
                                "rel_path": rel, "source": r["source"], "container": r["container"], "path": r["path"],
                                "bytes": r["bytes"], "modified_date": r["modified_date"],
                                "width": w, "height": h, "verts": "", "tris": "",
                                "duration_s": "", "fps": "", "has_audio": "",
                                "preview_path": str(dst), "wireframe_path": "", "turnaround_path": "", "thumb_path": "",
                                "flags": r["flags"], "why_it_fits": f"UE editor render preview ({w}x{h})",
                            })
                            cid += 1
                            extracted_in_fam += 1

    for zf in zip_cache.values():
        zf.close()

    # Write candidates.csv
    cfields = [
        "candidate_id", "game", "family", "rel_path", "source", "container", "path",
        "bytes", "modified_date", "width", "height", "verts", "tris",
        "duration_s", "fps", "has_audio", "preview_path", "wireframe_path",
        "turnaround_path", "thumb_path", "flags", "why_it_fits",
    ]
    cpath = work / "candidates.csv"
    with cpath.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cfields)
        w.writeheader()
        w.writerows(candidates)

    # Build numbered contact sheets per family
    cand_by_fam: dict[str, list[dict]] = collections.defaultdict(list)
    for c in candidates:
        cand_by_fam[c["family"]].append(c)
    sheets = []
    for fam, items in sorted(cand_by_fam.items()):
        sp = review_dir / f"{game}_{fam}.jpg"
        make_contact_sheet(items, sp)
        sheets.append(str(sp))

    # Write picks.csv template for human sign-off
    picks_path = work / "picks.csv"
    if not picks_path.exists():
        with picks_path.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["candidate_id", "family", "short_name", "title", "caption", "series", "series_order", "cut_start", "cut_end", "drop_audio", "notes"])

    # Scaffold ready-to-curate deck.draft.json
    draft_deck = work / "deck.draft.json"
    scaffold_draft_deck(game, title, candidates, inv_rows, draft_deck)

    print(f"Extracted {len(candidates)} visual candidates across {len(cand_by_fam)} families.")
    print(f"Contact sheets ({len(sheets)}): {', '.join(Path(s).name for s in sheets)}")
    print(f"Wrote: {cpath}, {picks_path}, {draft_deck}")
    print("STOP: Human inspects review/*.jpg, removes any logo/signature/player/third-party items, fills picks.csv, and curates deck.json.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
