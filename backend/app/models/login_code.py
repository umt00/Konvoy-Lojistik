"""`login_codes` tablosu: 2 adımlı doğrulama için e-postaya gönderilen kodların kaydı.

Kodun kendisi saklanmaz, yalnızca HMAC özeti saklanır (bkz. database/migrations/007).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CHAR, BigInteger, Integer, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base, TenantOwned


class LoginCode(TenantOwned, Base):
    __tablename__ = "login_codes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # HMAC-SHA256 özeti, onaltılık 64 karakter.
    code_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DATETIME2_0, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # Doluysa kod kullanılamaz: doğrulandı, yeni kod istenince iptal edildi ya da yakıldı.
    consumed_at: Mapped[datetime | None] = mapped_column(DATETIME2_0, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
