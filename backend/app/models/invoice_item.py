"""`invoice_items` tablosu: fatura kalemi (irsaliye-fatura bağı).

`ss_*` kolonları fatura anındaki değerlerin kopyasıdır. Fatura iptal edilince kalem silinmez,
`is_active = 0` yapılır; böylece aynı irsaliye yeni bir faturaya eklenebilir (BR-INV-07/08).
Bir irsaliye aynı anda en fazla bir AKTİF kalemde bulunur (filtreli UNIQUE, migration 002).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, Numeric, Unicode, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base, TenantOwned


class InvoiceItem(TenantOwned, Base):
    __tablename__ = "invoice_items"
    # OQ-14: tabloda AFTER trigger var (014); ORM INSERT/UPDATE `OUTPUT` kullanmamalı.
    __table_args__ = ({"implicit_returning": False},)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    invoice_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    transport_note_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Sorgu kolaylığı için tekrarlanır; irsaliyenin seferiyle aynı olmak zorundadır (migration 006).
    job_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # "A-000123 · İzmit → Ankara · Çimento"
    ss_description: Mapped[str] = mapped_column(Unicode(500), nullable=False)
    # Faturalanan miktar (PER_TRIP'te 1); fiili miktardan farklı olabilir (BR-JOB-05).
    ss_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False)
    # TON, KG, PIECE, PALLET, M3 ya da TRIP (sefer başı).
    ss_unit: Mapped[str] = mapped_column(Unicode(10), nullable=False)
    ss_unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    # ROUND(miktar x birim fiyat, 2)
    line_total: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
