"""`parties` tablosu: firmalar (müşteri, gönderen, alıcı)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, Unicode, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base, TenantOwned


class Party(TenantOwned, Base):
    __tablename__ = "parties"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Unicode(200), nullable=False)  # unvan
    tax_office: Mapped[str | None] = mapped_column(Unicode(100), nullable=True)
    tax_number: Mapped[str | None] = mapped_column(Unicode(11), nullable=True)
    address: Mapped[str | None] = mapped_column(Unicode(500), nullable=True)
    city: Mapped[str | None] = mapped_column(Unicode(50), nullable=True)
    phone: Mapped[str | None] = mapped_column(Unicode(30), nullable=True)
    email: Mapped[str | None] = mapped_column(Unicode(254), nullable=True)
    # Aynı firma hem müşteri hem gönderen olabilir: tek "rol" kolonu yerine üç bayrak.
    is_customer: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))
    is_shipper: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))
    is_receiver: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))
    withholding_applies: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("1")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
