"""Rasterize the app's geometric book mark using only Python's standard library."""
from pathlib import Path
import struct
import zlib

destination = Path(__file__).resolve().parents[1] / "public" / "icons"
destination.mkdir(parents=True, exist_ok=True)


def png(size, name):
    pixels = bytearray()
    for y in range(size):
        pixels.append(0)
        for x in range(size):
            nx, ny = x / size, y / size
            book = (.28 < nx < .32 and .24 < ny < .76) or (.32 <= nx < .69 and any(abs(ny - line) < .018 for line in (.25, .49, .75))) or (.67 < nx < .71 and .25 < ny < .75) or (.39 < nx < .42 and .25 < ny < .75)
            pixels.extend((221, 235, 190) if book else (23, 63, 53))
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    result = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")
    (destination / name).write_bytes(result)


png(192, "icon-192.png")
png(512, "icon-512.png")
png(512, "maskable-512.png")
