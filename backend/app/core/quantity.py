"""Türkçe miktar girişi ayrıştırıcısı (BR-JOB-06). Saf fonksiyon, `float` yok.

Kural: Türkçe biçimde `.` binlik, `,` ondalık ayraçtır. `27.460` = yirmi yedi bin dört yüz altmış,
`27,46` = yirmi yedi virgül kırk altı. Bir giriş İKİ şekilde okunabiliyorsa (`27.460`: 27460 mı
27,46 mı?) `ambiguous=True` döner: arayüz birim ve değeri açıkça gösterip ONAY ister, sessiz yorum
yapılmaz.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

_PLAIN = re.compile(r"[0-9]+", re.ASCII)
_THOUSANDS_ONLY = re.compile(r"[0-9]{1,3}(?:\.[0-9]{3})+", re.ASCII)
# YALNIZCA ASCII rakam: Arapça-Hint ٣ gibi Unicode rakamları `Decimal` kabul eder, biz reddederiz.
_VALID = re.compile(r"[0-9]+(?:[.,][0-9]+)*", re.ASCII)


@dataclass(frozen=True, slots=True)
class ParsedQuantity:
    value: Decimal
    ambiguous: bool


def parse_turkish_quantity(raw: str) -> ParsedQuantity:
    """'26' -> 26 · '27,46' -> 27.46 · '27.460' -> 27460 (belirsiz) · '1.234,5' -> 1234.5.

    Geçersiz girişte `ValueError`.
    """
    text = raw.strip().replace(" ", "")
    if not text or not _VALID.fullmatch(text):
        raise ValueError(f"Geçersiz miktar: {raw!r}")
    try:
        if _PLAIN.fullmatch(text):
            return ParsedQuantity(Decimal(text), False)
        if "," in text and "." in text:
            if text.rfind(",") < text.rfind("."):  # 1,234.56: İngilizce biçim, Türkçe değil
                return ParsedQuantity(Decimal(text.replace(",", "")), True)
            return ParsedQuantity(Decimal(text.replace(".", "").replace(",", ".")), False)
        if "," in text:  # "1,2,3" gibi çoklu virgülü `Decimal("1.2.3")` reddeder (InvalidOperation)
            return ParsedQuantity(Decimal(text.replace(",", ".")), False)
        if _THOUSANDS_ONLY.fullmatch(text):  # 27.460: binlik (Türkçe) ya da ondalık (27,460)?
            return ParsedQuantity(Decimal(text.replace(".", "")), True)
        if text.count(".") == 1:  # 27.5: Türkçe'de binlik olamaz; ondalık sanılır, ONAY istenir
            return ParsedQuantity(Decimal(text), True)
    except InvalidOperation as exc:
        raise ValueError(f"Geçersiz miktar: {raw!r}") from exc
    raise ValueError(f"Geçersiz miktar: {raw!r}")
