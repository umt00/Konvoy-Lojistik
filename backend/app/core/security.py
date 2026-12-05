"""Parola özeti, JWT token'ları ve doğrulama kodu (OTP) yardımcıları (ADR-09).

Bu modül SAF ve bağımsızdır: veritabanı, HTTP ya da ayar dosyası bilmez. Gizli anahtar
(`secret`) her çağrıda parametre olarak gelir; böylece test etmek kolay, anahtarın nereden
okunduğu ise tek bir yerde (config.py) kalır.

Güvenlik kararları:
  * Parola: Argon2 (pwdlib önerilen ayarları). Düz parola ASLA saklanmaz/loglanmaz.
  * Token algoritması SABİT: yalnızca HS256. Çözerken `algorithms=["HS256"]` verilir; bu,
    "alg=none" ve algoritma karıştırma saldırılarını engeller.
  * İKİ AYRI TOKEN TÜRÜ vardır ve birbirinin yerine geçemez:
      - "access": korumalı uç noktalara girişte kullanılan erişim token'ı (en çok 120 dk;
                  `POST /auth/refresh` ile girişin mutlak üst sınırına kadar yenilenir).
      - "mfa"   : parola adımı geçildikten sonra verilen, YALNIZCA e-posta kodunu doğrulamaya
                  yarayan kısa ömürlü "doğrulama bileti" (10 dk). Rol/yetki taşımaz.
    Ayrım iki katmanlıdır: (1) `typ` claim'i, (2) her tür AYRI TÜRETİLMİŞ anahtarla imzalanır
    (JWT_SECRET'tan HMAC ile türetilir). Biri çalınsa ya da karıştırılsa bile diğeri yerine
    kullanılamaz.
  * Zorunlu claim'ler eksikse token geçersizdir.
  * Token'ın içindeki rol/tenant yalnızca BEYAN'dır; her istekte veritabanıyla doğrulanır
    (services/auth_service.py).
  * `ver` kullanıcının "kart sürümü"dür (`users.token_version`). Her istekte veritabanıyla
    karşılaştırılır; çıkış, parola/rol/aktiflik değişimi değeri artırır ve eski token'lar düşer.
  * `sat` ("session authenticated at") girişin (parola + kod) yapıldığı andır. Yenilenen token
    aynı `sat`'ı taşır; böylece yenileme bir oturumu sonsuza dek uzatamaz.
  * `amr` ("authentication methods references", RFC 8176) claim'i girişin nasıl yapıldığını
    söyler: ["pwd"] yalnız parola, ["pwd","otp"] parola + e-posta kodu. İleride "totp" gibi
    yöntemler eklenirse tüketen kod değişmez.

Doğrulama kodu (OTP):
  * 6 haneli, `secrets` ile (kriptografik rastgele) üretilir.
  * Veritabanında düz saklanmaz; HMAC-SHA256 özeti saklanır. 6 hane yalnızca bir milyon ihtimal
    olduğu için düz SHA-256 özeti, veritabanı sızarsa saniyeler içinde çözülürdü. HMAC gizli
    anahtarı da gerektirdiği için tek başına veritabanı yetmez.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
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

TOKEN_TYPE_ACCESS = "access"
TOKEN_TYPE_MFA = "mfa"

ACCESS_REQUIRED_CLAIMS = ["sub", "tid", "role", "ver", "sat", "iat", "exp", "typ"]
MFA_REQUIRED_CLAIMS = ["sub", "tid", "iat", "exp", "typ"]

OTP_LENGTH = 6

_password_hash = PasswordHash.recommended()


# --------------------------------------------------------------------------- anahtar türetme


def signing_key(secret: str, purpose: str) -> bytes:
    """JWT_SECRET'tan, amaca özel bir anahtar türetir (HMAC-SHA256).

    Aynı ana anahtardan farklı `purpose` değerleriyle (access, mfa, otp) birbirinden bağımsız
    anahtarlar çıkar. Böylece bir amaç için üretilmiş imza/özet başka bir amaçta geçerli olmaz.
    """
    return hmac.new(secret.encode(), f"konvoy:{purpose}".encode(), hashlib.sha256).digest()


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
    """Doğrulanmış ERİŞİM token'ı içeriği."""

    user_id: int
    tenant_id: int
    role: Role
    amr: tuple[str, ...]
    token_version: int
    session_started_at: datetime
    issued_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class MfaChallengeClaims:
    """Doğrulanmış "doğrulama bileti" içeriği. Rol/yetki taşımaz."""

    user_id: int
    tenant_id: int
    issued_at: datetime
    expires_at: datetime


def _encode(payload: dict[str, object], key: bytes) -> str:
    return jwt.encode(payload, key, algorithm=ALGORITHM)


def _decode(token: str, *, key: bytes, token_type: str, required: list[str]) -> dict[str, object]:
    """Ortak çözme: imza, süre, algoritma, zorunlu claim'ler ve `typ` kontrolü."""
    try:
        payload: dict[str, object] = jwt.decode(
            token,
            key,
            algorithms=[ALGORITHM],
            options={"require": required},
            leeway=CLOCK_SKEW_SECONDS,
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenError("token süresi dolmuş") from exc
    except jwt.InvalidTokenError as exc:
        # İmza, biçim, eksik claim, yanlış algoritma...
        raise TokenError("token geçersiz") from exc
    if payload.get("typ") != token_type:
        raise TokenError("token türü yanlış")
    return payload


def create_access_token(
    *,
    user_id: int,
    tenant_id: int,
    role: Role,
    amr: tuple[str, ...],
    token_version: int,
    secret: str,
    expires_minutes: int,
    session_started_at: datetime | None = None,
    session_max_minutes: int | None = None,
    now: datetime | None = None,
) -> tuple[str, datetime]:
    """İmzalı ERİŞİM token'ı üretir. (token, bitiş zamanı) döndürür.

    `session_started_at` verilmezse giriş şimdi yapılmış sayılır (yeni giriş). Yenilemede
    ilk girişin anı verilir. `session_max_minutes` verilirse bitiş, girişin mutlak üst sınırını
    aşamaz. `now` yalnızca testlerde zamanı sabitlemek içindir.
    """
    issued_at = now or datetime.now(UTC)
    started_at = session_started_at or issued_at
    expires_at = issued_at + timedelta(minutes=expires_minutes)
    if session_max_minutes is not None:
        expires_at = min(expires_at, started_at + timedelta(minutes=session_max_minutes))
    payload: dict[str, object] = {
        "typ": TOKEN_TYPE_ACCESS,
        "sub": str(user_id),  # JWT standardı: sub metin olmalı
        "tid": tenant_id,
        "role": role.value,
        "amr": list(amr),
        "ver": token_version,
        # PyJWT yalnız standart zaman alanlarını (iat, exp) çevirir; `sat` elle saniyeye.
        "sat": int(started_at.timestamp()),
        "iat": issued_at,
        "exp": expires_at,
    }
    return _encode(payload, signing_key(secret, TOKEN_TYPE_ACCESS)), expires_at


def decode_access_token(token: str, *, secret: str) -> TokenClaims:
    """Erişim token'ını doğrular ve içeriğini döndürür. Sorun varsa `TokenError` fırlatır."""
    payload = _decode(
        token,
        key=signing_key(secret, TOKEN_TYPE_ACCESS),
        token_type=TOKEN_TYPE_ACCESS,
        required=ACCESS_REQUIRED_CLAIMS,
    )
    try:
        amr = payload.get("amr", [])
        if not isinstance(amr, list) or not all(isinstance(item, str) for item in amr):
            raise TokenError("amr geçersiz")
        version = payload["ver"]
        # bool, int'in alt türüdür; `true` sürüm sayılmasın.
        if not isinstance(version, int) or isinstance(version, bool) or version < 0:
            raise TokenError("ver geçersiz")
        return TokenClaims(
            user_id=int(str(payload["sub"])),
            tenant_id=int(str(payload["tid"])),
            role=Role(str(payload["role"])),
            amr=tuple(amr),
            token_version=version,
            session_started_at=_to_datetime(payload["sat"]),
            issued_at=_to_datetime(payload["iat"]),
            expires_at=_to_datetime(payload["exp"]),
        )
    except (ValueError, TypeError, KeyError) as exc:
        # Sayıya/enum'a çevrilemeyen claim değerleri.
        raise TokenError("token geçersiz") from exc


def create_mfa_challenge_token(
    *,
    user_id: int,
    tenant_id: int,
    secret: str,
    expires_minutes: int,
    now: datetime | None = None,
) -> tuple[str, datetime]:
    """Parola adımı geçildikten sonra verilen kısa ömürlü "doğrulama bileti" üretir."""
    issued_at = now or datetime.now(UTC)
    expires_at = issued_at + timedelta(minutes=expires_minutes)
    payload: dict[str, object] = {
        "typ": TOKEN_TYPE_MFA,
        "sub": str(user_id),
        "tid": tenant_id,
        "iat": issued_at,
        "exp": expires_at,
    }
    return _encode(payload, signing_key(secret, TOKEN_TYPE_MFA)), expires_at


def decode_mfa_challenge_token(token: str, *, secret: str) -> MfaChallengeClaims:
    """Doğrulama biletini çözer. Erişim token'ı verilirse `TokenError` fırlatır."""
    payload = _decode(
        token,
        key=signing_key(secret, TOKEN_TYPE_MFA),
        token_type=TOKEN_TYPE_MFA,
        required=MFA_REQUIRED_CLAIMS,
    )
    try:
        return MfaChallengeClaims(
            user_id=int(str(payload["sub"])),
            tenant_id=int(str(payload["tid"])),
            issued_at=_to_datetime(payload["iat"]),
            expires_at=_to_datetime(payload["exp"]),
        )
    except (ValueError, TypeError, KeyError) as exc:
        raise TokenError("token geçersiz") from exc


def _to_datetime(value: object) -> datetime:
    """JWT'deki saniye cinsinden zaman damgasını UTC datetime'a çevirir."""
    if not isinstance(value, int | float):
        raise TypeError("zaman damgası sayı olmalı")
    return datetime.fromtimestamp(value, UTC)


# --------------------------------------------------------------------------- doğrulama kodu (OTP)


def generate_otp_code() -> str:
    """6 haneli, başında sıfır olabilen, kriptografik rastgele kod üretir (ör. "042917")."""
    return f"{secrets.randbelow(10**OTP_LENGTH):0{OTP_LENGTH}d}"


def hash_otp_code(code: str, *, user_id: int, secret: str) -> str:
    """Kodun HMAC-SHA256 özetini (64 karakter onaltılık) üretir.

    Özete `user_id` de katılır: iki kullanıcıda aynı kod çıksa bile özetleri farklıdır ve bir
    kullanıcının özeti başka kullanıcıda geçerli olmaz.
    """
    key = signing_key(secret, "otp")
    return hmac.new(key, f"{user_id}:{code}".encode(), hashlib.sha256).hexdigest()


def verify_otp_code(code: str, *, user_id: int, secret: str, expected_hash: str) -> bool:
    """Girilen kodu saklanan özetle SABİT SÜRELİ karşılaştırır (zamanlama saldırısına karşı)."""
    actual = hash_otp_code(code, user_id=user_id, secret=secret)
    return hmac.compare_digest(actual, expected_hash)


# --------------------------------------------------------------------- davet / sıfırlama bağlantısı


def generate_account_token() -> str:
    """Davet/sıfırlama bağlantısı için 256 bit rastgele, URL'de güvenle taşınan anahtar."""
    return secrets.token_urlsafe(32)


def hash_throttle_key(value: str, *, secret: str) -> str:
    """Deneme sayacı anahtarının HMAC özeti ("email:..." / "ip:..."). Ham değer saklanmaz."""
    key = signing_key(secret, "throttle")
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


def hash_account_token(token: str, *, secret: str) -> str:
    """Bağlantı anahtarının HMAC-SHA256 özeti (64 karakter onaltılık).

    Veritabanında yalnızca bu saklanır. Anahtar 256 bit rastgele olduğu için tahmin edilemez;
    HMAC ek olarak, veritabanı sızsa bile gizli anahtar olmadan bağlantı üretilmesini engeller.
    """
    key = signing_key(secret, "account")
    return hmac.new(key, token.encode(), hashlib.sha256).hexdigest()
