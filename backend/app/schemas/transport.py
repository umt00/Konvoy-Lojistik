"""Sefer şemaları (Pydantic v2). İstek/yanıt sözleşmesi.

`tenant_id`, durum alanları (`execution_status`, `invoicing_status`), `job_number`, `currency`
isteğe KONMAZ: durumlar yalnız eylem uç noktalarıyla (issue-note, deliver, cancel...) değişir
(ADR-10), numarayı servis üretir (BR-JOB-02), para birimi MVP'de yalnız TRY'dir (ADR-13).

PATCH semantiği: gönderilmeyen alan değişmez; boş olabilen alana `null` = temizle; zorunlu alana
`null` = 422. `row_version` ZORUNLUDUR (iyimser kilit: bayat sürüm 409 CONCURRENT_MODIFICATION).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.money import NonNegativeMoney, Quantity
from app.schemas.common import Opt50, Opt100, Opt500, Opt1000, OptPlate

JobUnit = Literal["TON", "KG", "PIECE", "PALLET", "M3"]
PriceType = Literal["PER_TRIP", "PER_UNIT"]
ExecutionStatus = Literal["DRAFT", "DISPATCHED", "DELIVERED", "CANCELLED"]
InvoicingStatus = Literal["UNBILLED", "INVOICED"]

NonNegQuantity = Annotated[Quantity, Field(ge=0)]
RowVersion = Annotated[
    str,
    Field(
        pattern=r"^[0-9a-fA-F]{16}$",
        description="Okunan kaydın `row_version` değeri (16 hane hex). Bayatsa 409.",
    ),
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class JobBody(_Strict):
    """Create/update ortak alanları. Hepsi isteğe bağlı (taslak eksik olabilir, BR-JOB-01)."""

    customer_id: int | None = Field(default=None, ge=1, description="Fatura muhatabı.")
    shipper_id: int | None = Field(default=None, ge=1, description="Malı gönderen.")
    receiver_id: int | None = Field(default=None, ge=1, description="Malı alan.")
    origin_address: Opt500 = None
    destination_address: Opt500 = None
    vehicle_id: int | None = Field(default=None, ge=1)
    trailer_plate: OptPlate = None
    driver_id: int | None = Field(default=None, ge=1)
    cargo_description: Opt500 = None
    actual_quantity: NonNegQuantity | None = Field(
        default=None, description="Fiilen taşınan miktar; irsaliyeye basılır."
    )
    unit: JobUnit | None = None
    product_code: Opt50 = None
    price_type: PriceType | None = None
    billable_quantity: NonNegQuantity | None = Field(
        default=None, description="Faturalanacak miktar (asgari tonaj vb., BR-JOB-05)."
    )
    unit_price: NonNegativeMoney | None = Field(
        default=None, description="PER_UNIT: birim fiyat. PER_TRIP: sefer bedeli."
    )
    shipper_waybill_ref: Opt100 = None
    planned_date: date | None = None
    notes: Opt1000 = None


class JobCreate(JobBody):
    price_type: PriceType = "PER_UNIT"


class JobUpdate(JobBody):
    row_version: RowVersion

    @model_validator(mode="after")
    def _required_not_null(self) -> Self:
        if "price_type" in self.model_fields_set and self.price_type is None:
            raise ValueError("'price_type' boş (null) olamaz")
        return self


class JobOut(BaseModel):
    id: int
    job_number: str
    execution_status: ExecutionStatus
    invoicing_status: InvoicingStatus
    customer_id: int | None
    customer_name: str | None
    shipper_id: int | None
    shipper_name: str | None
    receiver_id: int | None
    receiver_name: str | None
    origin_address: str | None
    destination_address: str | None
    vehicle_id: int | None
    vehicle_plate: str | None
    trailer_plate: str | None
    driver_id: int | None
    driver_name: str | None
    cargo_description: str | None
    actual_quantity: Quantity | None
    unit: JobUnit | None
    product_code: str | None
    price_type: PriceType
    billable_quantity: Quantity | None
    unit_price: NonNegativeMoney | None
    currency: str
    shipper_waybill_ref: str | None
    planned_date: date | None
    delivered_at: datetime | None
    cancel_reason: str | None
    notes: str | None
    created_at: datetime
    updated_at: datetime | None
    row_version: str = Field(description="Güncellerken geri gönderilir (iyimser kilit).")
