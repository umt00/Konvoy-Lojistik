"""Parola deneme sınırı (OQ-21, BR-SEC-06): kaba kuvvet korumasının iş kuralları.

Kurallar:
  * E-posta başına `login_max_failures` (5) hata, IP başına `login_ip_max_failures` (30) hata,
    `login_window_minutes` (15 dk) penceresinde; aşılınca `login_lock_minutes` (15 dk) kilit.
  * Kilitliyken DOĞRU parola da reddedilir (saldırgan tahmin ederken doğruyu bulsa bile giremez).
  * KAYITLI OLMAYAN e-postalar da aynı sayaca girer: kilit davranışı hesabın var olup olmadığını
    sızdırmaz.
  * Doğru parola e-posta sayacını sıfırlar. Parola sıfırlama (posta kutusunu kanıtlar) kilidi
    kaldırır; böylece başkasının sizi kilitlemesi kalıcı hizmet reddine dönüşmez.
  * Anahtarlar HMAC özetidir (ham e-posta/IP saklanmaz).

Hepsi çağıranın açık transaction'ı içinde çalışır (repository commit etmez, ADR-07).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import hash_throttle_key
from app.models.login_throttle import LoginThrottle
from app.repositories.login_throttle_repository import LoginThrottleRepository

STALE_AFTER = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class ThrottleKeys:
    email: str
    ip: str | None


class LoginThrottleService:
    def __init__(self, session: Session, settings: Settings) -> None:
        self._repo = LoginThrottleRepository(session)
        self._settings = settings

    def _digest(self, value: str) -> str:
        return hash_throttle_key(value, secret=self._settings.jwt_secret.get_secret_value())

    def keys(self, email: str, ip: str | None) -> ThrottleKeys:
        return ThrottleKeys(
            email=self._digest(f"email:{email.strip().lower()}"),
            ip=self._digest(f"ip:{ip}") if ip else None,
        )

    def retry_after_seconds(self, keys: ThrottleKeys, now: datetime) -> int:
        """Kilitliyse kalan saniye (> 0), değilse 0."""
        remaining = 0
        for key in (keys.email, keys.ip):
            row = self._repo.get(key) if key else None
            if row is not None and row.locked_until is not None and row.locked_until > now:
                remaining = max(remaining, math.ceil((row.locked_until - now).total_seconds()))
        return remaining

    def record_failure(self, keys: ThrottleKeys, now: datetime) -> bool:
        """Başarısız denemeyi sayar. E-posta anahtarı BU denemeyle kilitlendiyse True döner."""
        locked_now = self._bump(keys.email, self._settings.login_max_failures, now)
        if keys.ip is not None:
            self._bump(keys.ip, self._settings.login_ip_max_failures, now)
        self._repo.purge_stale(updated_before=now - STALE_AFTER, now=now)
        return locked_now

    def record_success(self, keys: ThrottleKeys) -> None:
        """Doğru parola: e-posta sayacı sıfırlanır (IP sayacı süre dolana kadar kalır)."""
        self._repo.delete(keys.email)

    def clear_email(self, email: str) -> None:
        """Parola sıfırlama tamamlandı: e-posta kilidi kalkar."""
        self._repo.delete(self.keys(email, None).email)

    def _bump(self, key: str, limit: int, now: datetime) -> bool:
        settings = self._settings
        window = timedelta(minutes=settings.login_window_minutes)
        row = self._repo.lock_and_get(key)
        if row is None:
            row = LoginThrottle(
                key_hash=key, failures=0, window_started_at=now, locked_until=None, updated_at=now
            )
            self._repo.add(row)
        elif row.locked_until is not None and row.locked_until > now:
            return False  # zaten kilitli (paralel istek); süre uzatılmaz
        elif row.locked_until is not None or now - row.window_started_at >= window:
            row.failures, row.window_started_at, row.locked_until = 0, now, None  # yeni pencere
        row.failures += 1
        row.updated_at = now
        newly_locked = row.failures >= limit
        if newly_locked:
            row.locked_until = now + timedelta(minutes=settings.login_lock_minutes)
        return newly_locked
