"""Kullanıcı sorguları.

İki ayrı sınıf VAR ve bu bilinçlidir:

  * `UserRepository`        : tenant'a kilitli (TenantRepository). Giriş yapmış bir isteğin
                              kullanıcıyı doğrulaması için. Başka şirketin kullanıcısını göremez.
  * `LoginLookupRepository` : tenant'sız. YALNIZCA giriş (login) için. Giriş anında şirket henüz
                              bilinmez; e-posta TÜM sistemde benzersiz olduğu için kullanıcıyı
                              e-postayla buluruz. Projedeki tek bilinçli "tenant'sız" sorgu budur;
                              başka yerde kullanılmaz.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.tenant import Tenant
from app.models.user import User
from app.repositories.base import TenantRepository


@dataclass(frozen=True, slots=True)
class UserRecord:
    """Kullanıcı + bağlı olduğu şirketin aktiflik bilgisi (tek sorguda okunur)."""

    user: User
    tenant_active: bool


class UserRepository(TenantRepository[User]):
    """Tenant'a kilitli kullanıcı erişimi."""

    model = User

    def get_with_tenant_status(self, user_id: int) -> UserRecord | None:
        """Kullanıcıyı ve şirketinin aktiflik durumunu getirir. Başka tenant'ınsa `None`."""
        statement = (
            self._select()  # tenant filtresi burada hazır geliyor
            .add_columns(Tenant.is_active)
            .join(Tenant, Tenant.id == User.tenant_id)
            .where(User.id == user_id)
        )
        row = self._session.execute(statement).one_or_none()
        return UserRecord(user=row[0], tenant_active=bool(row[1])) if row else None

    def touch_last_login(self, user_id: int, when: datetime) -> None:
        """Son giriş zamanını günceller (UTC, saat dilimsiz DATETIME2 olarak saklanır)."""
        self._session.execute(
            update(User)
            .where(User.id == user_id, User.tenant_id == self._tenant_id)
            .values(last_login_at=when)
        )


class LoginLookupRepository:
    """Giriş için e-postayla kullanıcı arama (tenant'sız; yukarıdaki açıklamaya bak)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_email(self, email: str) -> UserRecord | None:
        row = self._session.execute(
            select(User, Tenant.is_active)
            .join(Tenant, Tenant.id == User.tenant_id)
            .where(User.email == email)
        ).one_or_none()
        return UserRecord(user=row[0], tenant_active=bool(row[1])) if row else None
