"""core/security.py birim testleri: parola özeti ve JWT.

Veritabanı gerekmez. Gerçek JWT_SECRET kullanılmaz; sabit bir test anahtarı yeterlidir.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.context import Role
from app.core.security import (
    ALGORITHM,
    TokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_dummy_password,
    verify_password,
)

SECRET = "test-only-secret-0123456789-abcdefghijklmnop"  # >= 32 karakter, gerçek anahtar DEĞİL


def make_token(**overrides: object) -> str:
    args: dict[str, object] = {
        "user_id": 7,
        "tenant_id": 3,
        "role": Role.OPERATOR,
        "amr": ("pwd",),
        "secret": SECRET,
        "expires_minutes": 480,
    }
    args.update(overrides)
    token, _ = create_access_token(**args)  # type: ignore[arg-type]
    return token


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


# ----------------------------------------------------------------------------- token


def test_token_round_trip() -> None:
    claims = decode_access_token(make_token(), secret=SECRET)
    assert claims.user_id == 7
    assert claims.tenant_id == 3
    assert claims.role is Role.OPERATOR
    assert claims.amr == ("pwd",)
    assert claims.expires_at - claims.issued_at == timedelta(minutes=480)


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


def test_alg_none_token_is_rejected() -> None:
    now = datetime.now(UTC)
    unsigned = jwt.encode(
        {"sub": "1", "tid": 1, "role": "ADMIN", "iat": now, "exp": now + timedelta(hours=1)},
        key="",
        algorithm="none",
    )
    with pytest.raises(TokenError):
        decode_access_token(unsigned, secret=SECRET)


@pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")
def test_other_hmac_algorithm_is_rejected() -> None:
    now = datetime.now(UTC)
    payload = {"sub": "1", "tid": 1, "role": "ADMIN", "iat": now, "exp": now + timedelta(hours=1)}
    assert ALGORITHM == "HS256"
    token = jwt.encode(payload, SECRET, algorithm="HS512")
    with pytest.raises(TokenError):
        decode_access_token(token, secret=SECRET)


@pytest.mark.parametrize("missing", ["sub", "tid", "role", "iat", "exp"])
def test_missing_required_claim_is_rejected(missing: str) -> None:
    now = datetime.now(UTC)
    payload: dict[str, object] = {
        "sub": "1",
        "tid": 1,
        "role": "ADMIN",
        "iat": now,
        "exp": now + timedelta(hours=1),
    }
    del payload[missing]
    token = jwt.encode(payload, SECRET, algorithm=ALGORITHM)
    with pytest.raises(TokenError):
        decode_access_token(token, secret=SECRET)


def test_unknown_role_is_rejected() -> None:
    now = datetime.now(UTC)
    payload = {"sub": "1", "tid": 1, "role": "ROOT", "iat": now, "exp": now + timedelta(hours=1)}
    token = jwt.encode(payload, SECRET, algorithm=ALGORITHM)
    with pytest.raises(TokenError):
        decode_access_token(token, secret=SECRET)


def test_non_numeric_subject_is_rejected() -> None:
    now = datetime.now(UTC)
    payload = {"sub": "abc", "tid": 1, "role": "ADMIN", "iat": now, "exp": now + timedelta(hours=1)}
    token = jwt.encode(payload, SECRET, algorithm=ALGORITHM)
    with pytest.raises(TokenError):
        decode_access_token(token, secret=SECRET)


def test_garbage_string_is_rejected() -> None:
    with pytest.raises(TokenError):
        decode_access_token("bu.bir.token-degil", secret=SECRET)
