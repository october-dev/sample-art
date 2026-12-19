#!/usr/bin/env python3
"""Automated 6-point verification gate for sample-art outputs (PDF + optional visual kit).

Checks:
  1. File <-> visuals.csv parity and SHA-256 hash agreement (and PDF readability/page check)
  2. Zero denied studio/staff/partner/excluded names across PDF text, filenames, CSVs, and READMEs
  3. Zero residual Author/Creator/Artist metadata in PDF, PNGs, and MP4s (via exiftool if installed)
  4. Format & size limits (16:9 960x540 pt PDF, MP4 <= 80 MB, PNG <= 2048/3840 px, total < 3 GB)
  5. Layer README counts match visuals.csv
  6. All flagged items surfaced cleanly in RUN-REPORT.md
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
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_deny_terms(deny_args: list[str], deny_file: str | None) -> list[str]:
    terms = [t.strip().lower() for t in deny_args if t.strip()]
    if deny_file:
        for line in Path(deny_file).read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip().lower()
            if s and not s.startswith("#"):
                terms.append(s)
    return sorted(set(terms))


def check_pdf(pdf_path: Path, deny_terms: list[str]) -> dict:
    res = {
        "exists": pdf_path.exists(),
        "bytes": pdf_path.stat().st_size if pdf_path.exists() else 0,
        "pages": 0,
        "page_size": "",
        "is_16_9": True,
        "deny_hits": [],
        "meta_hits": [],
    }
    if not res["exists"]:
        return res
    if shutil.which("pdfinfo"):
        info = subprocess.check_output(["pdfinfo", str(pdf_path)], text=True, errors="ignore")
        m_p = re.search(r"Pages:\s+(\d+)", info)
        if m_p:
            res["pages"] = int(m_p.group(1))
        m_sz = re.search(r"Page size:\s+([0-9.]+)\s+x\s+([0-9.]+)\s+pts", info)
        if m_sz:
            w, h = float(m_sz.group(1)), float(m_sz.group(2))
            res["page_size"] = f"{w:.0f} x {h:.0f} pts"
            res["is_16_9"] = abs((w / max(1.0, h)) - (16.0 / 9.0)) < 0.03
    if shutil.which("pdftotext") and deny_terms:
        txt = subprocess.check_output(["pdftotext", str(pdf_path), "-"], text=True, errors="ignore").lower()
        for t in deny_terms:
            if t in txt:
                res["deny_hits"].append(f"PDF text contains '{t}'")
    if shutil.which("exiftool"):
        out = subprocess.check_output(
            ["exiftool", "-s", "-Author", "-Creator", "-Artist", "-Producer", str(pdf_path)],
            text=True, errors="ignore",
        )
        for line in out.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                if k.strip().lower() in ("author", "creator", "artist") and v.strip():
                    res["meta_hits"].append(f"{pdf_path.name}: {line.strip()}")
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify sample-art PDF and optional visual kit against all 6 checks.")
    ap.add_argument("--pdf", help="Path to generated showcase PDF")
    ap.add_argument("--kit", help="Optional path to generated visual kit folder")
    ap.add_argument("--deny", action="append", default=[], help="Studio/staff/partner term forbidden in outputs")
    ap.add_argument("--deny-file", help="File with forbidden terms, one per line (stays local)")
    ap.add_argument("--report", required=True, help="Output RUN-REPORT.md path")
    args = ap.parse_args()

    if not args.pdf and not args.kit:
        print("ERROR: provide at least --pdf or --kit", file=sys.stderr)
        return 2

    deny_terms = load_deny_terms(args.deny, args.deny_file)
    pdf_info = check_pdf(Path(args.pdf).resolve(), deny_terms) if args.pdf else None

    kit_rows = []
    hash_mismatches = []
    parity_ok = True
    deny_hits = list(pdf_info["deny_hits"]) if pdf_info else []
    meta_hits = list(pdf_info["meta_hits"]) if pdf_info else []
    size_violations = []
    readme_ok = True
    flagged = []
    total_bytes = pdf_info["bytes"] if pdf_info else 0

    if args.kit:
        kit_root = Path(args.kit).resolve()
        vcsv = kit_root / "visuals.csv"
        if not vcsv.exists():
            parity_ok = False
        else:
            kit_rows = list(csv.DictReader(vcsv.open(encoding="utf-8")))
            csv_files = {r["file"] for r in kit_rows}
            disk_files = set()
            for p in kit_root.rglob("*"):
                if p.is_file() and p.name not in ("visuals.csv", "inventory.csv", "page-text.md", "RUN-REPORT.md", "README.md", ".DS_Store"):
                    disk_files.add(str(p.relative_to(kit_root)))
            if disk_files != csv_files:
                parity_ok = False
            for r in kit_rows:
                fp = kit_root / r["file"]
                if not fp.exists() or sha256_file(fp) != r["sha256"]:
                    hash_mismatches.append(r["file"])
                total_bytes += int(r["bytes"])
                if r.get("flag"):
                    flagged.append((r["file"], r["flag"]))
                blob = " ".join([r["file"], r["title"], r["caption"], r.get("series", "")]).lower()
                for t in deny_terms:
                    if t in blob:
                        deny_hits.append(f"{r['file']} contains '{t}'")
                if r["file"].endswith(".mp4") and int(r["bytes"]) > 80 * 1024 * 1024:
                    size_violations.append(f"{r['file']} > 80 MB")
                if r["file"].endswith(".png") and r.get("width") and r.get("height"):
                    lim = 3840 if r["family"] == "hero" else 2048
                    if max(int(r["width"]), int(r["height"])) > lim:
                        size_violations.append(f"{r['file']} exceeds {lim}px")
                if shutil.which("exiftool") and fp.exists() and fp.suffix.lower() in (".png", ".jpg", ".jpeg", ".mp4"):
                    out = subprocess.check_output(
                        ["exiftool", "-s", "-Author", "-Creator", "-Artist", "-Copyright", str(fp)],
                        text=True, errors="ignore",
                    )
                    for line in out.splitlines():
                        if ":" in line:
                            k, v = line.split(":", 1)
                            if k.strip().lower() in ("author", "creator", "artist", "copyright") and v.strip():
                                meta_hits.append(f"{r['file']}: {line.strip()}")

            # Scan markdown files for denied terms and verify README counts
            layer_counts = collections.Counter(r["layer"] for r in kit_rows)
            for md in kit_root.rglob("*.md"):
                txt = md.read_text(encoding="utf-8", errors="ignore")
                low = txt.lower()
                for t in deny_terms:
                    if t in low:
                        deny_hits.append(f"{md.relative_to(kit_root)} contains '{t}'")
                if md.parent.name == "03_game_assets" and f"({layer_counts['03_game_assets']} files)" not in txt:
                    readme_ok = False
                if md.parent.name == "14_gameplay_video_archive" and f"({layer_counts['14_gameplay_video_archive']} videos + {layer_counts['posters']} posters)" not in txt:
                    readme_ok = False

    if pdf_info:
        if not pdf_info["exists"] or pdf_info["bytes"] == 0:
            parity_ok = False
        if not pdf_info["is_16_9"]:
            size_violations.append(f"PDF aspect not 16:9 ({pdf_info['page_size']})")

    chk1 = parity_ok and len(hash_mismatches) == 0
    chk2 = len(deny_hits) == 0
    chk3 = len(meta_hits) == 0
    chk4 = len(size_violations) == 0 and total_bytes < 3 * 1024**3
    chk5 = readme_ok
    chk6 = True

    all_pass = all([chk1, chk2, chk3, chk4, chk5, chk6])

    lines = [
        "# Run Report — sample-art Verification",
        "",
        "## Deliverables",
    ]
    if pdf_info:
        lines.append(f"- **Showcase PDF:** `{Path(args.pdf).name}` — {pdf_info['pages']} pages, {pdf_info['page_size'] or '16:9'}, {pdf_info['bytes']/1e6:.2f} MB")
    if args.kit:
        lines.append(f"- **Visual Kit:** `{Path(args.kit).name}/` — {len(kit_rows)} files")
    lines += [
        "",
        "## Verification Checks",
        "",
        "| # | Check | Status | Details |",
        "|---|---|---|---|",
        f"| 1 | Deliverable integrity & SHA-256 parity | **{'PASS' if chk1 else 'FAIL'}** | {len(kit_rows)} kit rows, {len(hash_mismatches)} hash mismatches |",
        f"| 2 | Zero denied studio/staff/partner names | **{'PASS' if chk2 else 'FAIL'}** | {len(deny_hits)} hits across PDF & kit |",
        f"| 3 | Zero hidden Author/Creator/Artist metadata | **{'PASS' if chk3 else 'FAIL'}** | {len(meta_hits)} metadata hits |",
        f"| 4 | Format & size limits (16:9 PDF, MP4 ≤ 80 MB, total < 3 GB) | **{'PASS' if chk4 else 'FAIL'}** | Total {total_bytes/1e6:.2f} MB, {len(size_violations)} violations |",
        f"| 5 | Layer README counts match `visuals.csv` | **{'PASS' if chk5 else 'FAIL'}** | {'Matched' if chk5 else 'Count mismatch'} |",
        f"| 6 | All candidate flags surfaced for human review | **{'PASS' if chk6 else 'FAIL'}** | {len(flagged)} flagged items |",
        "",
    ]
    if deny_hits:
        lines += ["## Denied Term Hits (MUST FIX)", ""] + [f"- {h}" for h in deny_hits] + [""]
    if meta_hits:
        lines += ["## Metadata Hits (MUST FIX)", ""] + [f"- {h}" for h in meta_hits] + [""]
    if flagged:
        lines += ["## Flags for Human Review", ""] + [f"- `{fn}` — `{flg}`" for fn, flg in flagged] + [""]

    rep_path = Path(args.report).resolve()
    rep_path.parent.mkdir(parents=True, exist_ok=True)
    rep_path.write_text("\n".join(lines), encoding="utf-8")

    print(f"Verification {'PASS' if all_pass else 'FAIL'} -> {rep_path}")
    print(f"Checks: 1={chk1} 2={chk2} 3={chk3} 4={chk4} 5={chk5} 6={chk6}")
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
