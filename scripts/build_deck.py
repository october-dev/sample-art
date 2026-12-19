#!/usr/bin/env python3
"""Part 3a: Build a museum-grade 16:9 2D x 3D asset showcase PDF from a deck.json storyboard.

Visual design system:
  - Exact 960 x 540 pt (13.333in x 7.5in) 16:9 widescreen slides
  - Deep navy (#141D33) content & section slides + warm cream (#F6F2EA) overview slide
  - Amber/ochre (#E08B20) eyebrows, rules, arrows, and stage headings
  - Supports cover, overview, section, and 2/3/4/6-panel pipeline slides
  - Supports single images, 2x2/3x3 composite grids, vertical splits, and measured data cards
  - Auto-detects Chrome / Brave / Chromium / Edge for headless PDF printing
  - Strips Creator/Author/Producer PDF metadata cleanly if exiftool is installed
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageOps

FRAME_BG = (14, 22, 41)  # #0E1629


def esc(text: str) -> str:
    return html_lib.escape(str(text or ""), quote=True)


def open_rgb(path: Path, bg=FRAME_BG) -> Image.Image:
    im = Image.open(path)
    if im.mode in ("I;16", "I"):
        arr = np.array(im, dtype=np.float32)
        arr = ((arr - arr.min()) / max(1.0, float(arr.max() - arr.min())) * 255.0).astype(np.uint8)
        im = Image.fromarray(arr, mode="L").convert("RGBA")
    elif im.mode != "RGBA":
        im = im.convert("RGBA")
    canvas = Image.new("RGBA", im.size, bg + (255,))
    canvas.alpha_composite(im)
    return canvas.convert("RGB")


def prepare_single_plate(src: Path, plates_dir: Path, idx: int, max_dim: int = 1400, preserve_alpha: bool = False) -> Path:
    if preserve_alpha:
        dst = plates_dir / f"plate_{idx:03d}.png"
        im = Image.open(src).convert("RGBA")
        if max(im.size) > max_dim:
            im.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        im.save(dst, format="PNG")
        return dst
    dst = plates_dir / f"plate_{idx:03d}.jpg"
    im = open_rgb(src, bg=FRAME_BG)
    if max(im.size) > max_dim:
        im.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    im.save(dst, format="JPEG", quality=91, subsampling=0)
    return dst


def prepare_grid_plate(paths: list[Path], plates_dir: Path, idx: int, cols: int = 2, contain: bool = False) -> Path:
    n = len(paths)
    rows = max(1, (n + cols - 1) // cols)
    cell = 280 if cols <= 2 else 190
    pad = 10
    W = cols * cell + (cols + 1) * pad
    H = rows * cell + (rows + 1) * pad
    tile_bg = (21, 31, 54)
    canvas = Image.new("RGB", (W, H), FRAME_BG)
    for i, p in enumerate(paths[: cols * rows]):
        r, c = divmod(i, cols)
        x = pad + c * (cell + pad)
        y = pad + r * (cell + pad)
        im = open_rgb(p, bg=tile_bg)
        if contain:
            im.thumbnail((cell - 16, cell - 16), Image.Resampling.LANCZOS)
            tile = Image.new("RGB", (cell, cell), tile_bg)
            tile.paste(im, ((cell - im.width) // 2, (cell - im.height) // 2))
            canvas.paste(tile, (x, y))
        else:
            im = ImageOps.fit(im, (cell, cell), Image.Resampling.LANCZOS)
            canvas.paste(im, (x, y))
    dst = plates_dir / f"plate_{idx:03d}_grid.jpg"
    canvas.save(dst, format="JPEG", quality=91, subsampling=0)
    return dst


def prepare_vsplit_plate(top_p: Path, bot_p: Path, plates_dir: Path, idx: int, contain: bool = True) -> Path:
    W, H, gap = 560, 580, 10
    h1 = (H - gap) // 2
    h2 = H - gap - h1
    canvas = Image.new("RGB", (W, H), FRAME_BG)
    for p, y0, hh in [(top_p, 0, h1), (bot_p, h1 + gap, h2)]:
        im = open_rgb(p, bg=FRAME_BG)
        if contain:
            im.thumbnail((W - 10, hh - 8), Image.Resampling.LANCZOS)
            tile = Image.new("RGB", (W, hh), FRAME_BG)
            tile.paste(im, ((W - im.width) // 2, (hh - im.height) // 2))
            canvas.paste(tile, (0, y0))
        else:
            canvas.paste(ImageOps.fit(im, (W, hh), Image.Resampling.LANCZOS), (0, y0))
    dst = plates_dir / f"plate_{idx:03d}_vsplit.jpg"
    canvas.save(dst, format="JPEG", quality=91, subsampling=0)
    return dst


def find_display_font_css() -> str:
    """Emit @font-face rules for crisp local fonts if available, plus cross-OS fallback stack."""
    rules = []
    cond_candidates = [
        "/System/Library/Fonts/Supplemental/DIN Condensed Bold.ttf",
        "/usr/share/fonts/truetype/oswald/Oswald-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf",
        "C:/Windows/Fonts/impact.ttf",
    ]
    for fp in cond_candidates:
        if Path(fp).exists():
            rules.append(f"@font-face {{ font-family: 'SampleDisplay'; src: url('{Path(fp).resolve().as_uri()}'); font-weight: 700; }}")
            break
    sans_candidates = [
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for fp in sans_candidates:
        if Path(fp).exists():
            rules.append(f"@font-face {{ font-family: 'SampleBody'; src: url('{Path(fp).resolve().as_uri()}'); font-weight: 400; }}")
            break
    return "\n  ".join(rules)


def find_browser() -> Optional[str]:
    env_b = os.environ.get("SAMPLE_ART_BROWSER")
    if env_b and Path(env_b).exists():
        return env_b
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        shutil.which("google-chrome"),
        shutil.which("google-chrome-stable"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
        shutil.which("brave-browser"),
        shutil.which("msedge"),
    ]
    if platform.system() == "Windows":
        candidates.extend([
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
        ])
    for c in candidates:
        if c and Path(c).exists():
            return str(c)
    return None


def arrow_svg() -> str:
    return (
        '<div class="arrow"><svg width="26" height="16" viewBox="0 0 26 16" fill="none" '
        'xmlns="http://www.w3.org/2000/svg"><path d="M1 8H22M22 8L15.5 2.5M22 8L15.5 13.5" '
        'stroke="#E08B20" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg></div>'
    )


def resolve_path(p_str: str, base_dir: Path) -> Path:
    p = Path(p_str)
    if p.is_absolute():
        return p
    return (base_dir / p).resolve()


def build_html(deck: dict, base_dir: Path, plates_dir: Path) -> str:
    plate_counter = [0]

    def next_plate(src_str: str, max_dim: int = 1400, preserve_alpha: bool = False) -> str:
        if not src_str:
            return ""
        src = resolve_path(src_str, base_dir)
        if not src.exists():
            return ""
        plate_counter[0] += 1
        out_p = prepare_single_plate(src, plates_dir, plate_counter[0], max_dim=max_dim, preserve_alpha=preserve_alpha)
        return out_p.resolve().as_uri()

    def next_panel_visual(panel: dict) -> str:
        if panel.get("data_card"):
            dc = panel["data_card"]
            rows_html = "".join(
                f'<tr><td>{esc(r[0])}</td><td class="val">{esc(r[1])}</td></tr>'
                for r in dc.get("rows", [])
            )
            snip = f'<div class="data-snippet">{esc(dc["snippet"])}</div>' if dc.get("snippet") else ""
            return (
                '<div class="data-card">'
                f'<div><div class="data-kicker">{esc(dc.get("kicker", "MEASURED INVENTORY"))}</div>'
                f'<table class="data-table">{rows_html}</table></div>{snip}</div>'
            )
        if panel.get("grid"):
            ps = [resolve_path(x, base_dir) for x in panel["grid"] if resolve_path(x, base_dir).exists()]
            if ps:
                plate_counter[0] += 1
                cols = int(panel.get("grid_cols", 2 if len(ps) <= 4 else 3))
                out_p = prepare_grid_plate(ps, plates_dir, plate_counter[0], cols=cols, contain=bool(panel.get("grid_contain", False)))
                return f'<img src="{out_p.resolve().as_uri()}" class="img-contain" />'
        if panel.get("vsplit") and len(panel["vsplit"]) >= 2:
            p1 = resolve_path(panel["vsplit"][0], base_dir)
            p2 = resolve_path(panel["vsplit"][1], base_dir)
            if p1.exists() and p2.exists():
                plate_counter[0] += 1
                out_p = prepare_vsplit_plate(p1, p2, plates_dir, plate_counter[0], contain=bool(panel.get("vsplit_contain", True)))
                return f'<img src="{out_p.resolve().as_uri()}" class="img-contain" />'
        img_uri = next_plate(panel.get("image", ""), max_dim=1100)
        fit = panel.get("fit", "contain")
        if img_uri:
            return f'<img src="{img_uri}" class="img-{esc(fit)}" />'
        return '<div class="empty-box">No image</div>'

    slides = deck.get("slides", [])
    total = len(slides)
    sections_html = []

    for s_idx, s in enumerate(slides, start=1):
        stype = s.get("type", "pipeline")
        pnum = f"{s_idx:02d} / {total:02d}"

        if stype == "cover":
            top_u = next_plate(s.get("top_image", ""), max_dim=1280)
            bot_u = next_plate(s.get("bottom_image", ""), max_dim=1280)
            crest_u = next_plate(s.get("crest", ""), max_dim=256, preserve_alpha=True)
            meta_lines = "<br/>".join(esc(x) for x in s.get("meta_lines", []))
            crest_block = ""
            if crest_u or meta_lines:
                c_img = f'<img src="{crest_u}" />' if crest_u else ""
                crest_block = f'<div class="cover-crest">{c_img}<div class="cover-crest-meta">{meta_lines}</div></div>'
            t_left = esc(s.get("title_left", "2D"))
            t_right = esc(s.get("title_right", "3D"))
            top_fit = esc(s.get("top_fit", "cover"))
            bot_fit = esc(s.get("bottom_fit", "contain"))
            sections_html.append(
                f'''<section class="slide cover">
  <div class="cover-left">
    <div class="eyebrow">{esc(s.get("eyebrow", "2D AND 3D ASSET EXAMPLES"))}</div>
    <div class="cover-title">{t_left} <span class="amp">&times;</span> {t_right}</div>
    <div class="accent-rule"></div>
    <div class="cover-sub">{esc(s.get("subtitle", ""))}</div>
    {crest_block}
  </div>
  <div class="cover-right">
    <div class="cover-half"><img class="img-{top_fit}" src="{top_u}" /></div>
    <div class="cover-half"><img class="img-{bot_fit}" src="{bot_u}" /></div>
  </div>
</section>'''
            )

        elif stype == "overview":
            cards_html = []
            for c in s.get("cards", [])[:3]:
                stat_html = ""
                if c.get("stat"):
                    stat_html = f'<div class="card-stat">{esc(c["stat"]).replace(chr(10), "<br/>")}</div>'
                cards_html.append(
                    f'''<div class="card-white">
      <div class="card-num">{esc(c.get("num", ""))}</div>
      <div class="card-head">{esc(c.get("heading", ""))}</div>
      <div class="card-body">{esc(c.get("body", ""))}</div>
      {stat_html}
    </div>'''
                )
            sections_html.append(
                f'''<section class="slide light-slide">
  <div class="eyebrow">{esc(s.get("eyebrow", "THREE WAYS 2D AND 3D MEET"))}</div>
  <div class="light-title">{esc(s.get("title", "ONE ASSET, THREE PIPELINES"))}</div>
  <div class="accent-rule"></div>
  <div class="cards-3">{"".join(cards_html)}</div>
</section>'''
            )

        elif stype == "section":
            img_u = next_plate(s.get("image", ""), max_dim=1360)
            fit = s.get("fit", "cover")
            framed = bool(s.get("framed", False))
            r_cls = "section-right ui-frame" if framed else ("section-right contain-clean" if fit == "contain" else "section-right")
            title_html = esc(s.get("title", "")).replace("\n", "<br/>")
            sub_html = f'<div class="section-sub">{esc(s["subtitle"])}</div>' if s.get("subtitle") else ""
            sections_html.append(
                f'''<section class="slide section-slide">
  <div class="section-left">
    <div class="eyebrow">{esc(s.get("eyebrow", ""))}</div>
    <div class="section-title">{title_html}</div>
    <div class="accent-rule"></div>
    {sub_html}
  </div>
  <div class="{r_cls}"><img src="{img_u}" /></div>
</section>'''
            )

        else:  # pipeline
            panels = s.get("panels", [])
            use_arrows = bool(s.get("arrows", True))
            six_cls = " six-panel" if len(panels) >= 5 else ""
            gap_style = ' style="gap:18px;"' if (not use_arrows and len(panels) <= 4) else ""
            parts = []
            for p_idx, p in enumerate(panels):
                if p_idx > 0:
                    if p.get("divider_before"):
                        parts.append('<div class="vdiv"></div>')
                    elif use_arrows and p.get("arrow_before", True):
                        parts.append(arrow_svg())
                vis = next_panel_visual(p)
                parts.append(
                    f'''<div class="stage">
      <div class="frame">{vis}</div>
      <div class="stage-label">{esc(p.get("label", ""))}</div>
      <div class="stage-cap">{esc(p.get("caption", ""))}</div>
    </div>'''
                )
            sections_html.append(
                f'''<section class="slide content-slide">
  <div class="slide-head">
    <div class="eyebrow">{esc(s.get("eyebrow", ""))}</div>
    <div class="slide-title">{esc(s.get("title", ""))}</div>
    <div class="accent-rule"></div>
  </div>
  <div class="pipeline{six_cls}"{gap_style}>{"".join(parts)}</div>
  <div class="footer">
    <span>{esc(s.get("footer", ""))}</span>
    <span class="pnum">{pnum}</span>
  </div>
</section>'''
            )

    font_css = find_display_font_css()
    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{esc(deck.get("title", "2D and 3D Asset Examples"))}</title>
<style>
  {font_css}
  @page {{ size: 13.333in 7.5in; margin: 0; }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }}
  body {{ background: #141D33; font-family: 'SampleBody', 'DM Sans', 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; color: #FFFFFF; }}
  .slide {{ width: 1280px; height: 720px; position: relative; overflow: hidden; page-break-after: always; break-after: page; background: #141D33; }}
  .slide:last-child {{ page-break-after: auto; break-after: auto; }}
  .eyebrow {{ font-family: 'SampleDisplay', 'DIN Condensed', 'Oswald', 'Impact', 'Arial Narrow', sans-serif; font-size: 19px; letter-spacing: 0.08em; color: #E08B20; text-transform: uppercase; margin-bottom: 10px; }}
  .accent-rule {{ width: 96px; height: 3px; background: #E08B20; margin: 18px 0 24px 0; }}
  .cover {{ display: flex; }}
  .cover-left {{ width: 50%; height: 100%; background: #141D33; padding: 0 64px 0 84px; display: flex; flex-direction: column; justify-content: center; position: relative; }}
  .cover-right {{ width: 50%; height: 100%; display: flex; flex-direction: column; background: #0D1322; }}
  .cover-half {{ width: 100%; height: 50%; display: flex; align-items: center; justify-content: center; overflow: hidden; background: #0E1629; }}
  .cover-half img.img-cover {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
  .cover-half img.img-contain {{ max-width: 100%; max-height: 100%; object-fit: contain; display: block; }}
  .cover-title {{ font-family: 'SampleDisplay', 'DIN Condensed', 'Oswald', 'Impact', 'Arial Narrow', sans-serif; font-size: 92px; line-height: 0.94; letter-spacing: 0.015em; color: #FFFFFF; text-transform: uppercase; }}
  .cover-title .amp {{ color: #E08B20; margin: 0 6px; }}
  .cover-sub {{ font-size: 21px; line-height: 1.45; color: #CBD4E4; max-width: 470px; }}
  .cover-crest {{ position: absolute; bottom: 44px; left: 84px; display: flex; align-items: center; gap: 14px; }}
  .cover-crest img {{ width: 44px; height: 44px; opacity: 0.92; }}
  .cover-crest-meta {{ font-size: 13px; color: #7D8DA8; line-height: 1.38; }}
  .light-slide {{ background: #F6F2EA; color: #141D33; padding: 76px 84px 64px 84px; display: flex; flex-direction: column; }}
  .light-slide .eyebrow {{ color: #A85D0E; font-size: 18px; margin-bottom: 6px; }}
  .light-title {{ font-family: 'SampleDisplay', 'DIN Condensed', 'Oswald', 'Impact', 'Arial Narrow', sans-serif; font-size: 56px; line-height: 0.98; color: #141D33; text-transform: uppercase; letter-spacing: 0.015em; }}
  .light-slide .accent-rule {{ width: 108px; margin: 16px 0 38px 0; }}
  .cards-3 {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 24px; flex: 1; }}
  .card-white {{ background: #FFFFFF; border-top: 4px solid #D9851A; padding: 34px 32px 30px 32px; display: flex; flex-direction: column; }}
  .card-num {{ font-family: 'SampleDisplay', 'DIN Condensed', 'Oswald', 'Impact', sans-serif; font-size: 86px; line-height: 0.92; color: #AE5C0A; margin-bottom: 14px; }}
  .card-head {{ font-family: 'SampleDisplay', 'DIN Condensed', 'Oswald', 'Impact', sans-serif; font-size: 30px; line-height: 1.05; color: #141D33; text-transform: uppercase; margin-bottom: 14px; letter-spacing: 0.015em; }}
  .card-body {{ font-size: 17px; line-height: 1.5; color: #465062; }}
  .card-stat {{ margin-top: auto; padding-top: 16px; border-top: 1px solid #ECE7DC; font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 12.5px; color: #7D6A52; }}
  .section-slide {{ display: flex; }}
  .section-left {{ width: 37.5%; height: 100%; background: #141D33; padding: 0 46px 0 84px; display: flex; flex-direction: column; justify-content: center; }}
  .section-title {{ font-family: 'SampleDisplay', 'DIN Condensed', 'Oswald', 'Impact', sans-serif; font-size: 74px; line-height: 0.95; color: #FFFFFF; text-transform: uppercase; letter-spacing: 0.015em; }}
  .section-sub {{ font-size: 16px; line-height: 1.48; color: #A9B6CC; margin-top: 6px; }}
  .section-right {{ width: 62.5%; height: 100%; background: #0D121E; display: flex; align-items: center; justify-content: center; overflow: hidden; }}
  .section-right img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
  .section-right.contain-clean {{ background: #0D121E; padding: 18px 20px; }}
  .section-right.contain-clean img {{ width: 100%; height: auto; max-height: 100%; object-fit: contain; }}
  .section-right.ui-frame {{ background: #0E1526; padding: 28px 34px; }}
  .section-right.ui-frame img {{ width: 100%; height: auto; max-height: 100%; object-fit: contain; border: 1px solid #2A3856; box-shadow: 0 18px 42px rgba(0,0,0,0.45); }}
  .content-slide {{ padding: 64px 84px 44px 84px; display: flex; flex-direction: column; }}
  .slide-head .eyebrow {{ font-size: 17px; margin-bottom: 6px; }}
  .slide-title {{ font-family: 'SampleDisplay', 'DIN Condensed', 'Oswald', 'Impact', sans-serif; font-size: 56px; line-height: 0.96; color: #FFFFFF; text-transform: uppercase; letter-spacing: 0.015em; }}
  .slide-head .accent-rule {{ width: 104px; margin: 14px 0 26px 0; }}
  .pipeline {{ display: flex; align-items: flex-start; flex: 1; gap: 10px; }}
  .stage {{ flex: 1; display: flex; flex-direction: column; min-width: 0; }}
  .frame {{ width: 100%; height: 318px; background: #0E1629; border: 1px solid #2A3856; display: flex; align-items: center; justify-content: center; overflow: hidden; position: relative; }}
  .frame img.img-contain {{ max-width: 100%; max-height: 100%; object-fit: contain; display: block; }}
  .frame img.img-cover {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
  .stage-label {{ font-family: 'SampleDisplay', 'DIN Condensed', 'Oswald', 'Impact', sans-serif; font-size: 20px; letter-spacing: 0.05em; color: #E08B20; text-transform: uppercase; margin-top: 14px; margin-bottom: 4px; }}
  .stage-cap {{ font-size: 14.5px; line-height: 1.38; color: #CFD7E6; }}
  .arrow {{ height: 318px; display: flex; align-items: center; justify-content: center; flex: 0 0 28px; }}
  .vdiv {{ width: 1px; height: 318px; background: #2A3856; margin: 0 10px; flex: 0 0 1px; }}
  .pipeline.six-panel {{ gap: 6px; }}
  .pipeline.six-panel .arrow {{ flex: 0 0 22px; height: 312px; }}
  .pipeline.six-panel .vdiv {{ margin: 0 8px; height: 312px; }}
  .pipeline.six-panel .frame {{ height: 312px; }}
  .pipeline.six-panel .stage-label {{ font-size: 18px; }}
  .pipeline.six-panel .stage-cap {{ font-size: 13px; }}
  .data-card {{ width: 100%; height: 100%; padding: 15px 14px; background: #0C1324; display: flex; flex-direction: column; justify-content: space-between; font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; }}
  .data-kicker {{ font-size: 9.8px; color: #E08B20; letter-spacing: 0.07em; text-transform: uppercase; margin-bottom: 6px; }}
  .data-table {{ width: 100%; border-collapse: collapse; font-size: 10.4px; color: #CFD7E6; }}
  .data-table tr {{ border-bottom: 1px solid #1E2B47; }}
  .data-table td {{ padding: 5px 0; }}
  .data-table td.val {{ text-align: right; color: #FFFFFF; font-weight: 700; }}
  .data-snippet {{ margin-top: 8px; padding: 8px 9px; background: #141E36; border-left: 2px solid #E08B20; font-size: 8.8px; line-height: 1.48; color: #9EB0CF; white-space: pre; overflow: hidden; }}
  .empty-box {{ color: #5C6D8A; font-size: 13px; }}
  .footer {{ margin-top: auto; padding-top: 10px; display: flex; justify-content: space-between; align-items: center; font-size: 12.5px; font-style: italic; color: #7D8DA8; }}
  .footer .pnum {{ font-style: normal; font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 11px; color: #5C6D8A; }}
</style>
</head>
<body>
{chr(10).join(sections_html)}
</body>
</html>
'''


def main() -> int:
    ap = argparse.ArgumentParser(description="Part 3a: Build 16:9 2D x 3D Asset Showcase PDF from deck.json.")
    ap.add_argument("deck_json", help="Path to deck.json storyboard")
    ap.add_argument("--out", required=True, help="Output PDF path")
    ap.add_argument("--html-out", help="Optional path to keep intermediate HTML")
    ap.add_argument("--browser", help="Explicit path to Chrome/Brave/Chromium/Edge binary")
    args = ap.parse_args()

    deck_path = Path(args.deck_json).resolve()
    deck = json.loads(deck_path.read_text(encoding="utf-8"))
    out_pdf = Path(args.out).resolve()
    out_pdf.parent.mkdir(parents=True, exist_ok=True)

    plates_dir = out_pdf.parent / f".plates_{out_pdf.stem}"
    if plates_dir.exists():
        shutil.rmtree(plates_dir)
    plates_dir.mkdir(parents=True, exist_ok=True)

    html_content = build_html(deck, deck_path.parent, plates_dir)
    html_path = Path(args.html_out).resolve() if args.html_out else (plates_dir / "deck.html")
    html_path.write_text(html_content, encoding="utf-8")

    browser = args.browser or find_browser()
    if not browser:
        print(f"ERROR: No headless Chromium/Chrome/Brave/Edge found. HTML written to {html_path}.", file=sys.stderr)
        return 3

    cmd = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        "--allow-file-access-from-files",
        "--no-pdf-header-footer",
        f"--print-to-pdf={out_pdf}",
        html_path.resolve().as_uri(),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0 or not out_pdf.exists():
        print(f"ERROR: browser PDF export failed (code {res.returncode}):\n{res.stderr[-500:]}", file=sys.stderr)
        return 4

    # Strip Creator/Author/Producer metadata if exiftool is available
    if shutil.which("exiftool"):
        subprocess.run(
            ["exiftool", "-overwrite_original", "-Creator=", "-Author=", "-Producer=", str(out_pdf)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    if not args.html_out:
        shutil.rmtree(plates_dir, ignore_errors=True)

    print(f"Built PDF: {out_pdf} ({out_pdf.stat().st_size / 1e6:.2f} MB, {len(deck.get('slides', []))} slides)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
