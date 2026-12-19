#!/usr/bin/env python3
"""Part 1: Read-only discovery and inventory for sample-art.

Walks local folders and/or zip archives without opening file pixels or modifying
sources. Skips sensitive folders, bought/third-party packs, caches, and cloud
placeholders. Writes file-index.csv, inventory.csv, and discovery-summary.json.
"""

from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import json
import os
import re
import sys
import zipfile
from pathlib import Path

KEEP_EXTS = {
    # 2D images & layered art
    "png", "jpg", "jpeg", "webp", "tga", "tif", "tiff", "bmp", "ico", "gif",
    "psd", "psb", "ai", "svg", "fig",
    # Video
    "mp4", "mov", "webm", "avi", "mkv",
    # 3D meshes & authoring
    "obj", "stl", "ply", "fbx", "glb", "gltf", "blend", "max", "ma", "mb",
    "ztl", "zpr", "spp", "sbs", "sbsar",
    # Game engine assets
    "uasset", "umap", "prefab", "mat", "shader", "anim", "controller",
    "unity", "tscn", "tres",
    # Docs & balance data
    "pdf", "docx", "pptx", "csv", "tsv", "md",
}

SENSITIVE_DIR_TOKENS = {
    "mail", "email", "mbox", "chat", "chats", "slack", "discord", "messages",
    "hr", "human_resources", "finance", "accounting", "payroll", "invoices",
    "contracts", "legal", "nda", "tax", "taxes", "personnel",
}

BOUGHT_OR_THIRDPARTY_TOKENS = {
    "assetstore", "asset_store", "thirdparty", "third_party", "3rdparty",
    "plugins", "packages", "megascans", "startercontent", "starter_content",
    "marketplace", "quixel", "mixamo", "polyhaven", "turbosquid", "sketchfab",
    "cgtrader", "stock", "shutterstock", "adobe_stock", "envato", "fab",
    "purchased", "bought", "vendor",
}

CACHE_DIR_TOKENS = {
    ".git", ".svn", ".hg", "node_modules", "__pycache__", "library",
    "intermediate", "saved", "deriveddatacache", "binaries", "build",
    "temp", "tmp", "cache", "caches", "autosave", "auto-save",
}

CLOUD_PLACEHOLDER_EXTS = {
    "icloud", "gdoc", "gsheet", "gslides", "gdraw", "gform", "url", "webloc",
}

FLAG_PATTERNS = [
    ("studio_or_logo_likely", re.compile(r"(^|[/_.-])(logo|splash|ident|studio|publisher|watermark|banner)([/_.-]|$)", re.I)),
    ("possible_signature_or_wip", re.compile(r"(^|[/_.-])(signed|signature|wip|draft|temp|personal)([/_.-]|$)", re.I)),
    ("possible_dev_collection", re.compile(r"\.collection$", re.I)),
]


def is_cloud_placeholder(path: Path) -> bool:
    ext = path.suffix.lstrip(".").lower()
    if ext in CLOUD_PLACEHOLDER_EXTS:
        return True
    try:
        st = path.lstat()
        # macOS / APFS dataless cloud placeholder heuristic: size > 0 but 0 allocated blocks
        if st.st_size > 0 and getattr(st, "st_blocks", 1) == 0:
            return True
    except OSError:
        return True
    return False


def classify_family(rel_path: str, ext: str) -> str:
    low = rel_path.lower()
    parts = [p for p in re.split(r"[/\\]+", low) if p]
    stem = Path(low).stem

    if ext in ("mp4", "mov", "webm", "avi", "mkv"):
        if any(k in low for k in ("trailer", "showcase", "promo", "teaser", "sizzle")):
            return "showcase"
        if any(k in low for k in ("anim", "ability", "vfx", "fx", "rig", "attack", "tutorial", "skill", "ui")):
            return "motion"
        return "raw"

    if ext in ("csv", "tsv", "md"):
        return "data"

    if ext in ("pdf", "docx", "pptx"):
        if any(k in low for k in ("style", "art", "lore", "world", "bible", "direction")):
            return "doc"
        return "page"

    if ext == "ico" or any(k in low for k in ("keyart", "key_art", "hero", "cover", "title_art", "poster")):
        return "hero"

    if any(k in low for k in ("concept", "sketch", "paint", "illustration", "moodboard", "turnaround")):
        return "concept"

    if any(k in low for k in ("screenshot", "screen", "capture", "bug", "qa", "playtest", "ingame", "in_game")):
        return "screen"

    if any(k in parts for k in ("ui", "hud", "gui", "icons", "icon", "menus", "menu", "widgets", "figma", "interface")):
        return "ui"

    if any(k in low for k in ("character", "characters", "hero", "enemy", "enemies", "npc", "npcs", "monster", "boss", "creature", "unit", "units", "avatar")):
        return "characters"

    if any(k in low for k in ("weapon", "weapons", "item", "items", "prop", "props", "turret", "barricade", "trap", "loot", "chest", "equipment", "armor", "shield", "module")):
        return "items"

    if any(k in low for k in ("material", "materials", "shader", "shaders", "mastermaterial")):
        return "materials"

    if any(k in low for k in ("texture", "textures", "brush", "brushes", "decal", "decals", "skybox", "hdri")):
        return "textures"

    if any(k in low for k in ("mesh", "meshes", "sculpt", "model", "models", "3dassets", "character")):
        return "meshes"

    if any(k in low for k in ("world", "env", "environment", "level", "levels", "map", "maps", "building", "town", "city", "biome", "terrain", "architecture", "dungeon")):
        return "world"

    if any(k in low for k in ("sequence", "sequences", "anim", "animation", "cutscene", "vfx", "fx")):
        return "motion"

    if ext in ("obj", "stl", "ply", "fbx", "glb", "gltf", "blend", "max", "ma", "mb", "ztl"):
        return "meshes"

    if ext in ("uasset", "umap", "prefab", "mat", "shader", "anim", "controller", "unity", "tscn"):
        return "native"

    if ext in ("png", "jpg", "jpeg", "webp", "tga", "tif", "tiff", "psd", "psb", "ai", "svg", "fig"):
        if re.search(r"(_l\d+|_lv\d+|_tier\d+|_stage\d+|_epoch\d+|_v\d+)", stem):
            return "progression"
        return "other"

    return "other"


def detect_flags(rel_path: str) -> list[str]:
    flags = []
    for name, pat in FLAG_PATTERNS:
        if pat.search(rel_path):
            flags.append(name)
    return flags


def path_has_token(parts: list[str], token_set: set[str]) -> bool:
    for p in parts:
        pl = p.lower()
        if pl in token_set:
            return True
        for sub in re.split(r"[\s._-]+", pl):
            if sub in token_set:
                return True
    return False


def matches_user_exclude(rel_path: str, excludes: list[str]) -> bool:
    low = rel_path.lower()
    return any(ex in low for ex in excludes)


def walk_directory(root: Path, source_label: str, game: str, excludes: list[str],
                   records: list[dict], skipped: collections.Counter) -> None:
    for cur_root, dirs, files in os.walk(root):
        cur_p = Path(cur_root)
        rel_dir = cur_p.relative_to(root)
        kept_dirs = []
        for d in sorted(dirs):
            d_rel = str(rel_dir / d) if str(rel_dir) != "." else d
            d_parts = [p for p in Path(d_rel).parts]
            if matches_user_exclude(d_rel, excludes):
                skipped["excluded_by_user"] += 1
                continue
            if path_has_token([d], SENSITIVE_DIR_TOKENS):
                skipped["sensitive_folder"] += 1
                continue
            if path_has_token([d], BOUGHT_OR_THIRDPARTY_TOKENS):
                skipped["third_party_or_bought"] += 1
                continue
            if path_has_token([d], CACHE_DIR_TOKENS):
                # Allow Build/Windows/Application.ico specifically
                if d.lower() == "build" and (cur_p / d / "Windows" / "Application.ico").exists():
                    kept_dirs.append(d)
                else:
                    skipped["cache_or_build"] += 1
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs

        for fn in sorted(files):
            fp = cur_p / fn
            rel = str(fp.relative_to(root)).replace("\\", "/")
            if matches_user_exclude(rel, excludes):
                skipped["excluded_by_user"] += 1
                continue
            if is_cloud_placeholder(fp):
                skipped["cloud_placeholder"] += 1
                continue
            ext = fp.suffix.lstrip(".").lower()
            if ext not in KEEP_EXTS:
                skipped["other_extension"] += 1
                continue
            try:
                st = fp.stat()
            except OSError:
                skipped["unreadable"] += 1
                continue
            mtime = dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")
            fam = classify_family(rel, ext)
            flags = detect_flags(rel)
            records.append({
                "source": source_label,
                "container": "",
                "path": str(fp.resolve()),
                "rel_path": rel,
                "game": game,
                "family": fam,
                "extension": ext,
                "bytes": st.st_size,
                "modified_date": mtime,
                "flags": ";".join(flags),
            })


def walk_zip(zip_path: Path, source_label: str, game: str, excludes: list[str],
             records: list[dict], skipped: collections.Counter) -> None:
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            rel = info.filename.replace("\\", "/").lstrip("/")
            parts = [p for p in rel.split("/") if p]
            if not parts:
                continue
            if matches_user_exclude(rel, excludes):
                skipped["excluded_by_user"] += 1
                continue
            dir_parts = parts[:-1]
            if path_has_token(dir_parts, SENSITIVE_DIR_TOKENS):
                skipped["sensitive_folder"] += 1
                continue
            if path_has_token(dir_parts, BOUGHT_OR_THIRDPARTY_TOKENS):
                skipped["third_party_or_bought"] += 1
                continue
            if path_has_token(dir_parts, CACHE_DIR_TOKENS):
                if not rel.lower().endswith("application.ico"):
                    skipped["cache_or_build"] += 1
                    continue
            ext = Path(rel).suffix.lstrip(".").lower()
            if ext not in KEEP_EXTS:
                skipped["other_extension"] += 1
                continue
            y, m, d = info.date_time[:3]
            mtime = f"{y:04d}-{m:02d}-{d:02d}"
            fam = classify_family(rel, ext)
            flags = detect_flags(rel)
            records.append({
                "source": source_label,
                "container": str(zip_path.resolve()),
                "path": f"{zip_path.resolve()}::{rel}",
                "rel_path": rel,
                "game": game,
                "family": fam,
                "extension": ext,
                "bytes": info.file_size,
                "modified_date": mtime,
                "flags": ";".join(flags),
            })


def main() -> int:
    ap = argparse.ArgumentParser(description="Part 1: Read-only asset discovery & inventory for sample-art.")
    ap.add_argument("sources", nargs="+", help="Read-only source folders or .zip archives")
    ap.add_argument("--out", required=True, help="Work output directory (must be outside sources)")
    ap.add_argument("--game", default="game", help="Short lowercase game slug (e.g. frontier-paladin)")
    ap.add_argument("--exclude", action="append", default=[], help="Substrings to exclude (repeatable)")
    ap.add_argument("--exclude-file", help="File with excluded folder/project patterns, one per line")
    ap.add_argument("--measure-json", help="Optional measure-art measure.json for full-project context")
    args = ap.parse_args()

    out_dir = Path(args.out).resolve()
    src_paths = [Path(s).resolve() for s in args.sources]
    for sp in src_paths:
        if not sp.exists():
            print(f"ERROR: source not found: {sp}", file=sys.stderr)
            return 2
        if sp.is_dir() and (out_dir == sp or sp in out_dir.parents):
            print(f"ERROR: --out ({out_dir}) must be outside source root ({sp}).", file=sys.stderr)
            return 2

    excludes = [e.strip().lower() for e in args.exclude if e.strip()]
    if args.exclude_file:
        for line in Path(args.exclude_file).read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip().lower()
            if s and not s.startswith("#"):
                excludes.append(s)

    out_dir.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []
    skipped: collections.Counter = collections.Counter()

    for idx, sp in enumerate(src_paths):
        src_label = f"zip:{sp.name}" if sp.is_file() else f"dir:{sp.name}"
        if sp.is_file() and sp.suffix.lower() == ".zip":
            walk_zip(sp, src_label, args.game, excludes, records, skipped)
        elif sp.is_dir():
            walk_directory(sp, src_label, args.game, excludes, records, skipped)
        else:
            print(f"WARNING: skipping unsupported source {sp}", file=sys.stderr)

    # Write file-index.csv (private working index — stays with studio, never shared)
    idx_path = out_dir / "file-index.csv"
    fields = ["source", "container", "path", "rel_path", "game", "family", "extension", "bytes", "modified_date", "flags"]
    with idx_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(records)

    # Aggregate inventory.csv by (game, family)
    fam_groups: dict[str, list[dict]] = collections.defaultdict(list)
    for r in records:
        fam_groups[r["family"]].append(r)

    inv_rows = []
    for fam, items in sorted(fam_groups.items(), key=lambda kv: -len(kv[1])):
        total_b = sum(i["bytes"] for i in items)
        exts = sorted({i["extension"] for i in items})
        years = sorted({i["modified_date"][:4] for i in items if i["modified_date"][:4].isdigit()})
        year_span = f"{years[0]}-{years[-1]}" if len(years) >= 2 else (years[0] if years else "")
        sources = sorted({i["source"] for i in items})
        inv_rows.append({
            "game": args.game,
            "family": fam,
            "files": len(items),
            "mb": round(total_b / 1e6, 2),
            "gb": round(total_b / 1e9, 4),
            "file_types": ", ".join(exts),
            "sources": ", ".join(sources),
            "years": year_span,
            "made_by_studio_pct": "",
            "bought_pct": "",
            "note": "Measured from scanned studio roots; third-party/AssetStore/Plugins skipped.",
        })

    inv_path = out_dir / "inventory.csv"
    inv_fields = ["game", "family", "files", "mb", "gb", "file_types", "sources", "years", "made_by_studio_pct", "bought_pct", "note"]
    with inv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=inv_fields)
        w.writeheader()
        w.writerows(inv_rows)

    # Top folders by byte volume (depth 2) — counts only in summary
    folder_bytes: collections.Counter = collections.Counter()
    folder_counts: collections.Counter = collections.Counter()
    for r in records:
        parts = r["rel_path"].split("/")
        key = "/".join(parts[:2]) if len(parts) >= 2 else parts[0]
        folder_bytes[key] += r["bytes"]
        folder_counts[key] += 1

    measure_ctx = None
    if args.measure_json and Path(args.measure_json).exists():
        try:
            measure_ctx = json.loads(Path(args.measure_json).read_text(encoding="utf-8"))
        except Exception:
            measure_ctx = None

    summary = {
        "game": args.game,
        "total_indexed_files": len(records),
        "total_bytes": sum(r["bytes"] for r in records),
        "total_mb": round(sum(r["bytes"] for r in records) / 1e6, 2),
        "by_family": {r["family"]: {"files": r["files"], "mb": r["mb"], "types": r["file_types"]} for r in inv_rows},
        "flagged_files": sum(1 for r in records if r["flags"]),
        "skipped": dict(skipped),
        "top_folders": [
            {"folder": k, "files": folder_counts[k], "mb": round(v / 1e6, 2)}
            for k, v in folder_bytes.most_common(10)
        ],
        "measure_art_attached": bool(measure_ctx),
    }
    (out_dir / "discovery-summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print(f"Discovery complete for '{args.game}': {len(records)} files ({summary['total_mb']:.2f} MB)")
    print(f"Flagged for review: {summary['flagged_files']} | Skipped: {sum(skipped.values())} ({dict(skipped)})")
    print("\nBy family:")
    for r in inv_rows:
        print(f"  {r['family']:<14s} {r['files']:>6d} files  {r['mb']:>8.2f} MB  [{r['file_types']}]")
    print(f"\nWrote: {idx_path}, {inv_path}, {out_dir / 'discovery-summary.json'}")
    print("STOP: Review folder mapping, skipped counts, and exclusions before running extract_assets.py.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
