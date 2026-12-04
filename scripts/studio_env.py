"""Regenerate the viewer's studio environment, ``src/gusset/data/studio.png``, from an HDRI (run by hand).

The viewer lights every body with OCCT's image-based lighting from this packed cubemap (six faces in a row, in
OCCT's order; app/look.py). It comes from Poly Haven's "Studio Small 09" by Sergej Majboroda (CC0):
https://polyhaven.com/a/studio_small_09. Download its 1k .hdr and run

    uv run python scripts/studio_env.py studio_small_09_1k.hdr

The HDR's radiance is scaled by ``--gain``, rotated about Z by ``--rotate`` degrees (where the softboxes stand
relative to the default iso camera), given a large soft overhead scrim (``--scrim``: the studio's black ceiling
would make every upward face of a metal part reflect black, as a top plate seen from the iso view does), compressed
with a Reinhard curve (OCCT loads an 8-bit image, so the brightest
lights would clip) and written as sRGB."""

from __future__ import annotations

import argparse
import math
import re
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parents[1] / "src" / "gusset" / "data" / "studio.png"


def read_hdr(path: Path) -> np.ndarray:
    """A Radiance RGBE (.hdr) image as linear float32 (H, W, 3). Reads flat and new-style run-length scanlines."""
    data = path.read_bytes()
    end = data.index(b"\n\n") + 2
    header, rest = data[:end].decode("ascii", "replace"), data[end:]
    if "FORMAT=32-bit_rle_rgbe" not in header:
        raise ValueError(f"{path}: not an RGBE Radiance image")
    nl = rest.index(b"\n")
    m = re.fullmatch(r"-Y (\d+) \+X (\d+)", rest[:nl].decode("ascii").strip())
    if not m:
        raise ValueError(f"{path}: unsupported orientation {rest[:nl]!r}")
    h, w = int(m[1]), int(m[2])
    buf = np.frombuffer(rest[nl + 1:], dtype=np.uint8)
    rgbe = np.empty((h, w, 4), dtype=np.uint8)
    pos = 0
    for y in range(h):
        if buf[pos] == 2 and buf[pos + 1] == 2 and (int(buf[pos + 2]) << 8 | int(buf[pos + 3])) == w:
            pos += 4
            for c in range(4):
                x = 0
                while x < w:
                    n = int(buf[pos])
                    pos += 1
                    if n > 128:
                        n -= 128
                        rgbe[y, x:x + n, c] = buf[pos]
                        pos += 1
                    else:
                        rgbe[y, x:x + n, c] = buf[pos:pos + n]
                        pos += n
                    x += n
        else:
            rgbe[y] = buf[pos:pos + 4 * w].reshape(w, 4)
            pos += 4 * w
    e = rgbe[..., 3].astype(np.int32)
    scale = np.where(e > 0, np.ldexp(1.0, e - 136), 0.0)
    return (rgbe[..., :3] * scale[..., None]).astype(np.float32)


def scrim(d: np.ndarray, level: float, inner_deg: float = 48.0, outer_deg: float = 72.0) -> np.ndarray:
    """Linear radiance of an overhead scrim: ``level`` at the zenith, a little less towards its edge, fading out
    between ``inner_deg`` and ``outer_deg`` from the zenith."""
    zen = np.degrees(np.arccos(np.clip(d[..., 2], -1.0, 1.0)))
    t = np.clip((outer_deg - zen) / (outer_deg - inner_deg), 0.0, 1.0)
    edge = t * t * (3 - 2 * t)
    return (level * (1.0 - 0.25 * zen / outer_deg) * edge)[..., None]


def cubemap(eq: np.ndarray, face: int, gain: float, rotate_deg: float, scrim_level: float = 0.0) -> np.ndarray:
    """A packed cubemap strip (face, 6 * face, 3) uint8 sRGB from an equirectangular image, Z up.

    OCCT samples a cubemap in GL convention, which is world (x, y, z) = GL (z, x, y) for Gusset's Z-up views."""
    h, w = eq.shape[:2]
    rot = math.radians(rotate_deg)
    s = (np.arange(face) + 0.5) / face * 2 - 1
    sc, tc = np.meshgrid(s, s)
    one = np.ones_like(sc)
    gl_faces = [(one, -tc, -sc), (-one, -tc, sc), (sc, one, tc), (sc, -one, -tc), (sc, -tc, one), (-sc, -tc, -one)]
    tiles = []
    for gx, gy, gz in gl_faces:
        d = np.stack([gz, gx, gy], axis=-1)
        d /= np.linalg.norm(d, axis=-1, keepdims=True)
        az = np.arctan2(d[..., 1], d[..., 0]) + rot
        el = np.arcsin(np.clip(d[..., 2], -1.0, 1.0))
        u = ((az / (2 * math.pi)) % 1.0) * (w - 1)
        v = (0.5 - el / math.pi) * (h - 1)
        # bilinear
        u0, v0 = np.floor(u).astype(int), np.floor(v).astype(int)
        u1, v1 = np.minimum(u0 + 1, w - 1), np.minimum(v0 + 1, h - 1)
        fu, fv = (u - u0)[..., None], (v - v0)[..., None]
        lin = ((eq[v0, u0] * (1 - fu) + eq[v0, u1] * fu) * (1 - fv) + (eq[v1, u0] * (1 - fu) + eq[v1, u1] * fu) * fv)
        lin = lin * gain
        if scrim_level:
            lin = np.maximum(lin, scrim(d, scrim_level))
        lin = 1.6 * lin / (1.0 + lin)
        srgb = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * np.power(np.clip(lin, 0, None), 1 / 2.4) - 0.055)
        tiles.append((np.clip(srgb, 0, 1) * 255 + 0.5).astype(np.uint8))
    return np.ascontiguousarray(np.concatenate(tiles, axis=1))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("hdr", type=Path)
    p.add_argument("--out", type=Path, default=OUT)
    p.add_argument("--face", type=int, default=256)
    p.add_argument("--gain", type=float, default=2.5)
    p.add_argument("--rotate", type=float, default=110.0)
    p.add_argument("--scrim", type=float, default=0.55, help="the overhead scrim's linear radiance (0: none)")
    args = p.parse_args()
    from PySide6.QtGui import QImage

    strip = cubemap(read_hdr(args.hdr), args.face, args.gain, args.rotate, args.scrim)
    h, w = strip.shape[:2]
    if not QImage(strip.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy().save(str(args.out)):
        raise SystemExit(f"cannot write {args.out}")
    print(f"{args.out}: {w} x {h}, {args.out.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
