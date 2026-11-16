"""İrsaliye (taşıma/sevk irsaliyesi) şemaları.

`snapshot`, belgeye basılan DONMUŞ değerlerdir (`ss_*` kolonları, öneksiz). Şoför T.C. kimlik no
(`ss_driver_identity_number`) hiçbir yanıtta dönmez (KVKK, OQ-05).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.money import Quantity
from app.schemas.transport import JobUnit

IdempotencyKey = Annotated[
    str,
    Field(
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9._:\-]+$",
        description="İstemcinin ürettiği benzersiz anahtar (UUID önerilir). Çift tıklama koruması.",
    ),
]


class IssueNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series_id: int | None = Field(
        default=None,
        ge=1,
        description="Koçan aralığı. Tek aktif aralık varsa verilmeyebilir (BR-NOTE-04).",
    )
    dispatch_date: date | None = Field(
        default=None, description="Fiili Sevk Tarihi. Verilmezse planlanan tarih, o da yoksa bugün."
    )


class NoteSnapshot(BaseModel):
    carrier_title: str
    carrier_tax_office: str
    carrier_tax_number: str
    carrier_address: str
    shipper_title: str
    shipper_address: str
    shipper_tax_office: str | None
    shipper_tax_number: str | None
    shipper_email: str | None
    shipper_phone: str | None
    receiver_title: str
    receiver_address: str
    receiver_tax_office: str | None
    receiver_tax_number: str | None
    receiver_email: str | None
    receiver_phone: str | None
    origin: str
    destination: str
    vehicle_plate: str
    trailer_plate: str | None
    vehicle_owner_title: str | None
    driver_name: str
    cargo_description: str
    quantity: Quantity
    unit: JobUnit
    product_code: str | None
    shipper_waybill_ref: str | None
    dispatch_date: date | None
    notes: str | None


class NoteOut(BaseModel):
    id: int
    job_id: int
    job_number: str
    status: Literal["ISSUED", "CANCELLED"]
    document_number: str = Field(description="Matbu formun numarası, örn. A-000123.")
    series_code: str
    sequence_number: int
    issue_date: date
    issued_at: datetime
    issued_by: int
    print_count: int
    template_version: str
    snapshot: NoteSnapshot
