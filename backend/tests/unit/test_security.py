"""core/security.py birim testleri: parola özeti, JWT token'ları ve doğrulama kodu (OTP).

Veritabanı gerekmez. Gerçek JWT_SECRET kullanılmaz; sabit bir test anahtarı yeterlidir.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.context import Role
from app.core.security import (
    ALGORITHM,
    OTP_LENGTH,
    TOKEN_TYPE_ACCESS,
    TOKEN_TYPE_MFA,
    TokenError,
    create_access_token,
    create_mfa_challenge_token,
    decode_access_token,
    decode_mfa_challenge_token,
    generate_otp_code,
    hash_otp_code,
    hash_password,
    signing_key,
    verify_dummy_password,
    verify_otp_code,
    verify_password,
)

SECRET = "test-only-secret-0123456789-abcdefghijklmnop"  # >= 32 karakter, gerçek anahtar DEĞİL


def make_token(**overrides: object) -> str:
    args: dict[str, object] = {
        "user_id": 7,
        "tenant_id": 3,
        "role": Role.OPERATOR,
        "amr": ("pwd",),
        "token_version": 4,
        "secret": SECRET,
        "expires_minutes": 120,
    }
    args.update(overrides)
    token, _ = create_access_token(**args)  # type: ignore[arg-type]
    return token


def forge_access(
    payload_overrides: dict[str, object] | None = None, *, drop: str | None = None
) -> str:
    """Doğru anahtarla imzalı ama içeriği elle bozulmuş bir erişim token'ı üretir."""
    now = datetime.now(UTC)
    payload: dict[str, object] = {
        "typ": TOKEN_TYPE_ACCESS,
        "sub": "1",
        "tid": 1,
        "role": "ADMIN",
        "iat": now,
        "ver": 0,
        "sat": int(now.timestamp()),
        "exp": now + timedelta(hours=1),
    }
    payload.update(payload_overrides or {})
    if drop:
        del payload[drop]
    return jwt.encode(payload, signing_key(SECRET, TOKEN_TYPE_ACCESS), algorithm=ALGORITHM)


# ----------------------------------------------------------------------------- parola


def test_hash_is_not_plain_and_verifies() -> None:
    hashed = hash_password("Gizli-Parola-1")
    assert hashed != "Gizli-Parola-1"
    assert hashed.startswith("$argon2")
    assert verify_password("Gizli-Parola-1", hashed) is True


def test_wrong_password_is_rejected() -> None:
    assert verify_password("yanlis", hash_password("dogru-parola")) is False


def test_same_password_gets_different_hashes() -> None:
    # Rastgele tuz: iki özet aynı olmamalı.
    assert hash_password("ayni") != hash_password("ayni")


def test_garbage_hash_returns_false_instead_of_raising() -> None:
    assert verify_password("x", "bu-bir-ozet-degil") is False


def test_dummy_verification_does_not_raise() -> None:
    verify_dummy_password("herhangi")


# ----------------------------------------------------------------------------- erişim token'ı


def test_token_round_trip() -> None:
    claims = decode_access_token(make_token(), secret=SECRET)
    assert claims.user_id == 7
    assert claims.tenant_id == 3
    assert claims.role is Role.OPERATOR
    assert claims.amr == ("pwd",)
    assert claims.token_version == 4
    # Yeni girişte oturumun başlangıcı token'ın verildiği andır.
    assert claims.session_started_at == claims.issued_at
    assert claims.expires_at - claims.issued_at == timedelta(minutes=120)


def test_multiple_authentication_methods_are_kept() -> None:
    claims = decode_access_token(make_token(amr=("pwd", "otp")), secret=SECRET)
    assert claims.amr == ("pwd", "otp")


def test_expired_token_is_rejected() -> None:
    past = datetime.now(UTC) - timedelta(hours=10)
    token = make_token(now=past, expires_minutes=60)
    with pytest.raises(TokenError, match="süresi dolmuş"):
        decode_access_token(token, secret=SECRET)


def test_wrong_secret_is_rejected() -> None:
    with pytest.raises(TokenError):
        decode_access_token(make_token(), secret="baska-bir-anahtar-0123456789-abcdefghijkl")


def test_tampered_payload_is_rejected() -> None:
    header, payload, signature = make_token().split(".")
    # Yük kısmının bir karakterini değiştir: imza artık uymaz.
    forged = f"{header}.{payload[:-2]}AA.{signature}"
    with pytest.raises(TokenError):
        decode_access_token(forged, secret=SECRET)


def test_token_signed_with_raw_secret_is_rejected() -> None:
    # İmza ANA anahtarla atılmış (türetilmiş anahtar değil): kabul edilmemeli.
    now = datetime.now(UTC)
    payload = {
        "typ": TOKEN_TYPE_ACCESS,
        "sub": "1",
        "tid": 1,
        "role": "ADMIN",
        "iat": now,
        "ver": 0,
        "sat": int(now.timestamp()),
        "exp": now + timedelta(hours=1),
    }
    token = jwt.encode(payload, SECRET, algorithm=ALGORITHM)
    with pytest.raises(TokenError):
        decode_access_token(token, secret=SECRET)


def test_alg_none_token_is_rejected() -> None:
    now = datetime.now(UTC)
    unsigned = jwt.encode(
        {
            "typ": TOKEN_TYPE_ACCESS,
            "sub": "1",
            "tid": 1,
            "role": "ADMIN",
            "iat": now,
            "ver": 0,
            "sat": int(now.timestamp()),
            "exp": now + timedelta(hours=1),
        },
        key="",
        algorithm="none",
    )
    with pytest.raises(TokenError):
        decode_access_token(unsigned, secret=SECRET)


@pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")
def test_other_hmac_algorithm_is_rejected() -> None:
    now = datetime.now(UTC)
    payload = {
        "typ": TOKEN_TYPE_ACCESS,
        "sub": "1",
        "tid": 1,
        "role": "ADMIN",
        "iat": now,
        "ver": 0,
        "sat": int(now.timestamp()),
        "exp": now + timedelta(hours=1),
    }
    assert ALGORITHM == "HS256"
    token = jwt.encode(payload, signing_key(SECRET, TOKEN_TYPE_ACCESS), algorithm="HS512")
    with pytest.raises(TokenError):
        decode_access_token(token, secret=SECRET)


@pytest.mark.parametrize("missing", ["sub", "tid", "role", "ver", "sat", "iat", "exp", "typ"])
def test_missing_required_claim_is_rejected(missing: str) -> None:
    with pytest.raises(TokenError):
        decode_access_token(forge_access(drop=missing), secret=SECRET)


def test_unknown_role_is_rejected() -> None:
    with pytest.raises(TokenError):
        decode_access_token(forge_access({"role": "ROOT"}), secret=SECRET)


def test_non_numeric_subject_is_rejected() -> None:
    with pytest.raises(TokenError):
        decode_access_token(forge_access({"sub": "abc"}), secret=SECRET)


def test_garbage_string_is_rejected() -> None:
    with pytest.raises(TokenError):
        decode_access_token("bu.bir.token-degil", secret=SECRET)


# ----------------------------------------------------------------------------- doğrulama bileti


def test_mfa_challenge_round_trip() -> None:
    token, expires_at = create_mfa_challenge_token(
        user_id=5, tenant_id=2, secret=SECRET, expires_minutes=10
    )
    claims = decode_mfa_challenge_token(token, secret=SECRET)
    assert (claims.user_id, claims.tenant_id) == (5, 2)
    assert claims.expires_at - claims.issued_at == timedelta(minutes=10)
    assert abs((claims.expires_at - expires_at).total_seconds()) < 1


def test_mfa_challenge_carries_no_role_or_permissions() -> None:
    token, _ = create_mfa_challenge_token(user_id=5, tenant_id=2, secret=SECRET, expires_minutes=10)
    payload = jwt.decode(token, options={"verify_signature": False})
    assert "role" not in payload
    assert payload["typ"] == TOKEN_TYPE_MFA


def test_expired_mfa_challenge_is_rejected() -> None:
    past = datetime.now(UTC) - timedelta(hours=2)
    token, _ = create_mfa_challenge_token(
        user_id=5, tenant_id=2, secret=SECRET, expires_minutes=10, now=past
    )
    with pytest.raises(TokenError, match="süresi dolmuş"):
        decode_mfa_challenge_token(token, secret=SECRET)


def test_challenge_token_cannot_be_used_as_access_token() -> None:
    token, _ = create_mfa_challenge_token(user_id=5, tenant_id=2, secret=SECRET, expires_minutes=10)
    with pytest.raises(TokenError):
        decode_access_token(token, secret=SECRET)


def test_access_token_cannot_be_used_as_challenge_token() -> None:
    with pytest.raises(TokenError):
        decode_mfa_challenge_token(make_token(), secret=SECRET)


def test_token_types_use_different_signing_keys() -> None:
    # Türleri karıştırmaya çalışan biri typ claim'ini değiştirse bile imza tutmaz.
    assert signing_key(SECRET, "access") != signing_key(SECRET, "mfa")
    assert signing_key(SECRET, "mfa") != signing_key(SECRET, "otp")
    forged = jwt.encode(
        {
            "typ": TOKEN_TYPE_ACCESS,  # access diyor ama mfa anahtarıyla imzalı
            "sub": "1",
            "tid": 1,
            "role": "ADMIN",
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(hours=1),
        },
        signing_key(SECRET, TOKEN_TYPE_MFA),
        algorithm=ALGORITHM,
    )
    with pytest.raises(TokenError):
        decode_access_token(forged, secret=SECRET)


# ----------------------------------------------------------------------------- doğrulama kodu (OTP)


def test_generated_code_is_six_digits_and_varies() -> None:
    codes = {generate_otp_code() for _ in range(200)}
    assert all(len(code) == OTP_LENGTH and code.isdigit() for code in codes)
    assert len(codes) > 150  # rastgele: 200 üretimde çok sayıda farklı değer


def test_code_keeps_leading_zeros() -> None:
    import app.core.security as security

    original = security.secrets.randbelow
    security.secrets.randbelow = lambda _n: 42  # type: ignore[assignment]
    try:
        assert generate_otp_code() == "000042"
    finally:
        security.secrets.randbelow = original  # type: ignore[assignment]


def test_otp_hash_is_hex_64_and_not_the_code() -> None:
    digest = hash_otp_code("123456", user_id=1, secret=SECRET)
    assert len(digest) == 64
    assert set(digest) <= set("0123456789abcdef")
    assert "123456" not in digest


def test_otp_verification_accepts_right_and_rejects_wrong_code() -> None:
    digest = hash_otp_code("123456", user_id=1, secret=SECRET)
    assert verify_otp_code("123456", user_id=1, secret=SECRET, expected_hash=digest) is True
    assert verify_otp_code("123457", user_id=1, secret=SECRET, expected_hash=digest) is False


def test_otp_hash_is_bound_to_user_and_secret() -> None:
    digest = hash_otp_code("123456", user_id=1, secret=SECRET)
    assert hash_otp_code("123456", user_id=2, secret=SECRET) != digest
    assert hash_otp_code("123456", user_id=1, secret=SECRET + "x") != digest
    # Başka kullanıcının özeti bu kullanıcının kodunu doğrulamaz.
    assert verify_otp_code("123456", user_id=2, secret=SECRET, expected_hash=digest) is False


# -------------------------------------------- oturum: kart sürümü (ver) ve giriş anı (sat)


def test_refreshed_token_keeps_session_start_and_is_capped_by_session_limit() -> None:
    """Yenilenen token ilk girişin anını taşır; bitişi girişin mutlak üst sınırını aşamaz."""
    started = datetime(2026, 12, 5, 8, 0, tzinfo=UTC)
    now = started + timedelta(hours=9)  # üst sınır 10 saat: geriye 60 dk kaldı
    token, expires_at = create_access_token(
        user_id=7,
        tenant_id=3,
        role=Role.OPERATOR,
        amr=("pwd", "otp"),
        token_version=2,
        secret=SECRET,
        expires_minutes=120,
        session_started_at=started,
        session_max_minutes=600,
        now=now,
    )
    # 120 dk değil, oturumun bittiği an (09:00 + 60 dk): 18:00.
    assert expires_at == datetime(2026, 12, 5, 18, 0, tzinfo=UTC)
    payload = jwt.decode(
        token,
        signing_key(SECRET, TOKEN_TYPE_ACCESS),
        algorithms=[ALGORITHM],
        options={"verify_exp": False, "verify_iat": False},  # sabit tarih (TEST-05)
    )
    assert payload["sat"] == int(started.timestamp())
    assert payload["ver"] == 2


def test_session_limit_does_not_shorten_a_fresh_token_inside_the_limit() -> None:
    now = datetime.now(UTC)
    _, expires_at = create_access_token(
        user_id=7,
        tenant_id=3,
        role=Role.OPERATOR,
        amr=("pwd",),
        token_version=0,
        secret=SECRET,
        expires_minutes=120,
        session_max_minutes=600,
        now=now,
    )
    assert expires_at == now + timedelta(minutes=120)


@pytest.mark.parametrize("bad_version", [-1, True, "3", 1.5, None])
def test_invalid_token_version_is_rejected(bad_version: object) -> None:
    with pytest.raises(TokenError):
        decode_access_token(forge_access({"ver": bad_version}), secret=SECRET)


def test_forged_valid_version_is_decoded() -> None:
    """Kontrol grubu: geçerli `ver` ve `sat` ile elle üretilen token çözülür."""
    claims = decode_access_token(forge_access({"ver": 3}), secret=SECRET)
    assert claims.token_version == 3
