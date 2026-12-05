"""Plaka normalizasyonu (BR-JOB-07).

Kural: büyük harf, boşluk/tire/nokta silinir, **Türkçe karakter reddedilir** (sessizce
dönüştürülmez). Veritabanı da aynısını `CHECK` ile zorlar (`Latin1_General_BIN2`, yalnız
A-Z ve 0-9), burada hatayı DB'ye varmadan anlaşılır bir mesajla yakalarız.

Neden Türkçe karakter reddedilir? "34 ŞAB 123" ile "34 SAB 123" farklı plakalar gibi görünür ama
Python `upper()` "ı"yı "I"ya çevirir; sessiz dönüşüm başka bir aracın plakasıyla çakışma yaratır.
Kontrol bu yüzden BÜYÜTMEDEN ÖNCE yapılır.
"""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, Field

MAX_PLATE_LENGTH = 15  # vehicles.plate_number NVARCHAR(15)
_SEPARATORS = re.compile(r"[\s\-.]+")
_ALLOWED = re.compile(r"[A-Za-z0-9]+")


class PlateError(ValueError):
    """Plaka biçimi geçersiz. Mesaj kullanıcıya gösterilebilir (Türkçe)."""


def normalize_plate(raw: str) -> str:
    """'34 abc-123' -> '34ABC123'. Geçersizse `PlateError`."""
    cleaned = _SEPARATORS.sub("", raw)
    if not cleaned:
        raise PlateError("Plaka boş olamaz.")
    if not _ALLOWED.fullmatch(cleaned):
        raise PlateError("Plaka yalnızca A-Z harfleri ve rakam içerebilir (Türkçe karakter yok).")
    if len(cleaned) > MAX_PLATE_LENGTH:
        raise PlateError(f"Plaka en fazla {MAX_PLATE_LENGTH} karakter olabilir.")
    return cleaned.upper()


def _strip_input(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


def _validated(value: str) -> str:
    # ValueError (PlateError dahil) pydantic tarafından 422 doğrulama hatasına çevrilir.
    return normalize_plate(value)


# Pydantic şemalarında: `plate_number: Plate`. Girişte normalize edilir, 422 ile reddedilir.
# Ham girdi (ayraçlarla, ör. "34 ABC - 123") en çok MAX_PLATE_INPUT_LENGTH karakter: uzunluk
# ayraçlar silindikten sonra da ölçülür, ama aşırı uzun girdi hiç işlenmeden 422 alır (API-02).
MAX_PLATE_INPUT_LENGTH = 32
Plate = Annotated[
    str,
    BeforeValidator(_strip_input),
    Field(max_length=MAX_PLATE_INPUT_LENGTH),
    AfterValidator(_validated),
]
