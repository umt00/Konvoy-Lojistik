"""Testler için örnek logo dosyaları (PNG / JPEG / SVG). Birim ve entegrasyon testleri paylaşır."""

from __future__ import annotations

import struct
import zlib


def make_png(width: int = 64, height: int = 32) -> bytes:
    """Geçerli (çözülebilir) küçük bir PNG: IHDR + sıkıştırılmış piksel + IEND."""

    def chunk(kind: bytes, payload: bytes) -> bytes:
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    pixels = zlib.compress(b"".join(b"\x00" + b"\xcc\x00\x00" * width for _ in range(height)))
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")
    )


def make_jpeg(width: int = 64, height: int = 32) -> bytes:
    """JPEG başlık yapısı (SOI, APP0, SOF0, SOS, EOI). Boyut denetimi için yeterli; çizilmez."""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof0 = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + sof0 + b"\xff\xda\x00\x02" + b"\x00" * 8 + b"\xff\xd9"


GOOD_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 40">'
    '<defs><linearGradient id="g"><stop offset="0" stop-color="#c00"/></linearGradient></defs>'
    '<rect width="100" height="40" fill="url(#g)" style="stroke:#000"/>'
    '<text x="5" y="25">KONVOY</text></svg>'
)
