"""Ham çıkarımdan form ÖNERİSİ (`DispatchDraft`) üretir. Saf fonksiyon: DB'ye yazmaz (BR-AI-01).

Burada: plaka normalizasyonu, firma/araç/şoför eşleştirme (BR-AI-03), Türkçe miktar ayrıştırma ve
belirsizlik uyarısı (BR-JOB-06), eksik alan uyarıları. Hiçbir kart açılmaz; kayıtta olmayan değer
"yeni" işaretlenir.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.ai.extraction import Extraction
from app.ai.matching import match_named, match_plate, similarity
from app.core.money import q_qty
from app.core.plates import PlateError, normalize_plate
from app.core.quantity import parse_turkish_quantity
from app.schemas.ai import Candidate, DispatchDraft


@dataclass(frozen=True, slots=True)
class Cards:
    """Eşleştirme için tenant kartları (yalnız id ve ad; TC kimlik YOK)."""

    parties: list[tuple[int, str, bool, bool, bool]]  # id, ad, müşteri?, gönderen?, alıcı?
    vehicles: list[tuple[int, str]]
    drivers: list[tuple[int, str]]


_ROLE_LABEL = {"customer": "müşteri", "shipper": "gönderen", "receiver": "alıcı"}
_ROLE_INDEX = {"customer": 2, "shipper": 3, "receiver": 4}


def _match_party(
    raw: str | None,
    cards: Cards,
    role: Literal["customer", "shipper", "receiver"],
    warnings: list[str],
) -> list[Candidate]:
    """Rol sahibi firmalar arasında eşleştirir. Firma KAYITLI ama o rolde değilse uyarır."""
    index = _ROLE_INDEX[role]
    with_role = [(p[0], p[1]) for p in cards.parties if p[index]]
    candidates = match_named(raw, with_role)
    if raw and candidates and candidates[0].id is None:
        others = [(p[0], p[1]) for p in cards.parties if not p[index]]
        for _, name in others:
            if similarity(raw, name) >= 0.80:
                warnings.append(
                    f"'{name}' kayıtlı ama {_ROLE_LABEL[role]} olarak işaretli değil; "
                    "firma kartını güncelleyin."
                )
                break
    return candidates


def build_draft(
    extraction: Extraction,
    cards: Cards,
    *,
    source: Literal["LLM", "FALLBACK"],
    warnings: list[str],
) -> DispatchDraft:
    notes = list(warnings)

    trailer = None
    if extraction.trailer_plate:
        try:
            trailer = normalize_plate(extraction.trailer_plate)
        except PlateError:
            notes.append(f"Dorse plakası geçersiz ve yok sayıldı: {extraction.trailer_plate}")

    quantity: Decimal | None = None
    if extraction.quantity:
        try:
            parsed = parse_turkish_quantity(extraction.quantity)
        except ValueError:
            notes.append(f"Miktar anlaşılamadı: '{extraction.quantity}'. Elle girin.")
        else:
            if parsed.value <= 0:
                notes.append("Miktar sıfırdan büyük olmalı; elle girin.")
            else:
                quantity = q_qty(parsed.value)
                if parsed.ambiguous:  # BR-JOB-06: sessiz yorum yok, onay iste
                    unit = extraction.unit or "birim"
                    notes.append(
                        f"Miktar belirsiz: '{extraction.quantity}' {quantity} {unit} olarak "
                        "yorumlandı (Türkçe biçim: '.' binlik, ',' ondalık). Değeri kontrol edin."
                    )
    if quantity is not None and extraction.unit is None:
        notes.append("Birim anlaşılamadı; seçin.")

    draft = DispatchDraft(
        customer=_match_party(extraction.customer, cards, "customer", notes),
        shipper=_match_party(extraction.shipper, cards, "shipper", notes),
        receiver=_match_party(extraction.receiver, cards, "receiver", notes),
        origin_address=extraction.origin_address,
        destination_address=extraction.destination_address,
        vehicle=match_plate(extraction.vehicle_plate, cards.vehicles),
        trailer_plate=trailer,
        driver=match_named(extraction.driver_name, cards.drivers),
        cargo_description=extraction.cargo_description,
        quantity=quantity,
        unit=extraction.unit,  # type: ignore[arg-type]
        planned_date=extraction.planned_date,
        source=source,
        warnings=notes,
    )
    missing = [
        label
        for label, empty in (
            ("plaka", not draft.vehicle),
            ("miktar", draft.quantity is None),
            ("çıkış/varış yeri", not (draft.origin_address and draft.destination_address)),
            ("şoför", not draft.driver),
            ("tarih", draft.planned_date is None),
        )
        if empty
    ]
    if missing:
        draft.warnings.append("Metinde bulunamayan alanlar: " + ", ".join(missing) + ".")
    return draft
