"""Davet ve parola sıfırlama anahtarlarının veri erişimi. İş kuralı içermez (UserService'te).

İki ayrı sınıf VAR ve bu bilinçlidir (UserRepository/LoginLookupRepository ayrımıyla aynı mantık):

  * `AccountTokenRepository`       : tenant'a kilitli. Yönetici akışlarında (davet
  gönderme/yenileme).
  * `AccountTokenLookupRepository` : tenant'sız. YALNIZCA bağlantıya tıklanınca anahtarı bulmak
  için:
                                     tıklayan kişi giriş yapmamıştır, şirketi henüz bilinmez; 256
                                     bitlik
                                     rastgele anahtarın özetiyle aranır (tahmin edilemez).

Zaman değerleri çağıran tarafından verilir (UTC, saat dilimsiz).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.tenant_scope import bind_tenant, system_scope
from app.models.account_token import AccountToken
from app.repositories.base import TenantRepository


class AccountTokenRepository(TenantRepository[AccountToken]):
    """Tenant'a kilitli anahtar erişimi."""

    model = AccountToken

    def invalidate_active(self, user_id: int, purposes: Sequence[str], now: datetime) -> None:
        """Kullanıcının verilen amaçlardaki aktif anahtarlarını iptal eder."""
        self._session.execute(
            update(AccountToken)
            .where(
                AccountToken.tenant_id == self._tenant_id,
                AccountToken.user_id == user_id,
                AccountToken.purpose.in_(list(purposes)),
                AccountToken.consumed_at.is_(None),
            )
            .values(consumed_at=now)
        )

    def create(
        self,
        *,
        user_id: int,
        purpose: str,
        token_hash: str,
        now: datetime,
        expires_at: datetime,
        created_by: int | None,
    ) -> AccountToken:
        """Yeni anahtar kaydı yazar. Çağırmadan önce aynı amaçtaki eskisi iptal edilmeli."""
        token = AccountToken(
            tenant_id=self._tenant_id,
            user_id=user_id,
            purpose=purpose,
            token_hash=token_hash,
            expires_at=expires_at,
            created_at=now,
            created_by=created_by,
        )
        self._session.add(token)
        self._session.flush()
        return token

    def latest_created_at(self, user_id: int, purpose: str) -> datetime | None:
        """Bu amaçla kullanıcıya en son anahtar üretilme zamanı (bekleme süresi için)."""
        return self._session.execute(
            select(func.max(AccountToken.created_at)).where(
                AccountToken.tenant_id == self._tenant_id,
                AccountToken.user_id == user_id,
                AccountToken.purpose == purpose,
            )
        ).scalar_one()

    def created_since(self, user_id: int, purpose: str, since: datetime) -> list[datetime]:
        """`since` anından beri üretilen anahtarların zamanları (saatlik sınır), eskiden yeniye."""
        rows = self._session.execute(
            select(AccountToken.created_at)
            .where(
                AccountToken.tenant_id == self._tenant_id,
                AccountToken.user_id == user_id,
                AccountToken.purpose == purpose,
                AccountToken.created_at >= since,
            )
            .order_by(AccountToken.created_at)
        ).scalars()
        return list(rows)


class AccountTokenLookupRepository:
    """Bağlantı anahtarını özetiyle bulur (tenant'sız; yukarıdaki açıklamaya bak)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_hash_for_update(self, token_hash: str) -> AccountToken | None:
        """Anahtarı KİLİTLEYEREK getirir (aynı bağlantı iki kez parola yazamasın).

        `UPDLOCK, ROWLOCK`: SQLAlchemy'nin `with_for_update()` ifadesi SQL Server'da kilit üretmez
        (ADR-04).

        Arama veritabanı şirket duvarını (RLS) `system_scope` ile yalnız kendi süresince açar.
        Anahtar bulunursa Session onun şirketine bağlanır: bundan sonraki her iş o şirkettedir.
        """
        statement = (
            select(AccountToken)
            .where(AccountToken.token_hash == token_hash)
            .with_hint(AccountToken, "WITH (UPDLOCK, ROWLOCK)", "mssql")
        )
        with system_scope(self._session):
            row = self._session.execute(statement).scalar_one_or_none()
        if row is not None:
            bind_tenant(self._session, row.tenant_id)
        return row

    def consume(self, token: AccountToken, now: datetime) -> None:
        """Anahtarı tüketir: aynı bağlantı ikinci kez kullanılamaz."""
        bind_tenant(self._session, token.tenant_id)  # yazma, anahtarın şirketi adına yapılır
        token.consumed_at = now
        self._session.flush()
