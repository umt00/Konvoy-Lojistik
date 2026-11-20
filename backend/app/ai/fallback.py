"""Kural tabanlı (regex) yedek ayrıştırıcı. Yapay zekâ yokken/hata verdiğinde çalışır (BR-AI-02).

Tamamen YEREL çalışır: hiçbir veri dışarı çıkmaz. Amaç mükemmel anlamak değil, güvenilir ve
açıklanabilir bir ilk öneri vermek: plaka, miktar+birim, tarih, "X'den Y'ye" güzergâhı, şoför,
yük cinsi. Bulamadığı alanı BOŞ bırakır (tahmin etmez); operatör form üzerinde tamamlar.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from app.ai.extraction import Extraction, normalize_unit
from app.core.quantity import parse_turkish_quantity

_LETTER = "A-Za-zÇĞİÖŞÜçğıöşü"
_PLATE = re.compile(
    r"(?<!\w)((?:0[1-9]|[1-7]\d|8[01])\s?[A-Z]{1,3}\s?\d{2,5})(?!\w)", re.IGNORECASE | re.ASCII
)
_QUANTITY = re.compile(
    r"(?<![\w.,])(\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)\s*"
    rf"(ton|tn|kg|kilogram|kilo|palet|pallet|adet|parça|m3|m³|metreküp)(?![{_LETTER}])",
    re.IGNORECASE,
)
_DATE = re.compile(r"(?<![\d.,])(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?(?![\d.,]*\d)")
_DRIVER = re.compile(
    r"(?:[SsŞş]of[öo]r[üu]?|[Ss]ür[üu]c[üu])\s*[:\-]?\s*"
    r"([A-ZÇĞİÖŞÜ][a-zçğıöşü]+(?:\s+[A-ZÇĞİÖŞÜ][a-zçğıöşü]+){0,2})"
)
# "Gebze Çimento'dan Ankara Yapı Market'e": tırnak (') iki yer adını güvenilir ayırır.
_ROUTE = re.compile(
    r"(?P<o>[A-ZÇĞİÖŞÜ][^,.;\n']*?)['’](?:n?d[ae]n|t[ae]n)\s+"
    r"(?P<d>[A-ZÇĞİÖŞÜ][^,.;\n']*?)['’](?:ya|ye|na|ne|a|e)(?!\w)"
)
_STOP = {
    "gidecek", "gidiyor", "gitmesi", "taşınacak", "taşınması", "yüklenecek", "götürülecek",
    "şoför", "sürücü", "plaka", "plakalı", "dorse", "dorseli", "ve", "için", "olarak", "araçla",
}  # fmt: skip
_UPPER = "ABCÇDEFGĞHIİJKLMNOPRSŞTUÜVYZ"


def _trailing_capitalised(words: list[str]) -> list[str]:
    """'ABC 123 plakalı araçla Gebze Çimento' -> ['Gebze', 'Çimento'] (sondaki büyük harfliler)."""
    kept: list[str] = []
    for word in reversed(words):
        if word[:1] in _UPPER and not word.isdigit() and not word.isupper():
            kept.append(word)
        else:
            break
    return list(reversed(kept))


def _leading_capitalised(words: list[str]) -> list[str]:
    kept: list[str] = []
    for word in words:
        if word[:1] in _UPPER and not word.isdigit():
            kept.append(word)
        else:
            break
    return kept


def extract(text: str, *, today: date) -> Extraction:
    """Metinden alanları çıkarır. Bulunamayan alan `None` kalır."""
    found: dict[str, object] = {}

    # --- plaka ve dorse: "dorse" kelimesi plakadan hemen önce geçiyorsa dorsedir
    vehicle = trailer = None
    for match in _PLATE.finditer(text):
        before = text[max(0, match.start() - 20) : match.start()].lower()
        plate = re.sub(r"\s", "", match.group(1)).upper()
        if "dorse" in before:
            trailer = trailer or plate
        else:
            vehicle = vehicle or plate
    found["vehicle_plate"], found["trailer_plate"] = vehicle, trailer

    # --- miktar + birim (Türkçe biçim; belirsizlik parser aşamasında uyarıya çevrilir)
    qty = _QUANTITY.search(text)
    quantity_span: tuple[int, int] | None = None
    if qty:
        found["quantity"] = qty.group(1)
        found["unit"] = normalize_unit(qty.group(2))
        quantity_span = qty.span()
        tail = re.split(r"[.,;\n]", text[qty.end() :], maxsplit=1)[0]
        words: list[str] = []
        for token in re.findall(rf"[{_LETTER}]+", tail):
            if token.lower() in _STOP or len(words) >= 5:
                break
            words.append(token)
        found["cargo_description"] = " ".join(words) or None

    # --- tarih: "yarın", "bugün" ya da gg.aa[.yyyy] (miktar sayısıyla karıştırılmaz)
    lowered = text.lower()
    planned: date | None = None
    if re.search(r"\byarın\b", lowered):
        planned = today + timedelta(days=1)
    elif re.search(r"\bbugün\b", lowered):
        planned = today
    else:
        for m in _DATE.finditer(text):
            if quantity_span and m.start() < quantity_span[1] and m.end() > quantity_span[0]:
                continue
            day, month, year = int(m.group(1)), int(m.group(2)), m.group(3)
            full_year = today.year
            if year:
                full_year = int(year) + 2000 if len(year) == 2 else int(year)
            try:
                planned = date(full_year, month, day)
            except ValueError:
                continue
            break
    found["planned_date"] = planned

    # --- şoför
    driver = _DRIVER.search(text)
    found["driver_name"] = driver.group(1) if driver else None

    # --- güzergâh
    route = _ROUTE.search(text)
    if route:
        origin = _trailing_capitalised(route.group("o").split())
        destination = _leading_capitalised(route.group("d").split())
        found["origin_address"] = " ".join(origin) or None
        found["destination_address"] = " ".join(destination) or None
        found["shipper"] = found["origin_address"]
        found["receiver"] = found["destination_address"]

    return Extraction.model_validate(found)


def quantity_is_usable(raw: str | None) -> bool:
    """Ham miktar metni ayrıştırılabilir mi (uyarı üretmek için)."""
    if not raw:
        return False
    try:
        parse_turkish_quantity(raw)
    except ValueError:
        return False
    return True
