"""`parties` tablosu: firmalar (müşteri, gönderen, alıcı)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, ForeignKey, SmallInteger, Unicode, text
from sqlalchemy.dialects.mssql import TINYINT
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import DATETIME2_0, Base, TenantOwned
from app.models.location import District, Province


class Party(TenantOwned, Base):
    __tablename__ = "parties"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Unicode(200), nullable=False)  # unvan
    tax_office: Mapped[str | None] = mapped_column(Unicode(100), nullable=True)
    tax_number: Mapped[str | None] = mapped_column(Unicode(11), nullable=True)
    # Mahalle / cadde / sokak / no. İl ve ilçe listeden seçilir (migration 025).
    address: Mapped[str | None] = mapped_column(Unicode(500), nullable=True)
    province_code: Mapped[int | None] = mapped_column(
        TINYINT, ForeignKey("provinces.code"), nullable=True
    )
    # DB'de (province_code, district_id) -> districts(province_code, id): ilçe başka ile ait olamaz.
    district_id: Mapped[int | None] = mapped_column(
        SmallInteger, ForeignKey("districts.id"), nullable=True
    )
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

    province: Mapped[Province | None] = relationship(lazy="selectin")
    district: Mapped[District | None] = relationship(lazy="selectin")

    @property
    def province_name(self) -> str | None:
        return self.province.name if self.province is not None else None

    @property
    def district_name(self) -> str | None:
        return self.district.name if self.district is not None else None

    @property
    def place(self) -> str | None:
        """Adreste basılan yer: "Gebze / Kocaeli" (ilçe yoksa yalnızca il)."""
        if self.province is None:
            return None
        if self.district is None:
            return self.province.name
        return f"{self.district.name} / {self.province.name}"
