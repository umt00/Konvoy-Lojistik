"""Parola deneme sayacı veri erişimi (tenant'sız; bkz. models/login_throttle.py). İş kuralı yok."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.models.login_throttle import LoginThrottle

PURGE_BATCH = 50


class LoginThrottleRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, key_hash: str) -> LoginThrottle | None:
        return self._session.get(LoginThrottle, key_hash)

    def lock_and_get(self, key_hash: str) -> LoginThrottle | None:
        """Anahtara özel uygulama kilidini alır, sonra satırı getirir (yoksa None).

        Neden `sp_getapplock`, `UPDLOCK/HOLDLOCK` değil? Henüz var olmayan anahtar için aralık
        kilidi (HOLDLOCK) alıp sonra INSERT etmek, aynı e-postaya paralel gelen iki ilk denemede
        KİLİTLENME (deadlock 1205) üretir. Uygulama kilidi aynı anahtarı sıraya dizer, satır
        kilidi çakışması yaratmaz. Kilit transaction bitince kendiliğinden bırakılır. Her istek
        kilitleri hep AYNI sırayla (önce e-posta, sonra IP) aldığı için döngü oluşmaz.
        """
        granted = self._session.execute(
            text(
                "DECLARE @r INT; EXEC @r = sp_getapplock @Resource = :resource, "
                "@LockMode = 'Exclusive', @LockOwner = 'Transaction', @LockTimeout = 5000; "
                "SELECT @r"
            ),
            {"resource": f"throttle:{key_hash}"},
        ).scalar_one()
        if granted < 0:
            raise RuntimeError("login_throttle kilidi alınamadı")
        return self._session.execute(
            select(LoginThrottle)
            .where(LoginThrottle.key_hash == key_hash)
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()

    def add(self, row: LoginThrottle) -> None:
        self._session.add(row)
        self._session.flush()

    def delete(self, key_hash: str) -> None:
        self._session.execute(delete(LoginThrottle).where(LoginThrottle.key_hash == key_hash))

    def purge_stale(self, *, updated_before: datetime, now: datetime) -> None:
        """Uzun süredir güncellenmeyen ve kilidi bitmiş satırların bir kısmını siler."""
        self._session.execute(
            text(
                # READPAST: başka bir istek tarafından kullanılan (kilitli) satırları atlar.
                f"DELETE TOP ({PURGE_BATCH}) FROM login_throttle WITH (READPAST) "
                "WHERE updated_at < :before AND (locked_until IS NULL OR locked_until < :now)"
            ),
            {"before": updated_before, "now": now},
        )
