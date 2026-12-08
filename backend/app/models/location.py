"""`provinces` / `districts`: Türkiye il ve ilçe referans listesi (bkz. migration 024).

Tenant'sızdır ve uygulama yalnızca okur. Kaynak: database/reference/tr_provinces_districts.csv.
"""

from __future__ import annotations

from sqlalchemy import ForeignKey, SmallInteger, Unicode
from sqlalchemy.dialects.mssql import TINYINT
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Province(Base):
    __tablename__ = "provinces"

    code: Mapped[int] = mapped_column(TINYINT, primary_key=True, autoincrement=False)  # plaka
    name: Mapped[str] = mapped_column(Unicode(30), nullable=False)


class District(Base):
    __tablename__ = "districts"

    # NVİ/MAKS ilçe kodu (ör. Gebze = 1338); veritabanı üretmez.
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    province_code: Mapped[int] = mapped_column(
        TINYINT, ForeignKey("provinces.code"), nullable=False
    )
    name: Mapped[str] = mapped_column(Unicode(40), nullable=False)
