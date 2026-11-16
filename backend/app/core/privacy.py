"""Kişisel veri maskeleme (KVKK, PROJECT_SOURCE §2.1, D10).

Şoförün T.C. kimlik numarası YAZMA-ONLY'dir: API'den ham hâli ASLA dönmez, log'a ve LLM'e
gitmez, denetim kaydına da ham yazılmaz.
"""

from __future__ import annotations

VISIBLE_TAIL = 4


def mask_identity(value: str | None) -> str | None:
    """'12345678901' -> '*******8901'. Boş değer `None` kalır; kısa değer tamamen maskelenir."""
    if not value:
        return None
    if len(value) <= VISIBLE_TAIL:
        return "*" * len(value)
    return "*" * (len(value) - VISIBLE_TAIL) + value[-VISIBLE_TAIL:]
