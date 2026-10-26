"""Parola özeti (hash) ve JWT erişim token'ı (ADR-09).

Bu modül SAF ve bağımsızdır: veritabanı, HTTP ya da ayar dosyası bilmez. Gizli anahtar
(`secret`) her çağrıda parametre olarak gelir; böylece test etmek kolay, anahtarın nereden
okunduğu ise tek bir yerde (config.py) kalır.

Güvenlik kararları:
  * Parola: Argon2 (pwdlib önerilen ayarları). Düz parola ASLA saklanmaz/loglanmaz.
  * Token algoritması SABİT: yalnızca HS256. Çözerken `algorithms=["HS256"]` verilir; bu,
    "alg=none" ve algoritma karıştırma saldırılarını engeller.
  * Zorunlu claim'ler: sub, tid, role, iat, exp. Biri eksikse token geçersizdir.
  * Token'ın içindeki rol/tenant yalnızca BEYAN'dır; her istekte veritabanıyla doğrulanır
    (services/auth_service.py).

OTP'ye hazırlık: token'a standart `amr` ("authentication methods references", RFC 8176)
claim'i yazılır. Bugün ["pwd"]; e-posta kodu girişi eklenince ["otp"]. Tüketen kod değişmez.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import jwt
from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError

from app.core.context import Role

ALGORITHM = "HS256"
# Sunucu saatleri arasındaki küçük farkları (saniye) tolere etmek için.
CLOCK_SKEW_SECONDS = 10
REQUIRED_CLAIMS = ["sub", "tid", "role", "iat", "exp"]

_password_hash = PasswordHash.recommended()


# --------------------------------------------------------------------------- parola


def hash_password(plain: str) -> str:
    """Parolayı Argon2 ile özetler. Her çağrıda rastgele tuz (salt) kullanılır."""
    return _password_hash.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """Parolayı özetle karşılaştırır. Tanınmayan/bozuk özet için False döner (hata fırlatmaz)."""
    try:
        return _password_hash.verify(plain, hashed)
    except UnknownHashError:
        return False


@lru_cache
def _dummy_hash() -> str:
    return _password_hash.hash("konvoy-dummy-password-for-timing")


def verify_dummy_password(plain: str) -> None:
    """Sahte bir özetle doğrulama yapar ve sonucu atar.

    Neden? Kullanıcı bulunamadığında hiç Argon2 çalıştırmasak, yanıt "var olan kullanıcı +
    yanlış parola" durumundan çok daha hızlı döner. Saldırgan bu süre farkından hangi
    e-postaların kayıtlı olduğunu çıkarabilir. Sahte doğrulama süreyi eşitler.
    """
    _password_hash.verify(plain, _dummy_hash())


# --------------------------------------------------------------------------- token


class TokenError(Exception):
    """Token geçersiz: süresi dolmuş, imzası bozuk, claim'leri eksik ya da hatalı."""


@dataclass(frozen=True, slots=True)
class TokenClaims:
    """Doğrulanmış token içeriği."""

    user_id: int
    tenant_id: int
    role: Role
    amr: tuple[str, ...]
    issued_at: datetime
    expires_at: datetime


def create_access_token(
    *,
    user_id: int,
    tenant_id: int,
    role: Role,
    amr: tuple[str, ...],
    secret: str,
    expires_minutes: int,
    now: datetime | None = None,
) -> tuple[str, datetime]:
    """İmzalı JWT üretir. (token, bitiş zamanı) döndürür.

    `now` yalnızca testlerde zamanı sabitlemek içindir.
    """
    issued_at = now or datetime.now(UTC)
    expires_at = issued_at + timedelta(minutes=expires_minutes)
    payload = {
        "sub": str(user_id),  # JWT standardı: sub metin olmalı
        "tid": tenant_id,
        "role": role.value,
        "amr": list(amr),
        "iat": issued_at,
        "exp": expires_at,
    }
    return jwt.encode(payload, secret, algorithm=ALGORITHM), expires_at


def decode_access_token(token: str, *, secret: str) -> TokenClaims:
    """Token'ı doğrular ve içeriğini döndürür. Sorun varsa `TokenError` fırlatır."""
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            options={"require": REQUIRED_CLAIMS},
            leeway=CLOCK_SKEW_SECONDS,
        )
        amr = payload.get("amr", [])
        if not isinstance(amr, list) or not all(isinstance(item, str) for item in amr):
            raise TokenError("amr geçersiz")
        return TokenClaims(
            user_id=int(payload["sub"]),
            tenant_id=int(payload["tid"]),
            role=Role(payload["role"]),
            amr=tuple(amr),
            issued_at=datetime.fromtimestamp(payload["iat"], UTC),
            expires_at=datetime.fromtimestamp(payload["exp"], UTC),
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenError("token süresi dolmuş") from exc
    except (jwt.InvalidTokenError, ValueError, TypeError, KeyError) as exc:
        # InvalidTokenError: imza, biçim, eksik claim, yanlış algoritma...
        # ValueError/TypeError: sayıya/enum'a çevrilemeyen claim değerleri.
        raise TokenError("token geçersiz") from exc
