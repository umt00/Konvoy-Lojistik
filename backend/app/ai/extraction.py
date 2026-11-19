"""Metinden çıkarılan HAM alanlar (yapay zekâ ya da kural tabanlı yedek): ortak şekil.

Yapay zekâ çıktısı GÜVENİLMEZ girdi sayılır: uzun metinler kırpılır, bilinmeyen birim `None`
olur, geçersiz tarih `None` olur, fazladan alanlar yok sayılır. Kayıt eşleştirmesi ve doğrulama
bundan sonra yapılır; bu model hiçbir şey yazmaz ve hiçbir şeyi çalıştırmaz.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict

MAX_FIELD_LENGTH = 300

_UNIT_WORDS = {
    "ton": "TON",
    "tn": "TON",
    "t": "TON",
    "kg": "KG",
    "kilo": "KG",
    "kilogram": "KG",
    "palet": "PALLET",
    "pallet": "PALLET",
    "adet": "PIECE",
    "piece": "PIECE",
    "parça": "PIECE",
    "parca": "PIECE",
    "m3": "M3",
    "m³": "M3",
    "metreküp": "M3",
    "metrekup": "M3",
}


def normalize_unit(value: Any) -> str | None:
    """'Ton', 'TN', 'palet' -> 'TON', 'PALLET'. Bilinmeyen -> None."""
    if not isinstance(value, str):
        return None
    return _UNIT_WORDS.get(value.strip().lower().replace("İ", "i"))


def _clean_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = re.sub(r"\s+", " ", value).strip()
    return cleaned[:MAX_FIELD_LENGTH] or None


def _quantity_text(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, int | Decimal):
        return str(value)
    return _clean_text(value)


def _iso_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    return None


ClippedText = Annotated[str | None, BeforeValidator(_clean_text)]


class Extraction(BaseModel):
    model_config = ConfigDict(extra="ignore")

    customer: ClippedText = None
    shipper: ClippedText = None
    receiver: ClippedText = None
    origin_address: ClippedText = None
    destination_address: ClippedText = None
    vehicle_plate: ClippedText = None
    trailer_plate: ClippedText = None
    driver_name: ClippedText = None
    cargo_description: ClippedText = None
    quantity: Annotated[str | None, BeforeValidator(_quantity_text)] = None
    unit: Annotated[str | None, BeforeValidator(normalize_unit)] = None
    planned_date: Annotated[date | None, BeforeValidator(_iso_date)] = None
