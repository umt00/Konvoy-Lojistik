"""`audit_log` tablosu: değişmez denetim izi (bkz. database/migrations/010).

Yalnızca EKLENİR: veritabanı UPDATE/DELETE'i trigger ile reddeder. Yazma, servislerin
transaction'ı içinde `AuditService` ile yapılır.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Unicode, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base, TenantOwned


class AuditLog(TenantOwned, Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    actor_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # İşlem anındaki ad/e-posta kopyası: kişi ayrılsa ya da e-postası değişse de iz okunur kalır.
    actor_email: Mapped[str | None] = mapped_column(Unicode(254), nullable=True)
    actor_name: Mapped[str | None] = mapped_column(Unicode(150), nullable=True)
    action: Mapped[str] = mapped_column(Unicode(50), nullable=False)
    entity_type: Mapped[str] = mapped_column(Unicode(50), nullable=False)
    entity_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # JSON: {"alan": {"old": ..., "new": ...}}; gizli alanlar buraya hiç girmez.
    changes: Mapped[str | None] = mapped_column(Unicode, nullable=True)
    request_id: Mapped[str | None] = mapped_column(Unicode(64), nullable=True)
    ip: Mapped[str | None] = mapped_column(Unicode(45), nullable=True)
