"""`drivers` tablosu: şoförler.

KVKK: `identity_number` (TC kimlik no) kişisel veridir. API'den yalnızca MASKELİ döner, log'a ve
LLM'e gitmez. Bu modelde ham değer tutulur; maskeleme şema/servis katmanındadır.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, Unicode, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base, TenantOwned


class Driver(TenantOwned, Base):
    __tablename__ = "drivers"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    full_name: Mapped[str] = mapped_column(Unicode(150), nullable=False)
    identity_number: Mapped[str | None] = mapped_column(Unicode(11), nullable=True)
    phone: Mapped[str | None] = mapped_column(Unicode(30), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
