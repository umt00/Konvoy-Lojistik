"""`login_throttle` tablosu: parola deneme sayacı (bkz. database/migrations/012).

Tenant'sızdır: kayıtlı olmayan e-postalar da sayılır (hesap sayımı sızmasın). Anahtar HMAC özetidir.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CHAR, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base


class LoginThrottle(Base):
    __tablename__ = "login_throttle"

    key_hash: Mapped[str] = mapped_column(CHAR(64), primary_key=True)
    failures: Mapped[int] = mapped_column(Integer, nullable=False)
    window_started_at: Mapped[datetime] = mapped_column(DATETIME2_0, nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(DATETIME2_0, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2_0, nullable=False)
