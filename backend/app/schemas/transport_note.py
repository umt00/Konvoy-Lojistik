"""İrsaliye (taşıma/sevk irsaliyesi) şemaları.

`snapshot`, belgeye basılan DONMUŞ değerlerdir (`ss_*` kolonları, öneksiz). Şoför T.C. kimlik no
(`ss_driver_identity_number`) hiçbir yanıtta dönmez (KVKK, OQ-05).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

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


CancelReason = Literal["SPOILED_FORM", "WRONG_DATA", "JOB_CANCELLED", "OTHER"]
NoteStatus = Literal["ISSUED", "CANCELLED"]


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
    status: NoteStatus
    document_number: str = Field(description="Matbu formun numarası, örn. A-000123.")
    series_code: str
    sequence_number: int
    daily_sequence: int = Field(description='Formdaki "Sıra": o gün şirketin kaçıncı irsaliyesi.')
    issue_date: date
    issued_at: datetime
    issued_by: int
    print_count: int
    last_printed_at: datetime | None = None
    template_version: str
    cancel_reason_code: CancelReason | None = None
    cancel_reason_text: str | None = None
    cancelled_at: datetime | None = None
    cancelled_by: int | None = None
    snapshot: NoteSnapshot


class NoteEventOut(BaseModel):
    id: int
    event_type: str
    user_id: int
    occurred_at: datetime
    detail: str | None


class NoteDetail(NoteOut):
    """Belge + olay geçmişi (en eski olay önce)."""

    events: list[NoteEventOut]


class NoteSummary(BaseModel):
    """Liste satırı: ekranın ihtiyacı olan özet (tamamı `ss_*` kolonlarından)."""

    id: int
    job_id: int
    job_number: str
    status: NoteStatus
    document_number: str
    daily_sequence: int
    issue_date: date
    print_count: int
    shipper_title: str
    receiver_title: str
    vehicle_plate: str
    origin: str
    destination: str
    cargo_description: str
    quantity: Quantity
    unit: JobUnit
    cancel_reason_code: CancelReason | None = None
    cancelled_at: datetime | None = None


class PrintData(BaseModel):
    """Baskı verisi: YALNIZCA `ss_*` + belge no + şablon sürümü (BR-PRINT-01)."""

    note_id: int
    document_number: str
    daily_sequence: int = Field(description='Formdaki "Sıra".')
    template_version: str
    print_count: int = Field(description="Bu baskı DAHİL toplam baskı sayısı.")
    is_reprint: bool
    printed_at: datetime
    snapshot: NoteSnapshot


class ConfirmPrintRequest(BaseModel):
    """Operatörün onayladığı baskı isteğinin sayaç değeri."""

    model_config = ConfigDict(extra="forbid")

    print_count: int = Field(ge=1)


class CancelNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # JOB_CANCELLED yalnızca sefer iptalinden gelir; doğrudan seçilemez.
    reason_code: Literal["SPOILED_FORM", "WRONG_DATA", "OTHER"]
    reason_text: str | None = Field(default=None, max_length=500)


class DeliverJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delivered_at: AwareDatetime | None = Field(
        default=None, description="Teslim zamanı (saat dilimli). Verilmezse şimdi."
    )


class CancelJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500)
