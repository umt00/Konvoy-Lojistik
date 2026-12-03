"""`transport_notes` (irsaliye, DEĞİŞMEZ belge) ve `transport_note_events` tabloları (ADR-02).

Belgeye basılan her değer düzenleme anında `ss_*` kolonlarına KOPYALANIR (snapshot) ve sonra
değişmez: veritabanı trigger'ı (TR_transport_notes_immutable, 013) bunu zorlar. Baskı ve yeniden
baskı YALNIZCA bu kolonlardan üretilir; kartlardan (araç, firma) asla yeniden hesaplanmaz.

`implicit_returning=False`: tablolarda trigger vardır (OQ-14). SQL Server, trigger'lı tabloda
`OUTPUT` (INTO'suz) kullanan DML'e izin vermez; bu ayar kimliği `OUTPUT` yerine ayrı sorguyla okur.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Date, Integer, Numeric, Unicode, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base, TenantOwned


class TransportNote(TenantOwned, Base):
    __tablename__ = "transport_notes"
    __table_args__ = {"implicit_returning": False}  # noqa: RUF012 (SQLAlchemy sözleşmesi)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    series_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    series_code: Mapped[str] = mapped_column(Unicode(10), nullable=False)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    document_number: Mapped[str] = mapped_column(Unicode(30), nullable=False)  # A-000123
    status: Mapped[str] = mapped_column(
        Unicode(20), nullable=False, server_default=text("'ISSUED'")
    )
    issue_date: Mapped[date] = mapped_column(Date, nullable=False)  # düzenleme tarihi (yerel)
    # "Sıra": o gün şirketin düzenlediği irsaliyelerin kaçıncısı (016). Şirket geneli, iptaller
    # dahil, boşluksuz; sp_next_daily_sequence verir, DEĞİŞMEZDİR (trigger korur).
    daily_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    issued_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    issued_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
    print_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_printed_at: Mapped[datetime | None] = mapped_column(DATETIME2_0, nullable=True)
    last_printed_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cancel_reason_code: Mapped[str | None] = mapped_column(Unicode(20), nullable=True)
    cancel_reason_text: Mapped[str | None] = mapped_column(Unicode(500), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DATETIME2_0, nullable=True)
    cancelled_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(Unicode(64), nullable=True)
    template_version: Mapped[str] = mapped_column(Unicode(20), nullable=False)

    # ---- Snapshot (ss_*): düzenleme anında kopyalanır, sonra DEĞİŞMEZ ----
    ss_carrier_title: Mapped[str] = mapped_column(Unicode(200), nullable=False)
    ss_carrier_tax_office: Mapped[str] = mapped_column(Unicode(100), nullable=False)
    ss_carrier_tax_number: Mapped[str] = mapped_column(Unicode(11), nullable=False)
    ss_carrier_address: Mapped[str] = mapped_column(Unicode(500), nullable=False)
    ss_shipper_title: Mapped[str] = mapped_column(Unicode(200), nullable=False)
    ss_shipper_address: Mapped[str] = mapped_column(Unicode(500), nullable=False)
    ss_shipper_tax_office: Mapped[str | None] = mapped_column(Unicode(100), nullable=True)
    ss_shipper_tax_number: Mapped[str | None] = mapped_column(Unicode(11), nullable=True)
    ss_shipper_email: Mapped[str | None] = mapped_column(Unicode(254), nullable=True)
    ss_shipper_phone: Mapped[str | None] = mapped_column(Unicode(30), nullable=True)
    ss_receiver_title: Mapped[str] = mapped_column(Unicode(200), nullable=False)
    ss_receiver_address: Mapped[str] = mapped_column(Unicode(500), nullable=False)
    ss_receiver_tax_office: Mapped[str | None] = mapped_column(Unicode(100), nullable=True)
    ss_receiver_tax_number: Mapped[str | None] = mapped_column(Unicode(11), nullable=True)
    ss_receiver_email: Mapped[str | None] = mapped_column(Unicode(254), nullable=True)
    ss_receiver_phone: Mapped[str | None] = mapped_column(Unicode(30), nullable=True)
    ss_origin: Mapped[str] = mapped_column(Unicode(500), nullable=False)
    ss_destination: Mapped[str] = mapped_column(Unicode(500), nullable=False)
    ss_vehicle_plate: Mapped[str] = mapped_column(Unicode(15), nullable=False)
    ss_trailer_plate: Mapped[str | None] = mapped_column(Unicode(15), nullable=True)
    ss_vehicle_owner_title: Mapped[str | None] = mapped_column(Unicode(200), nullable=True)
    ss_driver_name: Mapped[str] = mapped_column(Unicode(150), nullable=False)
    # KVKK (OQ-05): şoför kimlik no varsayılan olarak forma BASILMAZ; kolon boş kalır.
    ss_driver_identity_number: Mapped[str | None] = mapped_column(Unicode(11), nullable=True)
    ss_cargo_description: Mapped[str] = mapped_column(Unicode(500), nullable=False)
    ss_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False)
    ss_unit: Mapped[str] = mapped_column(Unicode(10), nullable=False)
    ss_product_code: Mapped[str | None] = mapped_column(Unicode(50), nullable=True)
    ss_shipper_waybill_ref: Mapped[str | None] = mapped_column(Unicode(100), nullable=True)
    ss_dispatch_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    ss_notes: Mapped[str | None] = mapped_column(Unicode(1000), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class TransportNoteEvent(TenantOwned, Base):
    """İrsaliye olay geçmişi: yalnızca EKLENİR (UPDATE/DELETE trigger ile engelli)."""

    __tablename__ = "transport_note_events"
    __table_args__ = {"implicit_returning": False}  # noqa: RUF012

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    note_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(Unicode(20), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    detail: Mapped[str | None] = mapped_column(Unicode(500), nullable=True)
