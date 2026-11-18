"""Faturalama şemaları (P4). Para ve miktar `Decimal`; `float` yok (ADR-13)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.money import Money, NonNegativeMoney, Quantity, Rate
from app.schemas.transport import JobUnit, NonNegQuantity, PriceType, RowVersion


class ReadyItem(BaseModel):
    """Faturaya hazır (ya da hazır olmaya aday) bir sefer + aktif irsaliyesi."""

    job_id: int
    job_number: str
    note_id: int
    document_number: str
    issue_date: date
    delivered_at: datetime
    customer_id: int | None
    customer_name: str | None
    shipper_title: str
    receiver_title: str
    origin: str
    destination: str
    cargo_description: str
    vehicle_plate: str
    actual_quantity: Quantity | None
    billable_quantity: Quantity | None
    unit: JobUnit | None
    price_type: PriceType
    unit_price: NonNegativeMoney | None
    row_version: str = Field(description="`bulk-pricing` isteğinde geri gönderilir.")
    # Fatura kalemi önizlemesi (BR-INV-03). Fiyatlanamıyorsa boş; nedeni `missing_fields`.
    preview_quantity: Quantity | None
    preview_unit: str | None
    preview_total: Money | None
    ready: bool = Field(description="Taslağa eklenebilir mi (eksik alan yok).")
    missing_fields: list[str] = Field(description="Eksik ya da geçersiz alan adları.")


class BulkPricingItem(BaseModel):
    """Bir seferin fiyat alanları. TAMAMI yazılır (`billable_quantity: null` = fiiliyi kullan)."""

    model_config = ConfigDict(extra="forbid")

    job_id: int = Field(ge=1)
    row_version: RowVersion
    price_type: PriceType
    unit_price: NonNegativeMoney
    billable_quantity: NonNegQuantity | None = None


class BulkPricingResult(BaseModel):
    job_id: int
    job_number: str
    changed: bool = Field(description="Değer değişmediyse yazma ve iz yoktur.")
    row_version: str = Field(description="Güncel sürüm (değişmediyse eskisi).")


InvoiceStatus = Literal["DRAFT", "ISSUED", "CANCELLED"]


class InvoiceCreate(BaseModel):
    """Taslak fatura isteği (BR-INV-01/02). Kalemler irsaliyelerden üretilir."""

    model_config = ConfigDict(extra="forbid")

    customer_id: int = Field(ge=1, description="Fatura muhatabı (müşteri rolü olmalı).")
    note_ids: list[Annotated[int, Field(ge=1)]] = Field(
        min_length=1, max_length=200, description="Faturalanacak irsaliyeler (yinelenmez)."
    )
    invoice_date: date
    period_start: date | None = None
    period_end: date | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if len(set(self.note_ids)) != len(self.note_ids):
            raise ValueError("note_ids yinelenen irsaliye içeriyor")
        if (
            self.period_start is not None
            and self.period_end is not None
            and self.period_end < self.period_start
        ):
            raise ValueError("period_end, period_start'tan önce olamaz")
        return self


class InvoiceItemOut(BaseModel):
    id: int
    transport_note_id: int
    job_id: int
    document_number: str
    description: str
    quantity: Quantity
    unit: str
    unit_price: Money
    line_total: Money
    is_active: bool


class InvoiceSummary(BaseModel):
    id: int
    invoice_number: str
    external_invoice_number: str | None
    customer_id: int
    customer_name: str | None
    invoice_date: date
    status: InvoiceStatus
    currency: str
    subtotal: Money
    vat_amount: Money
    withholding_amount: Money
    grand_total: Money
    payable_total: Money = Field(description="Ödenecek tutar; ISSUED olunca cari borç budur.")
    item_count: int
    issued_at: datetime | None
    cancelled_at: datetime | None


class InvoiceDetail(InvoiceSummary):
    period_start: date | None
    period_end: date | None
    vat_rate: Rate
    withholding_rate: Rate
    cancel_reason: str | None
    created_at: datetime
    items: list[InvoiceItemOut]


class InvoiceCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500, description="İptal gerekçesi (zorunlu).")


class ExternalNumberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    external_invoice_number: str = Field(
        min_length=1, max_length=30, description="Muhasebe programındaki resmî fatura no / ETTN."
    )
