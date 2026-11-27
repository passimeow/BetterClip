"""Pure-stdlib icon generator (PNG & Windows ICO) for BetterClip."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Iterable, List, Tuple

RGBA = Tuple[int, int, int, int]


def _blend(dst: RGBA, src: RGBA) -> RGBA:
    sa = src[3] / 255.0
    da = dst[3] / 255.0
    out_a = sa + da * (1.0 - sa)
    if out_a <= 0.0:
        return (0, 0, 0, 0)
    r = int(round((src[0] * sa + dst[0] * da * (1.0 - sa)) / out_a))
    g = int(round((src[1] * sa + dst[1] * da * (1.0 - sa)) / out_a))
    b = int(round((src[2] * sa + dst[2] * da * (1.0 - sa)) / out_a))
    return (
        max(0, min(255, r)),
        max(0, min(255, g)),
        max(0, min(255, b)),
        max(0, min(255, int(round(out_a * 255)))),
    )


def _rounded_rect_coverage(x: float, y: float, x0: float, y0: float, x1: float, y1: float, r: float) -> float:
    """Simple SDF coverage [0..1] for an anti-aliased rounded rectangle."""
    cx = (x0 + x1) * 0.5
    cy = (y0 + y1) * 0.5
    hx = (x1 - x0) * 0.5 - r
    hy = (y1 - y0) * 0.5 - r
    dx = abs(x - cx) - max(0.0, hx)
    dy = abs(y - cy) - max(0.0, hy)
    outside = (max(dx, 0.0) ** 2 + max(dy, 0.0) ** 2) ** 0.5
    inside = min(max(dx, dy), 0.0)
    dist = outside + inside - r
    # Smooth 1px edge transition
    return max(0.0, min(1.0, 0.5 - dist))


def render_icon_rgba(size: int = 32, paused: bool = False) -> bytes:
    """Render a crisp BetterClip clipboard icon at `size` x `size` in RGBA bytes."""
    s = float(size)
    pixels: List[RGBA] = [(0, 0, 0, 0)] * (size * size)

    # Palette: vibrant indigo-blue when active, warm muted amber-slate when paused
    if paused:
        board_top = (120, 113, 108)
        board_bot = (87, 83, 78)
        clip_col = (245, 158, 11)
        line_primary = (254, 243, 199)
        line_secondary = (214, 211, 209)
    else:
        board_top = (99, 102, 241)   # Indigo 500
        board_bot = (59, 130, 246)   # Blue 500
        clip_col = (224, 231, 255)   # Soft bright clip
        line_primary = (255, 255, 255)
        line_secondary = (199, 210, 254)

    # Normalized geometry
    bx0, by0, bx1, by1, br = 0.14 * s, 0.16 * s, 0.86 * s, 0.94 * s, 0.14 * s
    ix0, iy0, ix1, iy1, ir = 0.21 * s, 0.23 * s, 0.79 * s, 0.87 * s, 0.08 * s
    cx0, cy0, cx1, cy1, cr = 0.33 * s, 0.06 * s, 0.67 * s, 0.25 * s, 0.08 * s

    # Horizontal "slot" bars representing the stacked multi-slot clipboard
    bar_specs = [
        (0.28 * s, 0.35 * s, 0.72 * s, 0.43 * s, line_primary),
        (0.28 * s, 0.50 * s, 0.66 * s, 0.58 * s, line_secondary),
        (0.28 * s, 0.65 * s, 0.58 * s, 0.73 * s, line_secondary),
    ]

    for py in range(size):
        fy = py + 0.5
        t = py / max(1.0, s - 1.0)
        bg_r = int(round(board_top[0] * (1.0 - t) + board_bot[0] * t))
        bg_g = int(round(board_top[1] * (1.0 - t) + board_bot[1] * t))
        bg_b = int(round(board_top[2] * (1.0 - t) + board_bot[2] * t))

        for px in range(size):
            fx = px + 0.5
            col: RGBA = (0, 0, 0, 0)

            # Outer clipboard board
            cov = _rounded_rect_coverage(fx, fy, bx0, by0, bx1, by1, br)
            if cov > 0.0:
                col = _blend(col, (bg_r, bg_g, bg_b, int(round(cov * 255))))

            # Subtle dark inner card area for high contrast bars
            icov = _rounded_rect_coverage(fx, fy, ix0, iy0, ix1, iy1, ir)
            if icov > 0.0:
                col = _blend(col, (15, 23, 42, int(round(icov * 145))))

            # Top clipboard clasp
            ccov = _rounded_rect_coverage(fx, fy, cx0, cy0, cx1, cy1, cr)
            if ccov > 0.0:
                col = _blend(col, (clip_col[0], clip_col[1], clip_col[2], int(round(ccov * 255))))

            # Stacked text-slot bars
            for lx0, ly0, lx1, ly1, lrgb in bar_specs:
                lcov = _rounded_rect_coverage(fx, fy, lx0, ly0, lx1, ly1, max(1.0, 0.03 * s))
                if lcov > 0.0:
                    col = _blend(col, (lrgb[0], lrgb[1], lrgb[2], int(round(lcov * 240))))

            pixels[py * size + px] = col

    buf = bytearray(size * size * 4)
    idx = 0
    for r, g, b, a in pixels:
        buf[idx] = r
        buf[idx + 1] = g
        buf[idx + 2] = b
        buf[idx + 3] = a
        idx += 4
    return bytes(buf)


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def encode_png(width: int, height: int, rgba: bytes) -> bytes:
    """Encode raw RGBA bytes into a standard PNG byte stream."""
    if len(rgba) != width * height * 4:
        raise ValueError("RGBA buffer size does not match width * height * 4.")
    raw_rows = bytearray()
    stride = width * 4
    for y in range(height):
        raw_rows.append(0)  # Filter type 0 (None)
        raw_rows.extend(rgba[y * stride : (y + 1) * stride])

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def build_ico_bytes(sizes: Iterable[int] = (16, 32), paused: bool = False) -> bytes:
    """Build a multi-resolution PNG-encoded Windows .ico file in memory."""
    frames: List[Tuple[int, bytes]] = []
    for size in sizes:
        rgba = render_icon_rgba(size=size, paused=paused)
        png = encode_png(size, size, rgba)
        frames.append((size, png))

    # ICONDIR header: reserved=0, type=1 (ICO), count=len(frames)
    header = struct.pack("<HHH", 0, 1, len(frames))
    directory = bytearray()
    offset = 6 + 16 * len(frames)

    for size, png in frames:
        w_byte = 0 if size >= 256 else size
        h_byte = 0 if size >= 256 else size
        # ICONDIRENTRY: width, height, colors, reserved, planes, bitcount, bytesInRes, imageOffset
        directory.extend(struct.pack("<BBBBHHII", w_byte, h_byte, 0, 0, 1, 32, len(png), offset))
        offset += len(png)

    return header + bytes(directory) + b"".join(png for _, png in frames)


def build_icns_bytes(paused: bool = False) -> bytes:
    """Build a native macOS .icns container with PNG icon chunks (16..256px)."""
    # Standard Apple ICNS PNG OSType tags
    chunk_specs = (
        (b"icp4", 16),
        (b"icp5", 32),
        (b"icp6", 64),
        (b"ic07", 128),
        (b"ic08", 256),
    )
    body = bytearray()
    for tag, size in chunk_specs:
        png = encode_png(size, size, render_icon_rgba(size=size, paused=paused))
        body.extend(tag)
        body.extend(struct.pack(">I", len(png) + 8))
        body.extend(png)
    total_size = 8 + len(body)
    return b"icns" + struct.pack(">I", total_size) + bytes(body)


def ensure_icon_files(target_dir: Path) -> Tuple[Path, Path, Path]:
    """Ensure active ICO, paused ICO, and 32px PNG exist in target_dir."""
    target_dir.mkdir(parents=True, exist_ok=True)
    active_ico = target_dir / "betterclip_active.ico"
    paused_ico = target_dir / "betterclip_paused.ico"
    window_png = target_dir / "betterclip_32.png"

    active_ico.write_bytes(build_ico_bytes((16, 32), paused=False))
    paused_ico.write_bytes(build_ico_bytes((16, 32), paused=True))
    window_png.write_bytes(encode_png(32, 32, render_icon_rgba(32, paused=False)))
    return active_ico, paused_ico, window_png
