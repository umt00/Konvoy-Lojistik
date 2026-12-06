"""Kullanıcı sorguları.

İki ayrı sınıf VAR ve bu bilinçlidir:

  * `UserRepository`        : tenant'a kilitli (TenantRepository). Giriş yapmış bir isteğin
                              kullanıcıyı doğrulaması için. Başka şirketin kullanıcısını göremez.
  * `LoginLookupRepository` : tenant'sız. YALNIZCA giriş (login) için. Giriş anında şirket henüz
                              bilinmez; e-posta TÜM sistemde benzersiz olduğu için kullanıcıyı
                              e-postayla buluruz. Projedeki tek bilinçli "tenant'sız" sorgu budur;
                              başka yerde kullanılmaz. Sorgu, veritabanı şirket duvarını (RLS)
                              `system_scope` ile YALNIZ kendi süresince açar; Session'ı bir
                              şirkete bağlamaz (çağıran, bulduğu kullanıcının şirketiyle bağlar).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from sqlalchemy import CursorResult, Select, case, exists, func, select, true, update
from sqlalchemy.orm import Session

from app.core.tenant_scope import system_scope
from app.models.account_token import PURPOSE_INVITE, AccountToken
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

    def get(self, user_id: int) -> User | None:
        """Kullanıcıyı getirir. Başka tenant'ınsa `None` (üst katman bunu 404 yapar)."""
        return self._session.execute(self._select().where(User.id == user_id)).scalar_one_or_none()

    def create(
        self,
        *,
        email: str,
        full_name: str,
        role: str,
        password_hash: str,
        is_active: bool,
        created_by: int | None,
    ) -> User:
        """Yeni kullanıcı yazar (tenant bu repository'den gelir, dışarıdan verilemez)."""
        user = User(
            tenant_id=self._tenant_id,
            email=email,
            password_hash=password_hash,
            full_name=full_name,
            role=role,
            is_active=is_active,
            created_by=created_by,
        )
        self._session.add(user)
        self._session.flush()
        return user

    def list_with_pending_invite(self) -> list[tuple[User, bool]]:
        """Şirketin kullanıcıları + "bekleyen daveti var mı" bilgisi (e-postaya göre sıralı)."""
        pending = case(
            (
                exists().where(
                    AccountToken.user_id == User.id,
                    AccountToken.purpose == PURPOSE_INVITE,
                    AccountToken.consumed_at.is_(None),
                ),
                1,
            ),
            else_=0,
        )
        rows = self._session.execute(self._select().add_columns(pending).order_by(User.email)).all()
        return [(row[0], bool(row[1])) for row in rows]

    def has_pending_invite(self, user_id: int) -> bool:
        """Kullanıcının henüz kabul edilmemiş (iptal edilmemiş) bir daveti var mı?"""
        found = self._session.execute(
            select(func.count())
            .select_from(AccountToken)
            .where(
                AccountToken.tenant_id == self._tenant_id,
                AccountToken.user_id == user_id,
                AccountToken.purpose == PURPOSE_INVITE,
                AccountToken.consumed_at.is_(None),
            )
        ).scalar_one()
        return bool(found)

    def count_active_admins(self, *, exclude_user_id: int) -> int:
        """`exclude_user_id` HARİÇ aktif yönetici sayısı ("son yöneticiyi kapatma" koruması)."""
        return int(
            self._session.execute(
                select(func.count())
                .select_from(User)
                .where(
                    User.tenant_id == self._tenant_id,
                    User.role == "ADMIN",
                    User.is_active == true(),  # SQL Server'da "IS 1" geçersiz; "= 1" yazılır
                    User.id != exclude_user_id,
                )
            ).scalar_one()
        )

    def lock_limits(self) -> tuple[int | None, int | None]:
        """Şirketin (azami kullanıcı, azami yönetici) sınırını okur ve şirket satırını KİLİTLER.

        Kilit, aynı şirkete aynı anda yapılan iki davetin sayımı birlikte görüp sınırı AŞMASINI
        engeller (ikinci istek ilkinin bitmesini bekler, sonra doğru sayıyı görür).
        """
        row = self._session.execute(
            select(Tenant.max_users, Tenant.max_admins)
            .where(Tenant.id == self._tenant_id)
            .with_hint(Tenant, "WITH (UPDLOCK, ROWLOCK)", "mssql")
        ).one()
        return row[0], row[1]

    def _seat_filter(self, *, admins_only: bool) -> Select[tuple[int]]:
        """Koltuk = aktif kullanıcı VEYA daveti bekleyen kullanıcı (pasifleştirme koltuk açar)."""
        pending = exists().where(
            AccountToken.user_id == User.id,
            AccountToken.purpose == PURPOSE_INVITE,
            AccountToken.consumed_at.is_(None),
        )
        statement = (
            select(func.count())
            .select_from(User)
            .where(User.tenant_id == self._tenant_id, (User.is_active == true()) | pending)
        )
        if admins_only:
            statement = statement.where(User.role == "ADMIN")
        return statement

    def count_seats(self) -> int:
        return int(self._session.execute(self._seat_filter(admins_only=False)).scalar_one())

    def count_admin_seats(self) -> int:
        return int(self._session.execute(self._seat_filter(admins_only=True)).scalar_one())

    # Kimlik bilgisini değiştiren her yazım (parola, rol, aktiflik) kullanıcının açık oturumlarını
    # DÜŞÜRÜR (SES-03). Kural burada, tek yerde: API, komut satırı ya da başka bir servis hangi
    # yoldan çağırırsa çağırsın iptal unutulamaz.

    def set_password(self, user: User, password_hash: str) -> None:
        user.password_hash = password_hash
        self._session.flush()
        self._bump_token_version(user)

    def set_role(self, user: User, role: str) -> None:
        user.role = role
        self._session.flush()
        self._bump_token_version(user)

    def set_active(self, user: User, active: bool) -> None:
        user.is_active = active
        self._session.flush()
        # Yeniden aktifleştirmede de artar: pasife alınmadan önceki token'lar geri canlanmasın.
        self._bump_token_version(user)

    def revoke_sessions(self, user_id: int) -> bool:
        """Kullanıcının tüm açık oturumlarını düşürür (çıkış). Kullanıcı bulunduysa True."""
        result = cast(
            CursorResult[Any],
            self._session.execute(
                update(User)
                .where(User.id == user_id, User.tenant_id == self._tenant_id)
                .values(token_version=User.token_version + 1)
                .execution_options(synchronize_session=False)
            ),
        )
        return bool(result.rowcount)

    def revoke_all_sessions(self) -> int:
        """Şirketteki HERKESİN oturumunu düşürür (olay müdahalesi). Etkilenen kullanıcı sayısı."""
        result = cast(
            CursorResult[Any],
            self._session.execute(
                update(User)
                .where(User.tenant_id == self._tenant_id)
                .values(token_version=User.token_version + 1)
                .execution_options(synchronize_session=False)
            ),
        )
        return int(result.rowcount)

    def _bump_token_version(self, user: User) -> None:
        """`token_version`'ı SQL içinde artırır (CON-02: Python'da `+= 1` eşzamanlı artış yutar)."""
        self.revoke_sessions(user.id)
        # Bellekteki eski değer kullanılmasın: sonraki okumada veritabanından tazelenir.
        self._session.expire(user, ["token_version"])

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
        with system_scope(self._session):
            row = self._session.execute(
                select(User, Tenant.is_active)
                .join(Tenant, Tenant.id == User.tenant_id)
                .where(User.email == email)
            ).one_or_none()
        return UserRecord(user=row[0], tenant_active=bool(row[1])) if row else None
