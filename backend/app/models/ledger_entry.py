"""`ledger_entries` tablosu: cari hareketler. YALNIZCA EKLEME (BR-LED).

Satır güncellenemez ve silinemez (trigger, migration 004). Düzeltme = `REVERSAL` türünde ters
kayıt (`reversal_of_id`) + yeni kayıt. Bakiye = Σborç − Σalacak. Bir kayıtta ya borç ya alacak
dolu olur, ikisi birden olmaz (CHECK).

OQ-14: tabloda trigger olduğu için ORM, INSERT'te `OUTPUT inserted.*` kullanmamalıdır.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CHAR, BigInteger, Date, Numeric, Unicode, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base, TenantOwned

ENTRY_TYPES = ("OPENING", "INVOICE", "PAYMENT", "REVERSAL", "ADJUSTMENT")
PAYMENT_METHODS = ("CASH", "BANK_TRANSFER", "CHEQUE", "CARD", "OTHER")


class LedgerEntry(TenantOwned, Base):
    __tablename__ = "ledger_entries"
    __table_args__ = ({"implicit_returning": False},)  # OQ-14

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # Hangi müşterinin carisi.
    party_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    entry_type: Mapped[str] = mapped_column(Unicode(20), nullable=False)
    invoice_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # REVERSAL kaydında dolu: bu kayıt hangi kaydı ters çeviriyor.
    reversal_of_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    debit: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, server_default=text("0"))
    credit: Mapped[Decimal] = mapped_column(
        Numeric(18, 2), nullable=False, server_default=text("0")
    )
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False, server_default=text("'TRY'"))
    payment_method: Mapped[str | None] = mapped_column(Unicode(20), nullable=True)
    # Dekont no vb.
    document_reference: Mapped[str | None] = mapped_column(Unicode(100), nullable=True)
    description: Mapped[str | None] = mapped_column(Unicode(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
