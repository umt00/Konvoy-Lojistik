"""Cari hesap şemaları (P4-4). Para `Decimal`; `float` yok (ADR-13).

İşaret kuralı: bakiye = Σ borç − Σ alacak (BR-LED-02). POZİTİF bakiye = müşteri bize borçlu.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.money import Money, PositiveMoney
from app.schemas.common import Opt100, Opt500

EntryType = Literal["OPENING", "INVOICE", "PAYMENT", "REVERSAL", "ADJUSTMENT"]
PaymentMethod = Literal["CASH", "BANK_TRANSFER", "CHEQUE", "CARD", "OTHER"]


class PaymentCreate(BaseModel):
    """Tahsilat (BR-LED-03): müşteriden ALACAK. Kısmi ve fazla tahsilat serbesttir."""

    model_config = ConfigDict(extra="forbid")

    party_id: int = Field(ge=1, description="Ödemeyi yapan müşteri.")
    amount: PositiveMoney
    payment_date: date = Field(description="Tahsilat günü (İstanbul); gelecekte olamaz.")
    payment_method: PaymentMethod
    document_reference: Opt100 = Field(default=None, description="Dekont/çek no.")
    description: Opt500 = None
    invoice_id: int | None = Field(
        default=None, ge=1, description="Bilgi amaçlı (düzenlenmiş, aynı müşterinin faturası)."
    )


class ReverseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=480, description="Ters kayıt gerekçesi (zorunlu).")


class OpeningCreate(BaseModel):
    """Açılış bakiyesi (BR-LED-05, D9): yalnız ADMIN, taraf başına tek (ters çevrilmemiş)."""

    model_config = ConfigDict(extra="forbid")

    party_id: int = Field(ge=1)
    amount: PositiveMoney
    direction: Literal["DEBIT", "CREDIT"] = Field(
        description="DEBIT: müşteri bize borçlu. CREDIT: biz müşteriye borçluyuz (avans)."
    )
    entry_date: date
    description: Opt500 = None


class LedgerEntryOut(BaseModel):
    id: int
    party_id: int
    entry_type: EntryType
    entry_date: date
    debit: Money
    credit: Money
    currency: str
    payment_method: PaymentMethod | None
    document_reference: str | None
    description: str | None
    invoice_id: int | None
    invoice_number: str | None
    reversal_of_id: int | None
    reversed: bool = Field(description="Bu kayıt bir ters kayıtla çevrilmiş mi.")
    created_at: datetime


class StatementLine(LedgerEntryOut):
    balance: Money = Field(description="Bu satır DAHİL yürüyen bakiye (devir dahil).")


class StatementOut(BaseModel):
    """Cari ekstre (BR-LED-04): dönem başı devir + hareketler + yürüyen bakiye.

    `entries` sayfalıdır (`meta.total` toplam satır); devir, toplamlar ve kapanış TÜM dönemi
    kapsar, sayfaya göre değişmez.
    """

    party_id: int
    party_name: str
    currency: str
    date_from: date | None
    date_to: date | None
    opening_balance: Money = Field(description="`date_from`'dan ÖNCEKİ hareketlerin bakiyesi.")
    total_debit: Money
    total_credit: Money
    closing_balance: Money
    entries: list[StatementLine]


class BalanceRow(BaseModel):
    party_id: int
    party_name: str
    currency: str
    total_debit: Money
    total_credit: Money
    balance: Money = Field(description="Borç − alacak. Pozitif: müşteri borçlu.")
    entry_count: int
    last_entry_date: date | None
