"""Faturalama şemaları (P4). Para ve miktar `Decimal`; `float` yok (ADR-13)."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.core.money import Money, NonNegativeMoney, Quantity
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
