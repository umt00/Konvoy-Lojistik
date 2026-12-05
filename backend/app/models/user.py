"""`users` tablosu: sisteme giriş yapan kişiler (ADR-09)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, Integer, Unicode, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base, TenantOwned


class User(TenantOwned, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # E-posta TÜM sistemde benzersizdir (giriş e-postayla yapılır, tenant önceden bilinmez).
    email: Mapped[str] = mapped_column(Unicode(254), nullable=False)
    # Argon2 özeti. Düz parola hiçbir yerde saklanmaz.
    password_hash: Mapped[str] = mapped_column(Unicode(255), nullable=False)
    full_name: Mapped[str] = mapped_column(Unicode(150), nullable=False)
    # ADMIN | OPERATOR | FINANCE | DISPATCHER | VIEWER (veritabanında CHECK ile korunur;
    # Role enum'u ile eşleşir).
    role: Mapped[str] = mapped_column(Unicode(20), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    # Oturum "kart sürümü" (migration 017). Token bu değeri taşır; değer artınca kullanıcının
    # tüm açık oturumları düşer. YALNIZ `UserRepository` artırır, SQL içinde (+1).
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_login_at: Mapped[datetime | None] = mapped_column(DATETIME2_0, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
