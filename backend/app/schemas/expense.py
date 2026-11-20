"""Gider şemaları (P5). Para `Decimal`; `float` yok (ADR-13).

Gider ARACA bağlıdır, sefer opsiyoneldir (BR-EXP-01). Gider HİÇBİR ZAMAN fatura ya da cariye
yazılmaz (BR-EXP-02); silinmez, iptal edilir (BR-EXP-03).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.money import Money, PositiveMoney
from app.schemas.common import Opt100, Opt500

ExpenseType = Literal["FUEL", "TOLL", "MAINTENANCE", "REPAIR", "TIRE", "DRIVER_ADVANCE", "OTHER"]


class ExpenseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vehicle_id: int = Field(ge=1, description="Gideri yapan araç (zorunlu).")
    job_id: int | None = Field(
        default=None,
        ge=1,
        description="İlgili sefer (opsiyonel). Aracı farklıysa UYARI, engel değil.",
    )
    expense_type: ExpenseType
    amount: PositiveMoney = Field(description="KDV DAHİL tutar.")
    expense_date: date = Field(description="Gider günü (İstanbul); gelecekte olamaz.")
    document_reference: Opt100 = Field(default=None, description="Fiş/fatura no.")
    description: Opt500 = None


class ExpenseCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500, description="İptal gerekçesi (zorunlu).")


class ExpenseWarning(BaseModel):
    code: Literal["VEHICLE_MISMATCH"]
    field: str
    message: str


class ExpenseOut(BaseModel):
    id: int
    vehicle_id: int
    vehicle_plate: str
    job_id: int | None
    job_number: str | None
    expense_type: ExpenseType
    amount: Money
    currency: str
    expense_date: date
    document_reference: str | None
    description: str | None
    is_cancelled: bool
    created_at: datetime
    warnings: list[ExpenseWarning] = Field(
        description="Engel olmayan uyarılar (BR-EXP-01): gider yine de kaydedilmiştir."
    )
