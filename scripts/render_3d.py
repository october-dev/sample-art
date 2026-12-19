#!/usr/bin/env python3
"""Studio 3-point clay & wireframe 3D mesh renderer for sample-art.

Supports:
  - Unreal Engine 4/5 StaticMesh .uasset (FMeshDescription compressed bulk data)
  - Wavefront .obj (triangles, quads, n-gons)
  - Binary and ASCII .stl
  - ASCII .ply

Dependencies: numpy, Pillow. Zero external 3D engine or network calls required.
"""

from __future__ import annotations

import argparse
import io
import math
import struct
import zlib
from pathlib import Path
from typing import Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw

UE_CHUNK_SIG = struct.pack("<QQ", 0x9E2A83C1, 131072)


class _BinReader:
    def __init__(self, b: bytes):
        self.b = b
        self.o = 0

    def i32(self) -> int:
        v = struct.unpack_from("<i", self.b, self.o)[0]
        self.o += 4
        return v

    def bitarray(self) -> Tuple[int, np.ndarray]:
        n = self.i32()
        words = (n + 31) // 32
        arr = np.frombuffer(self.b, dtype="<u4", count=words, offset=self.o)
        self.o += words * 4
        bits = np.unpackbits(arr.view(np.uint8), bitorder="little")[:n]
        return n, bits


def extract_ue_compressed_chunks(data: bytes) -> list[bytes]:
    """Extract all Unreal 128KB zlib compressed bulk blobs from a .uasset byte buffer."""
    results: list[bytes] = []
    pos = 0
    while True:
        idx = data.find(UE_CHUNK_SIG, pos)
        if idx == -1:
            break
        try:
            _, uncomp_total = struct.unpack_from("<QQ", data, idx + 16)
            if uncomp_total <= 0 or uncomp_total > 250_000_000:
                pos = idx + 8
                continue
            n_chunks = (uncomp_total + 131071) // 131072
            chunks = [
                struct.unpack_from("<QQ", data, idx + 32 + 16 * i)
                for i in range(n_chunks)
            ]
            off = idx + 32 + 16 * n_chunks
            out = bytearray()
            for cs, us in chunks:
                dec = zlib.decompress(data[off : off + cs])
                if len(dec) != us:
                    raise ValueError("chunk size mismatch")
                out.extend(dec)
                off += cs
            results.append(bytes(out))
            pos = off
        except Exception:
            pos = idx + 8
    return results


def parse_ue_fmesh_blob(blob: bytes) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    """Parse UE 4.25-5.x FMeshDescription raw bytes into (verts[N,3], tris[M,3])."""
    if blob.startswith(b"\x89PNG"):
        return None
    pm = blob.find(b"\x0a\x00\x00\x00Position \x00")
    hdr_len = 14
    if pm == -1:
        pm = blob.find(b"\x09\x00\x00\x00Position\x00")
        hdr_len = 13
    if pm == -1:
        return None
    try:
        r = _BinReader(blob)
        _, _ = r.bitarray()  # Vertices
        vin, vibits = r.bitarray()  # VertexInstances
        n_vi_active = int(vibits.sum())
        vi_vids = np.frombuffer(blob, dtype="<i4", count=n_vi_active, offset=r.o)
        vi_to_v = np.full(vin, -1, dtype=np.int32)
        vi_to_v[vibits == 1] = vi_vids

        off = pm + hdr_len
        _, _, _, _, acnt = struct.unpack_from("<iiiii", blob, off)
        verts = np.frombuffer(blob, dtype="<f4", count=acnt * 3, offset=off + 20).reshape(-1, 3).copy()

        tri_count_end, _ = struct.unpack_from("<ii", blob, len(blob) - 8)
        if tri_count_end <= 0 or tri_count_end > 5_000_000:
            return None
        words = (tri_count_end + 31) // 32
        for guess_active in range(tri_count_end, -1, -1):
            cand = len(blob) - 8 - guess_active * 16 - words * 4 - 4
            if cand < 0:
                break
            if struct.unpack_from("<i", blob, cand)[0] == tri_count_end:
                tr = _BinReader(blob)
                tr.o = cand
                _, tbits = tr.bitarray()
                if int(tbits.sum()) == guess_active:
                    tdata = np.frombuffer(blob, dtype="<i4", count=guess_active * 4, offset=tr.o).reshape(-1, 4)
                    tris_v = vi_to_v[tdata[:, :3]].copy()
                    valid = (tris_v >= 0).all(axis=1) & (tris_v < len(verts)).all(axis=1)
                    tris_v = tris_v[valid]
                    if len(tris_v) > 0:
                        return verts, tris_v
    except Exception:
        return None
    return None


def load_ue_uasset_mesh(data: bytes) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    for blob in extract_ue_compressed_chunks(data):
        parsed = parse_ue_fmesh_blob(blob)
        if parsed is not None:
            return parsed
    return None


def load_obj_bytes(data: bytes) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    verts: list[tuple[float, float, float]] = []
    tris: list[tuple[int, int, int]] = []
    for raw in data.decode("utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("v "):
            parts = line.split()
            if len(parts) >= 4:
                verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
        elif line.startswith("f "):
            parts = line.split()[1:]
            idxs = []
            nv = len(verts)
            for tok in parts:
                vi_str = tok.split("/")[0]
                if not vi_str:
                    continue
                vi = int(vi_str)
                idxs.append(vi - 1 if vi > 0 else nv + vi)
            for k in range(1, len(idxs) - 1):
                tris.append((idxs[0], idxs[k], idxs[k + 1]))
    if not verts or not tris:
        return None
    v_arr = np.asarray(verts, dtype=np.float32)
    # OBJ convention is typically Y-up -> convert to Z-up to match renderer
    v_arr = v_arr[:, [0, 2, 1]].copy()
    v_arr[:, 1] = -v_arr[:, 1]
    t_arr = np.asarray(tris, dtype=np.int32)
    valid = (t_arr >= 0).all(axis=1) & (t_arr < len(v_arr)).all(axis=1)
    return v_arr, t_arr[valid]


def load_stl_bytes(data: bytes) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    if len(data) >= 84:
        ntri = struct.unpack_from("<I", data, 80)[0]
        if 84 + ntri * 50 == len(data) and ntri > 0:
            raw = np.frombuffer(data, dtype=np.uint8, offset=84).reshape(ntri, 50)
            pts = raw[:, 12:48].copy().view("<f4").reshape(ntri * 3, 3)
            tris = np.arange(ntri * 3, dtype=np.int32).reshape(ntri, 3)
            return pts, tris
    # ASCII STL fallback
    verts = []
    for raw in data.decode("utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if line.startswith("vertex "):
            p = line.split()
            if len(p) >= 4:
                verts.append((float(p[1]), float(p[2]), float(p[3])))
    if len(verts) >= 3:
        n = (len(verts) // 3) * 3
        return np.asarray(verts[:n], dtype=np.float32), np.arange(n, dtype=np.int32).reshape(-1, 3)
    return None


def load_ply_bytes(data: bytes) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    try:
        head_end = data.find(b"end_header\n")
        if head_end == -1:
            return None
        header = data[:head_end].decode("utf-8", errors="ignore")
        if "format ascii" not in header:
            return None
        nv = nf = 0
        for line in header.splitlines():
            if line.startswith("element vertex "):
                nv = int(line.split()[-1])
            elif line.startswith("element face "):
                nf = int(line.split()[-1])
        body = data[head_end + len(b"end_header\n") :].decode("utf-8", errors="ignore").splitlines()
        verts = []
        for l in body[:nv]:
            p = l.split()
            verts.append((float(p[0]), float(p[1]), float(p[2])))
        tris = []
        for l in body[nv : nv + nf]:
            p = [int(x) for x in l.split()]
            cnt = p[0]
            idxs = p[1 : 1 + cnt]
            for k in range(1, len(idxs) - 1):
                tris.append((idxs[0], idxs[k], idxs[k + 1]))
        if not verts or not tris:
            return None
        return np.asarray(verts, dtype=np.float32), np.asarray(tris, dtype=np.int32)
    except Exception:
        return None


def load_mesh_bytes(ext: str, data: bytes) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    ext = ext.lstrip(".").lower()
    if ext == "uasset":
        return load_ue_uasset_mesh(data)
    if ext == "obj":
        return load_obj_bytes(data)
    if ext == "stl":
        return load_stl_bytes(data)
    if ext == "ply":
        return load_ply_bytes(data)
    return None


def make_studio_bg(width: int, height: int, dark=(14, 22, 41), mid=(36, 46, 68)) -> Image.Image:
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    dx = (xx - width * 0.5) / (width * 0.55)
    dy = (yy - height * 0.45) / (height * 0.58)
    r = np.clip(1.0 - np.sqrt(dx * dx + dy * dy), 0.0, 1.0) ** 1.45
    img = np.zeros((height, width, 3), dtype=np.float32)
    for c in range(3):
        img[:, :, c] = dark[c] + (mid[c] - dark[c]) * r
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")


def render_mesh_view(
    verts: np.ndarray,
    tris: np.ndarray,
    yaw_deg: float = 25.0,
    pitch_deg: float = -14.0,
    width: int = 760,
    height: int = 760,
    ssaa: int = 2,
    wireframe: bool = False,
    clay_tint: Tuple[int, int, int] = (190, 192, 198),
    bg_dark: Tuple[int, int, int] = (14, 22, 41),
    bg_mid: Tuple[int, int, int] = (36, 46, 68),
    transparent_bg: bool = False,
    max_tris: int = 120_000,
) -> Image.Image:
    """Render a 3-point studio clay or amber-wireframe view of (verts, tris)."""
    if len(tris) > max_tris:
        step = max(1, len(tris) // max_tris)
        tris = tris[::step]

    W, H = width * ssaa, height * ssaa
    mn, mx = verts.min(axis=0), verts.max(axis=0)
    v = verts - (mn + mx) * 0.5

    yaw = math.radians(yaw_deg)
    pitch = math.radians(pitch_deg)
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)

    x1 = v[:, 0] * cy - v[:, 1] * sy
    y1 = v[:, 0] * sy + v[:, 1] * cy
    z1 = v[:, 2]

    y2 = y1 * cp - z1 * sp
    z2 = y1 * sp + z1 * cp
    x2 = x1

    span = max(float(np.max(np.abs(np.column_stack([x2, z2]))) * 2.0), 1e-3)
    cam_d = span * 3.0
    z_cam = np.maximum(cam_d - y2, 1e-3)
    fov_scale = (min(W, H) * 0.44) * cam_d / (span * 0.52)
    px = W * 0.5 + (x2 / z_cam) * fov_scale
    py = H * 0.5 - (z2 / z_cam) * fov_scale

    min_x, max_x = float(px.min()), float(px.max())
    min_y, max_y = float(py.min()), float(py.max())
    cur_w = max(max_x - min_x, 1.0)
    cur_h = max(max_y - min_y, 1.0)
    fit = min((W * 0.84) / cur_w, (H * 0.84) / cur_h)
    px = (px - (min_x + max_x) * 0.5) * fit + W * 0.5
    py = (py - (min_y + max_y) * 0.5) * fit + H * 0.5

    P = np.column_stack([x2, z2, y2])
    v0 = P[tris[:, 0]]
    v1 = P[tris[:, 1]]
    v2 = P[tris[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    fn_len = np.linalg.norm(fn, axis=1, keepdims=True)
    fn_unit = fn / np.maximum(fn_len, 1e-8)

    cents = (v0 + v1 + v2) / 3.0
    if float(np.mean(np.sum(fn_unit * cents, axis=1))) < 0:
        fn_unit = -fn_unit

    vnorm = np.zeros_like(P)
    fn_orient = fn_unit * fn_len
    np.add.at(vnorm, tris[:, 0], fn_orient)
    np.add.at(vnorm, tris[:, 1], fn_orient)
    np.add.at(vnorm, tris[:, 2], fn_orient)
    vnorm /= np.maximum(np.linalg.norm(vnorm, axis=1, keepdims=True), 1e-8)

    sn = vnorm[tris[:, 0]] + vnorm[tris[:, 1]] + vnorm[tris[:, 2]]
    sn /= np.maximum(np.linalg.norm(sn, axis=1, keepdims=True), 1e-8)
    N = 0.84 * sn + 0.16 * fn_unit
    N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-8)

    N_lit = np.where((N[:, 2] < 0)[:, None], -N, N)

    L_key = np.array([-0.46, 0.62, 0.64], dtype=np.float32)
    L_key /= np.linalg.norm(L_key)
    L_fill = np.array([0.74, 0.12, 0.48], dtype=np.float32)
    L_fill /= np.linalg.norm(L_fill)
    V = np.array([0.0, 0.0, 1.0], dtype=np.float32)

    diff_key = np.clip(np.dot(N_lit, L_key) * 0.54 + 0.46, 0.0, 1.0) ** 1.38
    diff_fill = np.clip(np.dot(N_lit, L_fill), 0.0, 1.0)
    H_key = L_key + V
    H_key /= np.linalg.norm(H_key)
    spec = np.clip(np.dot(N_lit, H_key), 0.0, 1.0) ** 26.0
    fres = (1.0 - np.clip(np.abs(N_lit[:, 2]), 0.0, 1.0)) ** 2.5
    rim_dir = np.clip(np.dot(N_lit, np.array([0.48, 0.68, 0.2], dtype=np.float32)), 0.0, 1.0)
    h_span = max(1e-3, float(cents[:, 1].max() - cents[:, 1].min()))
    h_norm = np.clip((cents[:, 1] - cents[:, 1].min()) / h_span, 0.0, 1.0)
    ao = 0.76 + 0.24 * h_norm

    base_col = np.array(clay_tint, dtype=np.float32) / 255.0
    col = (
        base_col * (0.14 + 0.80 * diff_key[:, None]) * ao[:, None]
        + np.array([0.44, 0.54, 0.72], dtype=np.float32) * (0.19 * diff_fill[:, None])
        + np.array([1.0, 0.96, 0.90], dtype=np.float32) * (0.15 * spec[:, None])
        + np.array([0.94, 0.76, 0.52], dtype=np.float32) * (0.28 * fres[:, None] * (0.30 + 0.70 * rim_dir[:, None]))
    )
    if wireframe:
        col = col * 0.68
    rgb = np.clip(col * 255.0, 0, 255).astype(np.uint8)

    depth = (v0[:, 2] + v1[:, 2] + v2[:, 2]) / 3.0
    order = np.argsort(depth)

    if transparent_bg:
        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    else:
        canvas = make_studio_bg(W, H, bg_dark, bg_mid).convert("RGBA")
    draw = ImageDraw.Draw(canvas)

    sx0, sy0 = px[tris[order, 0]], py[tris[order, 0]]
    sx1, sy1 = px[tris[order, 1]], py[tris[order, 1]]
    sx2, sy2 = px[tris[order, 2]], py[tris[order, 2]]
    cr, cg, cb = rgb[order, 0], rgb[order, 1], rgb[order, 2]
    wire_col = (224, 146, 42, 235) if wireframe else None

    for i in range(len(order)):
        poly = [
            (float(sx0[i]), float(sy0[i])),
            (float(sx1[i]), float(sy1[i])),
            (float(sx2[i]), float(sy2[i])),
        ]
        fill = (int(cr[i]), int(cg[i]), int(cb[i]), 255)
        if wireframe:
            draw.polygon(poly, fill=fill, outline=wire_col)
        else:
            draw.polygon(poly, fill=fill)

    if ssaa > 1:
        canvas = canvas.resize((width, height), Image.Resampling.LANCZOS)
    return canvas if transparent_bg else canvas.convert("RGB")


def render_turnaround(
    verts: np.ndarray,
    tris: np.ndarray,
    views=((25.0, -12.0), (-55.0, -12.0)),
    width: int = 1080,
    height: int = 720,
    bg_dark=(13, 18, 30),
    bg_mid=(36, 42, 56),
) -> Image.Image:
    bg = make_studio_bg(width, height, bg_dark, bg_mid).convert("RGBA")
    panel_w = width // len(views)
    for i, (yaw, pitch) in enumerate(views):
        im = render_mesh_view(
            verts, tris, yaw_deg=yaw, pitch_deg=pitch,
            width=panel_w, height=height, ssaa=2, transparent_bg=True,
        )
        bg.alpha_composite(im, (i * panel_w, 0))
    return bg.convert("RGB")


def main() -> int:
    ap = argparse.ArgumentParser(description="Render studio clay / wireframe previews from 3D meshes.")
    ap.add_argument("mesh", help="Input .uasset, .obj, .stl, or .ply file")
    ap.add_argument("--out", required=True, help="Output clay PNG path")
    ap.add_argument("--wire", help="Optional output wireframe PNG path")
    ap.add_argument("--turnaround", help="Optional dual-view turnaround PNG path")
    ap.add_argument("--yaw", type=float, default=25.0)
    ap.add_argument("--pitch", type=float, default=-14.0)
    ap.add_argument("--size", type=int, default=760)
    ap.add_argument("--transparent", action="store_true")
    args = ap.parse_args()

    p = Path(args.mesh)
    parsed = load_mesh_bytes(p.suffix, p.read_bytes())
    if parsed is None:
        raise SystemExit(f"Could not decode 3D mesh from {p}")
    verts, tris = parsed
    im = render_mesh_view(
        verts, tris, yaw_deg=args.yaw, pitch_deg=args.pitch,
        width=args.size, height=args.size, transparent_bg=args.transparent,
    )
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    im.save(args.out)
    if args.wire:
        imw = render_mesh_view(
            verts, tris, yaw_deg=args.yaw, pitch_deg=args.pitch,
            width=args.size, height=args.size, wireframe=True, transparent_bg=args.transparent,
        )
        imw.save(args.wire)
    if args.turnaround:
        imt = render_turnaround(verts, tris, views=((args.yaw, args.pitch), (args.yaw - 75.0, args.pitch)))
        imt.save(args.turnaround)
    print(f"Rendered {p.name}: {len(verts)} verts, {len(tris)} tris -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
