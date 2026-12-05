"""Image checks without dependencies (PNG) or with Pillow when it is installed.

The key check is the frame / letterbox test: cut a thin band from each edge. A band that is
uniformly dark (low mean brightness, almost no variation) is a bar. Opposite bars (top+bottom or
left+right) mean a letterboxed or pillarboxed picture: FAIL. A single flat dark edge is only a warning.
"""
from __future__ import annotations

import struct
import zlib

DARK_MEAN = 24      # 0-255 luminance
FLAT_STDDEV = 6.0


def read_png(data: bytes):
    """Decode an 8-bit, non-interlaced PNG into (width, height, rows of (r,g,b))."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, idat, w = 8, b"", None
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if kind == b"IHDR":
            w, h, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or interlace != 0 or ctype not in (0, 2, 6):
                raise ValueError("unsupported PNG variant (need 8-bit, non-interlaced gray/RGB/RGBA)")
        elif kind == b"IDAT":
            idat += body
    ch = {0: 1, 2: 3, 6: 4}[ctype]
    raw = zlib.decompress(idat)
    stride, rows, prev = w * ch, [], bytearray(w * ch)
    i = 0
    for _ in range(h):
        f, line = raw[i], bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        for x in range(stride):
            a = line[x - ch] if x >= ch else 0
            b = prev[x]
            c = prev[x - ch] if x >= ch else 0
            if f == 1:
                line[x] = (line[x] + a) & 255
            elif f == 2:
                line[x] = (line[x] + b) & 255
            elif f == 3:
                line[x] = (line[x] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        prev = line
        rows.append([(line[j], line[j + (1 if ch > 1 else 0)], line[j + (2 if ch > 1 else 0)]) for j in range(0, stride, ch)])
    return w, h, rows


def load_pixels(data: bytes):
    try:
        return read_png(data)
    except ValueError:
        pass
    try:
        from io import BytesIO
        from PIL import Image  # optional
        im = Image.open(BytesIO(data)).convert("RGB")
        w, h = im.size
        px = list(im.getdata())
        return w, h, [px[y * w:(y + 1) * w] for y in range(h)]
    except ImportError:
        raise ValueError("JPEG/WebP need Pillow (pip install pillow); PNG works without it")


def _lum(p):
    return 0.299 * p[0] + 0.587 * p[1] + 0.114 * p[2]


def _band_flat_dark(values):
    n = len(values)
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / n
    return mean < DARK_MEAN and var ** 0.5 < FLAT_STDDEV


def frame_report(data: bytes) -> dict:
    """Return {'width','height','bars': [...], 'letterboxed': bool, 'warning': bool}."""
    w, h, rows = load_pixels(data)
    tb, lb = max(2, h // 25), max(2, w // 25)
    top = [_lum(p) for r in rows[:tb] for p in r]
    bottom = [_lum(p) for r in rows[-tb:] for p in r]
    left = [_lum(r[x]) for r in rows for x in range(lb)]
    right = [_lum(r[-1 - x]) for r in rows for x in range(lb)]
    flags = {"top": _band_flat_dark(top), "bottom": _band_flat_dark(bottom),
             "left": _band_flat_dark(left), "right": _band_flat_dark(right)}
    bars = [k for k, v in flags.items() if v]
    boxed = (flags["top"] and flags["bottom"]) or (flags["left"] and flags["right"])
    return {"width": w, "height": h, "bars": bars, "letterboxed": boxed, "warning": bool(bars) and not boxed}
