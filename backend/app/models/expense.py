"""`expenses` tablosu: araç gideri (yakıt, HGS, bakım...). Müşteri faturasına ve cariye karışmaz.

`job_id` boş olabilir: araç gideri seferden bağımsız da olabilir (BR-EXP-02). İptal fiziksel
silme yerine `is_cancelled` ile yapılır (iş tablolarında hard delete yok, VUK 253).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CHAR, BigInteger, Boolean, Date, Numeric, Unicode, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base, TenantOwned

EXPENSE_TYPES = ("FUEL", "TOLL", "MAINTENANCE", "REPAIR", "TIRE", "DRIVER_ADVANCE", "OTHER")


class Expense(TenantOwned, Base):
    __tablename__ = "expenses"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    vehicle_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    job_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    expense_type: Mapped[str] = mapped_column(Unicode(20), nullable=False)
    # KDV dahil tutar. Para: asla float.
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False, server_default=text("'TRY'"))
    expense_date: Mapped[date] = mapped_column(Date, nullable=False)
    # Fiş/fatura no.
    document_reference: Mapped[str | None] = mapped_column(Unicode(100), nullable=True)
    description: Mapped[str | None] = mapped_column(Unicode(500), nullable=True)
    is_cancelled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
