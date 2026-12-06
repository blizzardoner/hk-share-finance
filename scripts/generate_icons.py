from __future__ import annotations

import struct
import zlib
from pathlib import Path


def chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def write_icon(size: int, path: Path) -> None:
    """Render a deep-harbour emerald & champagne-gold chart icon for HK Financial Lens."""
    pixels = bytearray()
    bars = [(0.26, 0.58), (0.42, 0.40), (0.58, 0.24), (0.74, 0.14)]
    for y in range(size):
        pixels.append(0)
        for x in range(size):
            radial = max(0.0, 1.0 - (((x - size * 0.74) ** 2 + (y - size * 0.18) ** 2) ** 0.5) / (size * 0.88))
            r = int(7 + 16 * radial)
            g = int(18 + 54 * radial)
            b = int(22 + 52 * radial)
            for idx, (cx, top) in enumerate(bars):
                half = size * 0.048
                if abs(x - size * cx) <= half and size * top <= y <= size * 0.74:
                    t = (y - size * top) / max(1.0, size * (0.74 - top))
                    if idx == 3:
                        # Champagne gold accent bar for the leading peak
                        r = int(244 - 38 * t)
                        g = int(204 - 52 * t)
                        b = int(112 - 22 * t)
                    else:
                        # Harbour emerald-jade gradient
                        r = int(42 + 12 * t)
                        g = int(222 - 58 * t)
                        b = int(180 - 24 * t)
            if size * 0.78 <= y <= size * 0.80 and size * 0.18 <= x <= size * 0.82:
                r, g, b = 236, 195, 108
            pixels.extend((r, g, b, 255))
    raw = b"\x89PNG\r\n\x1a\n"
    raw += chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
    raw += chunk(b"IDAT", zlib.compress(bytes(pixels), 9))
    raw += chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1] / "public" / "icons"
    write_icon(180, root / "apple-touch-icon.png")
    write_icon(192, root / "icon-192.png")
    write_icon(512, root / "icon-512.png")
