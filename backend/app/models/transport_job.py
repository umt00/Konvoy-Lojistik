"""`transport_jobs` tablosu: seferler (değişebilen operasyon kaydı, ADR-02).

Resmi belge (irsaliye) ayrı tablodadır ve DEĞİŞMEZ; sefer ise durumuna göre değişir. İki ayrı durum:
  execution_status : DRAFT -> DISPATCHED -> DELIVERED  (ya da CANCELLED)
  invoicing_status : UNBILLED <-> INVOICED

`row_version` SQL Server ROWVERSION'dır: kayıt her değiştiğinde sunucu günceller (iyimser kilit).
ORM bunu YAZMAZ (server_default/onupdate FetchedValue), yalnızca UPDATE'in WHERE'ine koyar
(`version_id_col`); başka biri araya girerse güncelleme 0 satır etkiler ve `StaleDataError` olur.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CHAR, BigInteger, Date, FetchedValue, Numeric, Unicode, text
from sqlalchemy.dialects.mssql import ROWVERSION
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base, TenantOwned


class TransportJob(TenantOwned, Base):
    __tablename__ = "transport_jobs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_number: Mapped[str] = mapped_column(Unicode(20), nullable=False)  # S-2026-000123
    customer_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)  # fatura muhatabı
    shipper_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    receiver_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    origin_address: Mapped[str | None] = mapped_column(Unicode(500), nullable=True)
    destination_address: Mapped[str | None] = mapped_column(Unicode(500), nullable=True)
    vehicle_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    trailer_plate: Mapped[str | None] = mapped_column(Unicode(15), nullable=True)
    driver_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cargo_description: Mapped[str | None] = mapped_column(Unicode(500), nullable=True)
    actual_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    unit: Mapped[str | None] = mapped_column(Unicode(10), nullable=True)
    product_code: Mapped[str | None] = mapped_column(Unicode(50), nullable=True)  # 013
    price_type: Mapped[str] = mapped_column(
        Unicode(20), nullable=False, server_default=text("'PER_UNIT'")
    )
    billable_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False, server_default=text("'TRY'"))
    shipper_waybill_ref: Mapped[str | None] = mapped_column(Unicode(100), nullable=True)
    planned_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DATETIME2_0, nullable=True)
    execution_status: Mapped[str] = mapped_column(
        Unicode(20), nullable=False, server_default=text("'DRAFT'")
    )
    invoicing_status: Mapped[str] = mapped_column(
        Unicode(20), nullable=False, server_default=text("'UNBILLED'")
    )
    cancel_reason: Mapped[str | None] = mapped_column(Unicode(500), nullable=True)
    notes: Mapped[str | None] = mapped_column(Unicode(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DATETIME2_0, nullable=True)
    row_version: Mapped[bytes] = mapped_column(
        ROWVERSION, nullable=False, server_default=FetchedValue(), server_onupdate=FetchedValue()
    )

    __mapper_args__ = {  # noqa: RUF012 (SQLAlchemy sözleşmesi: sınıf düzeyi sözlük)
        "version_id_col": row_version,
        "version_id_generator": False,  # sürümü SQL Server üretir, SQLAlchemy değil
        "eager_defaults": True,  # INSERT/UPDATE sonrası yeni row_version hemen okunur
    }
