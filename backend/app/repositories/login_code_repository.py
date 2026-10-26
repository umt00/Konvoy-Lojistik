"""2 adımlı doğrulama kodlarının veri erişimi. İş kuralı içermez; kurallar AuthService'tedir.

Tüm zaman değerleri çağıran tarafından verilir (UTC, saat dilimsiz): veritabanı saati ile
uygulama saati arasındaki fark bekleme ve süre hesaplarını bozmasın diye `created_at` de
veritabanı varsayılanına bırakılmaz.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select, update

from app.models.login_code import LoginCode
from app.repositories.base import TenantRepository


class LoginCodeRepository(TenantRepository[LoginCode]):
    """Tenant'a kilitli kod erişimi."""

    model = LoginCode

    def get_active_for_update(self, user_id: int) -> LoginCode | None:
        """Kullanıcının aktif (tüketilmemiş) kodunu KİLİTLEYEREK getirir.

        `UPDLOCK, ROWLOCK` ipucu şarttır: SQLAlchemy'nin `with_for_update()` ifadesi SQL
        Server'da kilit üretmez (ADR-04). Kilit sayesinde aynı kullanıcı için paralel gelen iki
        doğrulama isteği sıraya girer ve deneme sayacı aşılamaz.
        """
        statement = (
            self._select()
            .where(LoginCode.user_id == user_id, LoginCode.consumed_at.is_(None))
            .with_hint(LoginCode, "WITH (UPDLOCK, ROWLOCK)", "mssql")
        )
        return self._session.execute(statement).scalar_one_or_none()

    def invalidate_active(self, user_id: int, now: datetime) -> None:
        """Kullanıcının aktif kodunu (varsa) iptal eder; yeni kod yazılmadan önce çağrılır."""
        self._session.execute(
            update(LoginCode)
            .where(
                LoginCode.tenant_id == self._tenant_id,
                LoginCode.user_id == user_id,
                LoginCode.consumed_at.is_(None),
            )
            .values(consumed_at=now)
        )

    def create(
        self, user_id: int, code_hash: str, now: datetime, expires_at: datetime
    ) -> LoginCode:
        """Yeni kod kaydı yazar. Çağırmadan önce `invalidate_active` çağrılmış olmalıdır."""
        code = LoginCode(
            tenant_id=self._tenant_id,
            user_id=user_id,
            code_hash=code_hash,
            expires_at=expires_at,
            attempts=0,
            created_at=now,
        )
        self._session.add(code)
        self._session.flush()
        return code

    def latest_created_at(self, user_id: int) -> datetime | None:
        """Kullanıcıya en son kod üretilme zamanı (yeniden gönderme bekleme süresi için)."""
        return self._session.execute(
            select(func.max(LoginCode.created_at)).where(
                LoginCode.tenant_id == self._tenant_id, LoginCode.user_id == user_id
            )
        ).scalar_one()

    def created_since(self, user_id: int, since: datetime) -> list[datetime]:
        """`since` anından beri üretilen kodların zamanları (saatlik sınır için), eskiden yeniye."""
        rows = self._session.execute(
            select(LoginCode.created_at)
            .where(
                LoginCode.tenant_id == self._tenant_id,
                LoginCode.user_id == user_id,
                LoginCode.created_at >= since,
            )
            .order_by(LoginCode.created_at)
        ).scalars()
        return list(rows)

    def register_failed_attempt(self, code: LoginCode, max_attempts: int, now: datetime) -> None:
        """Yanlış denemeyi sayar; sınıra ulaşılırsa kodu yakar (consumed_at doldurulur)."""
        code.attempts += 1
        if code.attempts >= max_attempts:
            code.consumed_at = now
        self._session.flush()

    def consume(self, code: LoginCode, now: datetime) -> None:
        """Doğru kodu tüketir: aynı kod ikinci kez kullanılamaz."""
        code.consumed_at = now
        self._session.flush()
