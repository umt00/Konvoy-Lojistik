"""`vehicles` tablosu: araçlar (çekici / kamyon)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, Unicode, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base, TenantOwned


class Vehicle(TenantOwned, Base):
    __tablename__ = "vehicles"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # Normalize: büyük harf, boşluksuz, Türkçe karaktersiz (BR-JOB-07). DB CHECK ile de korunur.
    plate_number: Mapped[str] = mapped_column(Unicode(15), nullable=False)
    vehicle_type: Mapped[str] = mapped_column(Unicode(20), nullable=False)  # TRUCK | TRACTOR
    ownership_type: Mapped[str] = mapped_column(Unicode(20), nullable=False)  # OWNED | LEASED
    default_trailer_plate: Mapped[str | None] = mapped_column(Unicode(15), nullable=True)
    # Taşeron/kiralık aracın sahibi (taşıyıcı) unvanı; opsiyonel, irsaliyeye snapshot'lanır (D17).
    owner_title: Mapped[str | None] = mapped_column(Unicode(200), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
