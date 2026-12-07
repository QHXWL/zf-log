#!/usr/bin/env python3
"""Generate clean-room procedural Live View Log badge PNGs from pure analytic geometry.

Zero input images, zero firmware bytes, standard library only.
Outputs 8-bit grayscale PNGs (color_type=0, bit_depth=8, IHDR/IDAT/IEND only,
zlib wbits=11 <= 2 KiB window for embedded PNG decoder compatibility):
  - tools/assets/slog3_fill.png      (64x32)
  - tools/assets/slog3_outline.png   (68x36)
  - tools/assets/log3g10_fill.png    (64x32)
  - tools/assets/log3g10_outline.png (68x36)
"""
from __future__ import annotations

import argparse
import math
import struct
import zlib
from pathlib import Path

SS = 6  # 6x6 = 36 subpixels/pixel analytic anti-aliasing


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def encode_gray8_png(width: int, height: int, rows: list[bytes], wbits: int = 11) -> bytes:
    assert len(rows) == height and all(len(r) == width for r in rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    raw = bytearray()
    prev = bytes(width)
    for r in rows:
        cands = []
        f0 = bytes(r)
        cands.append((sum(min(b, 256 - b) for b in f0), 0, f0))
        f1 = bytes(((r[i] - (r[i - 1] if i > 0 else 0)) & 0xFF) for i in range(width))
        cands.append((sum(min(b, 256 - b) for b in f1), 1, f1))
        f2 = bytes(((r[i] - prev[i]) & 0xFF) for i in range(width))
        cands.append((sum(min(b, 256 - b) for b in f2), 2, f2))
        f4 = bytearray(width)
        for i in range(width):
            a = r[i - 1] if i > 0 else 0
            b = prev[i]
            c = prev[i - 1] if i > 0 else 0
            pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
            pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
            f4[i] = (r[i] - pr) & 0xFF
        cands.append((sum(min(b, 256 - b) for b in f4), 4, bytes(f4)))
        _, ft, best = min(cands, key=lambda t: t[0])
        raw.append(ft)
        raw.extend(best)
        prev = r
    comp = zlib.compressobj(level=9, method=zlib.DEFLATED, wbits=wbits, memLevel=8)
    idat = comp.compress(bytes(raw)) + comp.flush()
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


class Subgrid:
    """Boolean supersampled canvas of size (w * SS) x (h * SS)."""

    def __init__(self, w: int, h: int) -> None:
        self.w = w
        self.h = h
        self.sw = w * SS
        self.sh = h * SS
        self.buf = bytearray(self.sw * self.sh)

    def fill_rrect(self, x0: float, y0: float, x1: float, y1: float, r: float = 0.0, val: int = 1) -> None:
        sx0 = max(0, int(math.floor(x0 * SS)))
        sy0 = max(0, int(math.floor(y0 * SS)))
        sx1 = min(self.sw, int(math.ceil(x1 * SS)))
        sy1 = min(self.sh, int(math.ceil(y1 * SS)))
        r2 = r * r
        inv = 1.0 / SS
        sw = self.sw
        buf = self.buf
        for sy in range(sy0, sy1):
            y = (sy + 0.5) * inv
            if y < y0 or y > y1:
                continue
            dy = 0.0
            if r > 0.0:
                if y < y0 + r:
                    dy = (y0 + r) - y
                elif y > y1 - r:
                    dy = y - (y1 - r)
            row_off = sy * sw
            for sx in range(sx0, sx1):
                x = (sx + 0.5) * inv
                if x < x0 or x > x1:
                    continue
                if r > 0.0:
                    dx = 0.0
                    if x < x0 + r:
                        dx = (x0 + r) - x
                    elif x > x1 - r:
                        dx = x - (x1 - r)
                    if dx > 0.0 and dy > 0.0 and (dx * dx + dy * dy) > r2:
                        continue
                buf[row_off + sx] = val

    def stroke_seg(self, ax: float, ay: float, bx: float, by: float, half_w: float, val: int = 1) -> None:
        pad = half_w + 0.5
        sx0 = max(0, int(math.floor((min(ax, bx) - pad) * SS)))
        sy0 = max(0, int(math.floor((min(ay, by) - pad) * SS)))
        sx1 = min(self.sw, int(math.ceil((max(ax, bx) + pad) * SS)))
        sy1 = min(self.sh, int(math.ceil((max(ay, by) + pad) * SS)))
        dx = bx - ax
        dy = by - ay
        l2 = dx * dx + dy * dy
        r2 = half_w * half_w
        inv = 1.0 / SS
        sw = self.sw
        buf = self.buf
        for sy in range(sy0, sy1):
            y = (sy + 0.5) * inv
            row_off = sy * sw
            for sx in range(sx0, sx1):
                x = (sx + 0.5) * inv
                if l2 > 1e-9:
                    t = ((x - ax) * dx + (y - ay) * dy) / l2
                    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
                    px, py = ax + t * dx, ay + t * dy
                else:
                    px, py = ax, ay
                if (x - px) ** 2 + (y - py) ** 2 <= r2:
                    buf[row_off + sx] = val

    def to_rows(self) -> list[bytes]:
        rows: list[bytes] = []
        sw = self.sw
        buf = self.buf
        scale = 255.0 / (SS * SS)
        for py in range(self.h):
            row = bytearray(self.w)
            base_y = py * SS
            for px in range(self.w):
                base_x = px * SS
                s = 0
                for dy in range(SS):
                    off = (base_y + dy) * sw + base_x
                    for dx in range(SS):
                        s += buf[off + dx]
                row[px] = min(255, int(round(s * scale)))
            rows.append(bytes(row))
        return rows


def make_halo_ring(fg64: Subgrid, halo_px: float = 2.0) -> Subgrid:
    """Embed (64x32) foreground at (+2,+2) in (68x36) and return razor-sharp exterior halo ring."""
    out = Subgrid(fg64.w + 4, fg64.h + 4)
    rad = int(math.ceil(halo_px * SS))
    r2 = (halo_px * SS) ** 2
    offsets = [
        (dx, dy)
        for dy in range(-rad, rad + 1)
        for dx in range(-rad, rad + 1)
        if dx * dx + dy * dy <= r2
    ]

    pad = 2 * SS
    fg_sw, fg_sh = fg64.sw, fg64.sh
    fg_buf = fg64.buf
    out_sw = out.sw
    out_buf = out.buf

    for sy in range(fg_sh):
        row_off = sy * fg_sw
        for sx in range(fg_sw):
            if not fg_buf[row_off + sx]:
                continue
            if (
                0 < sx < fg_sw - 1
                and 0 < sy < fg_sh - 1
                and fg_buf[row_off + sx - 1]
                and fg_buf[row_off + sx + 1]
                and fg_buf[row_off - fg_sw + sx]
                and fg_buf[row_off + fg_sw + sx]
            ):
                out_buf[(sy + pad) * out_sw + (sx + pad)] = 1
                continue
            ox = sx + pad
            oy = sy + pad
            for dx, dy in offsets:
                out_buf[(oy + dy) * out_sw + (ox + dx)] = 1

    # Subtract dilated interior slightly (+1 subpixel) so stroke interiors stay pure black
    # with zero gray-bleed, matching Nikon's razor-sharp 0x0A7D / 0x1B6A outlines
    for sy in range(fg_sh):
        row_off = sy * fg_sw
        out_off = (sy + pad) * out_sw + pad
        for sx in range(fg_sw):
            if fg_buf[row_off + sx]:
                out_buf[out_off + sx] = 0
                if sx > 0:
                    out_buf[out_off + sx - 1] = 0
                if sx + 1 < fg_sw:
                    out_buf[out_off + sx + 1] = 0
                if sy > 0:
                    out_buf[out_off - out_sw + sx] = 0
                if sy + 1 < fg_sh:
                    out_buf[out_off + out_sw + sx] = 0
    return out


def draw_glyph(g: Subgrid, ch: str, x: float, y: float, w: float, h: float, st: float, val: int = 1) -> None:
    """Render bold condensed Nikon-style glyphs (cap y=6..27, x-height y=12..27, descender y=29.5)."""
    r = min(w, h) * 0.44
    ri = max(0.8, r - st * 0.88)
    ym = y + h * 0.47
    if ch == "0":
        g.fill_rrect(x, y, x + w, y + h, r, val)
        g.fill_rrect(x + st, y + st, x + w - st, y + h - st, ri, 1 - val)
    elif ch == "G":
        g.fill_rrect(x, y, x + w, y + h, r, val)
        g.fill_rrect(x + st, y + st, x + w - st, y + h - st, ri, 1 - val)
        g.fill_rrect(x + w - st - 0.3, y + h * 0.24, x + w + 0.3, ym, 0.0, 1 - val)
        g.fill_rrect(x + w * 0.46, ym - st * 0.15, x + w, ym + st * 0.85, 0.0, val)
    elif ch == "3":
        # Tight condensed Nikon '3' (matching ZR Log3G10 '3' proportions)
        g.fill_rrect(x + 0.3, y, x + w, ym + st * 0.46, r * 0.92, val)
        g.fill_rrect(x - 0.3, y + st, x + w - st, ym - st * 0.44, max(0.6, ri * 0.7), 1 - val)
        g.fill_rrect(x, ym - st * 0.46, x + w, y + h, r * 0.95, val)
        g.fill_rrect(x - 0.3, ym + st * 0.44, x + w - st, y + h - st, max(0.6, ri * 0.72), 1 - val)
        g.fill_rrect(x - 0.3, y + st * 1.10, x + w * 0.38, ym - st * 0.44, 0.0, 1 - val)
        g.fill_rrect(x - 0.3, ym + st * 0.44, x + w * 0.30, y + h - st * 1.10, 0.0, 1 - val)
        g.fill_rrect(x + w * 0.28, ym - st * 0.46, x + w - st * 0.35, ym + st * 0.46, 0.3, val)
    elif ch == "1":
        g.fill_rrect(x + w * 0.44, y, x + w * 0.44 + st, y + h, 0.0, val)
        g.stroke_seg(x + w * 0.52, y + st * 0.5, x + st * 0.55, y + h * 0.20, st * 0.52, val)
    elif ch == "S":
        # Crisp bold condensed 'S' with clean vertical flanks & open throats
        g.fill_rrect(x, y, x + w, ym + st * 0.46, r * 0.95, val)
        g.fill_rrect(x + st, y + st, x + w + 0.3, ym - st * 0.44, max(0.6, ri * 0.72), 1 - val)
        g.fill_rrect(x, ym - st * 0.46, x + w, y + h, r * 0.95, val)
        g.fill_rrect(x - 0.3, ym + st * 0.44, x + w - st, y + h - st, max(0.6, ri * 0.72), 1 - val)
        g.fill_rrect(x + w - st - 0.2, y + st * 1.28, x + w + 0.3, ym - st * 0.42, 0.0, 1 - val)
        g.fill_rrect(x - 0.3, ym + st * 0.42, x + st + 0.2, y + h - st * 1.28, 0.0, 1 - val)
    elif ch == "L":
        g.fill_rrect(x, y, x + st, y + h, 0.0, val)
        g.fill_rrect(x, y + h - st, x + w, y + h, 0.0, val)
    elif ch == "o":
        yt = y + 6.0  # integer-aligned x-height y=12..27
        g.fill_rrect(x, yt, x + w, y + h, r * 0.95, val)
        g.fill_rrect(x + st, yt + st * 0.92, x + w - st, y + h - st * 0.92, max(0.6, ri * 0.75), 1 - val)
    elif ch == "g":
        yt = y + 6.0
        yb = y + h + 3.0  # descender to y=30
        g.fill_rrect(x, yt, x + w, y + h - 0.5, r * 0.92, val)
        g.fill_rrect(x + st, yt + st * 0.90, x + w - st, y + h - 0.5 - st * 0.90, max(0.5, ri * 0.70), 1 - val)
        g.fill_rrect(x + w - st, yt, x + w, yb, r * 0.65, val)
        g.fill_rrect(x + w * 0.10, yb - st * 0.92, x + w, yb, r * 0.45, val)
    elif ch == "-":
        # Compact crisp Nikon-style dash (matching N-LOG's small bold square-ish dash)
        g.fill_rrect(x, ym - 1.8, x + w, ym + 1.8, 0.2, val)


def render_log_badge_fg(kind: str) -> Subgrid:
    """Render clean-room borderless 64x32 Nikon-style Log badge ('S-Log3' or 'Log3G10')."""
    g = Subgrid(64, 32)
    gy = 6.0
    gh = 21.0
    if kind == "slog3":
        # Integer-snapped bold condensed spacing matching Nikon N-LOG / Log3G10
        specs = [("S", 9.0), ("-", 4.0), ("L", 8.0), ("o", 9.0), ("g", 9.0), ("3", 9.0)]
        st = 3.0
        gap = 2.0
    else:
        specs = [("L", 7.8), ("o", 8.2), ("g", 8.2), ("3", 8.4), ("G", 8.6), ("1", 6.2), ("0", 8.4)]
        st = 2.85
        gap = 1.25

    tot_w = sum(w for _, w in specs) + gap * (len(specs) - 1)
    cx = float(int(round((64.0 - tot_w) * 0.5)))
    for ch, gw in specs:
        draw_glyph(g, ch, cx, gy, gw, gh, st, 1)
        cx += gw + gap
    return g


def write_or_check(path: Path, data: bytes, check_only: bool) -> None:
    if check_only:
        if not path.exists() or path.read_bytes() != data:
            raise SystemExit(f"STALE or missing clean-room icon: {path}")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def generate_all(assets_dir: Path, check_only: bool = False) -> int:
    count = 0
    for kind in ("slog3", "log3g10"):
        fg = render_log_badge_fg(kind)
        ring = make_halo_ring(fg, 2.0)
        write_or_check(assets_dir / f"{kind}_fill.png", encode_gray8_png(64, 32, fg.to_rows()), check_only)
        write_or_check(assets_dir / f"{kind}_outline.png", encode_gray8_png(68, 36, ring.to_rows()), check_only)
        count += 2
    return count


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--assets-dir", type=Path, default=Path(__file__).resolve().parent / "assets")
    ap.add_argument("--check", action="store_true", help="Verify existing PNG assets match deterministic output")
    args = ap.parse_args()
    n = generate_all(args.assets_dir.resolve(), check_only=args.check)
    mode = "Verified" if args.check else "Generated"
    print(f"{mode} {n} clean-room Log badge PNGs in {args.assets_dir.resolve()}")


if __name__ == "__main__":
    main()
