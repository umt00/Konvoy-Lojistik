"""`account_tokens` tablosu: davet ve parola sıfırlama bağlantıları (tek kullanımlık).

Anahtarın kendisi saklanmaz, yalnızca HMAC özeti saklanır (bkz. database/migrations/009).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CHAR, BigInteger, Unicode, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base, TenantOwned

PURPOSE_INVITE = "INVITE"
PURPOSE_PASSWORD_RESET = "PASSWORD_RESET"


class AccountToken(TenantOwned, Base):
    __tablename__ = "account_tokens"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    purpose: Mapped[str] = mapped_column(Unicode(20), nullable=False)
    token_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DATETIME2_0, nullable=False)
    # Doluysa anahtar kullanılamaz: kullanıldı, yenisi istenince iptal edildi ya da kullanıcı
    # pasifleştirildi.
    consumed_at: Mapped[datetime | None] = mapped_column(DATETIME2_0, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
