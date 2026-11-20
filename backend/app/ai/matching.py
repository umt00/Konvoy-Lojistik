"""Çıkarılan adı/plakayı tenant kayıtlarıyla eşleştirme (BR-AI-03). Saf fonksiyonlar.

Normalize (Türkçe büyük/küçük harf, aksan, noktalama, şirket ekleri) + bulanık eşleşme (rapidfuzz).
Eşik 0.80; en çok 3 aday. Hiç aday yoksa değer "yeni" olarak işaretlenir (`id=None`): OTOMATİK KART
AÇILMAZ, karar operatördedir.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from rapidfuzz import fuzz

from app.core.plates import PlateError, normalize_plate
from app.schemas.ai import Candidate

THRESHOLD = 0.80
MAX_CANDIDATES = 3
_FOLD = str.maketrans("çğıöşüâîû", "cgiosuaiu")
# Eşleşmeyi bozan, bilgi taşımayan şirket ekleri.
_NOISE = {"ltd", "sti", "as", "san", "tic", "ve", "limited", "sirketi", "anonim", "a", "s"}


def normalize_text(value: str) -> str:
    """'Gebze Çimento A.Ş.' -> 'gebze cimento'. Türkçe i/İ/ı/I güvenli; aksan, noktalama atılır."""
    lowered = value.replace("İ", "i").replace("I", "ı").lower().translate(_FOLD)
    words = re.sub(r"[^a-z0-9\s]", " ", lowered).split()
    return " ".join(w for w in words if w not in _NOISE)


def similarity(query: str, candidate: str) -> float:
    """0..1. Kelime sırası ve eksik kelimeler tolere edilir; çok kısa metinde 'içinde geçme' yok."""
    q, c = normalize_text(query), normalize_text(candidate)
    if not q or not c:
        return 0.0
    score = fuzz.token_sort_ratio(q, c)
    if min(len(q), len(c)) >= 5:
        score = max(score, fuzz.partial_ratio(q, c))
    return round(score / 100, 2)


def match_named(raw: str | None, items: Sequence[tuple[int, str]]) -> list[Candidate]:
    """Ada göre en çok 3 aday (skor azalan). Aday yoksa 'yeni' işaretli satır; boş girdi -> []."""
    if not raw:
        return []
    scored = sorted(
        ((similarity(raw, label), item_id, label) for item_id, label in items),
        key=lambda t: (-t[0], t[1]),
    )
    good = [Candidate(id=i, label=label, score=s) for s, i, label in scored if s >= THRESHOLD]
    return good[:MAX_CANDIDATES] or [Candidate(id=None, label=raw, score=0.0)]


def match_plate(raw: str | None, vehicles: Sequence[tuple[int, str]]) -> list[Candidate]:
    """Plakada boşluk/tire/büyük-küçük harf önemsizdir; tam eşleşme 1.0, yazım hatası bulanık."""
    if not raw:
        return []
    try:
        wanted = normalize_plate(raw)
    except PlateError:
        return [Candidate(id=None, label=raw, score=0.0)]
    scored = sorted(
        (
            (1.0 if plate == wanted else round(fuzz.ratio(wanted, plate) / 100, 2), vid, plate)
            for vid, plate in vehicles
        ),
        key=lambda t: (-t[0], t[1]),
    )
    good = [Candidate(id=v, label=p, score=s) for s, v, p in scored if s >= THRESHOLD]
    return good[:MAX_CANDIDATES] or [Candidate(id=None, label=wanted, score=0.0)]
