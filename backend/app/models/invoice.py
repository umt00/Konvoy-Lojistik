"""`invoices` tablosu: faturalama kaydı (ay sonu birleştirme).

Sistemdeki fatura resmî e-Fatura/e-Arşiv DEĞİLDİR; resmî belge muhasebe programında kesilir ve
numarası `external_invoice_number` alanına yazılır (§2.1). Oranlar fatura anında kopyalanır
(parametrik, koda gömülmez). Para: asla float.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CHAR, BigInteger, Date, Numeric, Unicode, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base, TenantOwned

INVOICE_STATUSES = ("DRAFT", "ISSUED", "CANCELLED")


class Invoice(TenantOwned, Base):
    __tablename__ = "invoices"
    # OQ-14: tabloda AFTER trigger var (014); ORM INSERT/UPDATE `OUTPUT` kullanmamalı.
    __table_args__ = ({"implicit_returning": False},)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # İç numara (F-2026-0001), `sp_next_document_number` ile üretilir.
    invoice_number: Mapped[str] = mapped_column(Unicode(30), nullable=False)
    # Resmî e-Fatura/e-Arşiv numarası: muhasebe programından geri yazılır.
    external_invoice_number: Mapped[str | None] = mapped_column(Unicode(30), nullable=True)
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False, server_default=text("'TRY'"))
    subtotal: Mapped[Decimal] = mapped_column(
        Numeric(18, 2), nullable=False, server_default=text("0")
    )
    vat_rate: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False)
    vat_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2), nullable=False, server_default=text("0")
    )
    # 0 ya da 0.2000 (2/10 tevkifat).
    withholding_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 4), nullable=False, server_default=text("0")
    )
    withholding_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2), nullable=False, server_default=text("0")
    )
    # grand_total = subtotal + KDV; payable_total = grand_total - tevkifat (cari borç budur).
    grand_total: Mapped[Decimal] = mapped_column(
        Numeric(18, 2), nullable=False, server_default=text("0")
    )
    payable_total: Mapped[Decimal] = mapped_column(
        Numeric(18, 2), nullable=False, server_default=text("0")
    )
    status: Mapped[str] = mapped_column(Unicode(20), nullable=False, server_default=text("'DRAFT'"))
    issued_at: Mapped[datetime | None] = mapped_column(DATETIME2_0, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DATETIME2_0, nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Unicode(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
