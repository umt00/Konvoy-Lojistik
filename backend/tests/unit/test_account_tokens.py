"""Davet/sıfırlama anahtarı, e-posta şablonları ve yeni ayarlar (veritabanı gerekmez)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.mail import build_invite_mail, build_reset_mail
from app.core.security import generate_account_token, hash_account_token

SECRET = "test-only-secret-0123456789-abcdefghijklmnop"
DB_URL = "mssql+pyodbc://u:p@localhost:1433/ftl?driver=ODBC+Driver+18+for+SQL+Server"


def build(**overrides: object) -> Settings:
    values: dict[str, object] = {"database_url": DB_URL, "jwt_secret": SECRET, "mfa_enabled": False}
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


# ----------------------------------------------------------------------------- anahtar


def test_tokens_are_long_unique_and_url_safe() -> None:
    tokens = {generate_account_token() for _ in range(300)}
    assert len(tokens) == 300
    for token in tokens:
        assert len(token) >= 43  # 32 bayt = 256 bit
        assert all(c.isalnum() or c in "-_" for c in token)  # URL'de kodlama gerektirmez


def test_hash_is_hex_64_deterministic_and_not_the_token() -> None:
    token = generate_account_token()
    digest = hash_account_token(token, secret=SECRET)
    assert len(digest) == 64
    assert set(digest) <= set("0123456789abcdef")
    assert digest == hash_account_token(token, secret=SECRET)
    assert token not in digest


def test_hash_depends_on_the_secret_and_the_token() -> None:
    token = generate_account_token()
    digest = hash_account_token(token, secret=SECRET)
    assert digest != hash_account_token(token, secret=SECRET + "x")
    assert digest != hash_account_token(token + "a", secret=SECRET)


# ----------------------------------------------------------------------------- e-posta şablonları


def test_invite_mail_has_the_link_and_does_not_leak_it_elsewhere() -> None:
    link = "https://konvoy.example.com/#invite=ABCDEFGHIJKLMNOPQRSTUVWX"
    mail = build_invite_mail(to="a@b.com", full_name="Ayşe", link=link, ttl_hours=48)
    assert link in mail.body
    assert "Ayşe" in mail.body and "48 saat" in mail.body
    assert "ABCDEFGHIJKLMNOPQRSTUVWX" not in mail.subject
    assert "ABCDEFGHIJKLMNOPQRSTUVWX" not in repr(mail)  # gövde repr'de görünmez


def test_reset_mail_has_the_link_and_the_lifetime() -> None:
    link = "https://konvoy.example.com/#reset=ABCDEFGHIJKLMNOPQRSTUVWX"
    mail = build_reset_mail(to="a@b.com", link=link, ttl_minutes=30)
    assert link in mail.body and "30 dakika" in mail.body
    assert "yok sayın" in mail.body  # isteği siz yapmadıysanız uyarısı


# ----------------------------------------------------------------------------- ayarlar


def test_public_url_defaults_and_trailing_slash_is_removed() -> None:
    assert build().app_public_url == "http://localhost:5173"
    assert build(app_public_url="http://10.1.2.3:5173/").app_public_url == "http://10.1.2.3:5173"


@pytest.mark.parametrize(
    "bad", ["", "konvoy.example.com", "ftp://x.com", "http://x.com/#a", "http://x.com/?a=1"]
)
def test_invalid_public_urls_are_refused(bad: str) -> None:
    with pytest.raises(ValidationError):
        build(app_public_url=bad)


def test_prod_requires_https_links() -> None:
    smtp = {
        "mfa_enabled": True,
        "smtp_host": "smtp.gmail.com",
        "mail_from": "a@gmail.com",
        "trusted_proxies": "none",
    }
    with pytest.raises(ValidationError, match="https"):
        build(app_env="prod", app_public_url="http://konvoy.example.com", **smtp)
    assert build(app_env="prod", app_public_url="https://konvoy.example.com", **smtp)


@pytest.mark.parametrize(
    "field",
    [
        "invite_ttl_hours",
        "reset_ttl_minutes",
        "account_token_cooldown_seconds",
        "account_token_max_per_hour",
    ],
)
def test_link_numbers_must_be_positive(field: str) -> None:
    with pytest.raises(ValidationError):
        build(**{field: 0})


def test_throttle_keys_are_hmac_digests_separated_from_other_purposes() -> None:
    from app.core.security import hash_throttle_key

    secret = "s" * 40
    digest = hash_throttle_key("email:a@x.com", secret=secret)

    assert len(digest) == 64 and "@" not in digest
    assert digest == hash_throttle_key("email:a@x.com", secret=secret)
    assert digest != hash_throttle_key("email:a@x.com", secret="t" * 40)
    assert digest != hash_account_token("email:a@x.com", secret=secret)  # amaçlar ayrı
