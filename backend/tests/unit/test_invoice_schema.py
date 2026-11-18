"""`InvoiceCreate` şeması: DB'ye ya da servise güvenmeden, doğrulama kuralları TEK BAŞINA.

Entegrasyon testlerinde şema hatası, DB kısıtının (örn. CK_invoices_period) ya da servis
kontrolünün ürettiği 422'den ayırt edilemez; bu yüzden şema burada ayrıca sınanır.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas.invoice import InvoiceCreate

VALID: dict[str, Any] = {"customer_id": 1, "note_ids": [1, 2], "invoice_date": date(2026, 11, 18)}


def test_valid_body_parses() -> None:
    parsed = InvoiceCreate(**VALID)
    assert parsed.note_ids == [1, 2] and parsed.period_start is None


def test_period_may_be_a_single_day_or_partial() -> None:
    InvoiceCreate(**VALID, period_start=date(2026, 11, 5), period_end=date(2026, 11, 5))
    InvoiceCreate(**VALID, period_start=date(2026, 11, 5))
    InvoiceCreate(**VALID, period_end=date(2026, 11, 5))


@pytest.mark.parametrize(
    "override",
    [
        {"note_ids": [3, 3]},
        {"note_ids": [1, 2, 1]},
        {"note_ids": []},
        {"note_ids": [0]},
        {"note_ids": list(range(1, 202))},
        {"customer_id": 0},
        {"customer_id": None},
        {"period_start": date(2026, 11, 30), "period_end": date(2026, 11, 1)},
        {"unexpected": 1},
    ],
    ids=[
        "dup",
        "dup-nonadjacent",
        "empty",
        "zero-id",
        "over-200",
        "zero-cust",
        "null-cust",
        "period",
        "extra",
    ],
)
def test_invalid_bodies_are_rejected_by_the_schema_itself(override: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        InvoiceCreate(**{**VALID, **override})


def test_exactly_two_hundred_notes_is_the_limit() -> None:
    InvoiceCreate(**{**VALID, "note_ids": list(range(1, 201))})
