"""core/config.py birim testleri: güvensiz ayar uygulamayı açtırmamalı, secret sızmamalı."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings

GOOD_SECRET = "test-only-secret-0123456789-abcdefghijklmnop"
DB_URL = "mssql+pyodbc://u:p@localhost:1433/ftl?driver=ODBC+Driver+18+for+SQL+Server"


def build(**overrides: object) -> Settings:
    # _env_file=None: gerçek .env dosyası testi etkilemesin.
    values: dict[str, object] = {
        "database_url": DB_URL,
        "jwt_secret": GOOD_SECRET,
        "app_env": "local",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_valid_settings_load() -> None:
    settings = build()
    assert settings.jwt_expire_minutes == 120
    assert settings.session_max_hours == 10
    assert settings.app_env == "local"
    assert settings.docs_enabled is True


@pytest.mark.parametrize(
    "bad_secret",
    ["", "kisa", "x" * 31, "change-me-to-a-long-random-string-0123456789"],
)
def test_weak_or_placeholder_secret_is_rejected(bad_secret: str) -> None:
    with pytest.raises(ValidationError):
        build(jwt_secret=bad_secret)


def test_rejected_secret_is_not_echoed_in_error() -> None:
    weak = "kisa-gizli-deger-42"
    with pytest.raises(ValidationError) as info:
        build(jwt_secret=weak)
    assert weak not in str(info.value)


def test_secrets_are_hidden_in_repr() -> None:
    text = repr(build())
    assert GOOD_SECRET not in text
    assert "u:p@" not in text  # veritabanı şifresi de görünmemeli


def test_expire_minutes_must_be_positive() -> None:
    with pytest.raises(ValidationError):
        build(jwt_expire_minutes=0)


def test_expire_minutes_upper_limit_is_120() -> None:
    """Yönerge SES-01: erişim token'ı en çok 120 dk (uzun oturum yenilemeyle)."""
    assert build(jwt_expire_minutes=120).jwt_expire_minutes == 120
    with pytest.raises(ValidationError):
        build(jwt_expire_minutes=121)


def test_session_max_hours_limits() -> None:
    assert build(session_max_hours=1).session_max_hours == 1
    assert build(session_max_hours=24).session_max_hours == 24
    for bad in (0, 25):
        with pytest.raises(ValidationError):
            build(session_max_hours=bad)


def test_docs_are_disabled_in_prod() -> None:
    settings = build(
        app_env="prod",
        mfa_enabled=True,
        app_public_url="https://konvoy.example.com",
        trusted_proxies="none",
        **SMTP,
    )
    assert settings.docs_enabled is False


def test_cors_origins_are_split_and_trimmed() -> None:
    settings = build(cors_origins=" http://localhost:5173 , https://app.example.com ,")
    assert settings.cors_origin_list == ["http://localhost:5173", "https://app.example.com"]
    assert build().cors_origin_list == []


# ----------------------------------------------------------------------------- MFA / SMTP

SMTP = {"smtp_host": "smtp.gmail.com", "mail_from": "gonderen@gmail.com"}


def test_mfa_defaults_are_safe_and_strict() -> None:
    settings = build(mfa_enabled=True, **SMTP)
    assert settings.mfa_enabled is True
    assert settings.mfa_code_ttl_minutes == 10
    assert settings.mfa_max_attempts == 5
    assert settings.mfa_resend_cooldown_seconds == 60
    assert settings.mfa_max_codes_per_hour == 5
    assert settings.smtp_port == 587
    assert settings.smtp_security == "starttls"


def test_mfa_enabled_requires_smtp_host_and_sender() -> None:
    with pytest.raises(ValidationError, match="SMTP_HOST"):
        build(mfa_enabled=True)
    with pytest.raises(ValidationError, match="MAIL_FROM"):
        build(mfa_enabled=True, smtp_host="smtp.gmail.com")


def test_mfa_can_be_disabled_outside_prod_without_smtp() -> None:
    assert build(mfa_enabled=False).mfa_enabled is False


def test_mfa_cannot_be_disabled_in_prod() -> None:
    with pytest.raises(ValidationError, match="MFA_ENABLED kapatılamaz"):
        build(
            app_env="prod",
            mfa_enabled=False,
            app_public_url="https://konvoy.example.com",
            trusted_proxies="none",
        )


def test_smtp_username_and_password_must_come_together() -> None:
    with pytest.raises(ValidationError, match="birlikte"):
        build(mfa_enabled=True, smtp_username="a@gmail.com", **SMTP)
    with pytest.raises(ValidationError, match="birlikte"):
        build(mfa_enabled=True, smtp_password="sadece-parola", **SMTP)


def test_smtp_password_is_hidden_and_not_echoed_in_errors() -> None:
    secret = "abcd-efgh-ijkl-mnop"
    settings = build(mfa_enabled=True, smtp_username="a@gmail.com", smtp_password=secret, **SMTP)
    assert secret not in repr(settings)
    assert settings.smtp_password.get_secret_value() == secret
    with pytest.raises(ValidationError) as info:
        build(mfa_enabled=True, smtp_password=secret, **SMTP)  # kullanıcı adı eksik
    assert secret not in str(info.value)


@pytest.mark.parametrize(
    "field",
    ["mfa_code_ttl_minutes", "mfa_max_attempts", "mfa_resend_cooldown_seconds", "smtp_port"],
)
def test_mfa_numbers_must_be_positive(field: str) -> None:
    with pytest.raises(ValidationError):
        build(**{field: 0})


def test_sender_name_defaults_to_konvoy_and_rejects_control_characters() -> None:
    assert build().mail_from_name == "Konvoy"
    with pytest.raises(ValidationError, match="MAIL_FROM_NAME"):
        build(mail_from_name="Konvoy\nBcc: x@y.com")


@pytest.mark.parametrize("bad", ["adres-degil", "a@x.com, b@x.com", "a@x.com\nBcc: c@x.com"])
def test_reply_to_must_be_a_single_address(bad: str) -> None:
    with pytest.raises(ValidationError, match="MAIL_REPLY_TO"):
        build(mail_reply_to=bad)


def test_login_throttle_defaults_and_validation() -> None:
    settings = build()
    assert (settings.login_max_failures, settings.login_ip_max_failures) == (5, 30)
    assert (settings.login_window_minutes, settings.login_lock_minutes) == (15, 15)
    with pytest.raises(ValidationError):
        build(login_max_failures=0)


@pytest.mark.parametrize(
    "bad",
    [
        "http://x.example/l.png",
        "ftp://x/l.png",
        "javascript:alert(1)",
        'https://x/"a',
        "https://x/ y",
    ],
)
def test_logo_url_must_be_one_https_address(bad: str) -> None:
    with pytest.raises(ValidationError, match="MAIL_LOGO_URL"):
        build(mail_logo_url=bad)


def test_logo_url_is_optional_and_trimmed() -> None:
    assert build(mail_logo_url="").mail_logo_url == ""
    assert (
        build(mail_logo_url="  https://x.example/l.png ").mail_logo_url == "https://x.example/l.png"
    )


# --- Güvenilir ters vekiller (DOS-03) ---


def prod(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "app_env": "prod",
        "mfa_enabled": True,
        "app_public_url": "https://konvoy.example.com",
        **SMTP,
    }
    values.update(overrides)
    return build(**values)


def test_trusted_proxies_default_is_empty_and_reads_no_header() -> None:
    settings = build()
    assert settings.trusted_proxies == ""
    assert settings.trusted_proxy_networks == ()


def test_trusted_proxies_accept_addresses_and_networks() -> None:
    settings = build(trusted_proxies=" 172.29.53.10 , 10.0.0.0/24,::1 ")
    assert [str(n) for n in settings.trusted_proxy_networks] == [
        "172.29.53.10/32",
        "10.0.0.0/24",
        "::1/128",
    ]


@pytest.mark.parametrize("value", ["none", "NONE", " None "])
def test_trusted_proxies_none_means_no_proxy(value: str) -> None:
    settings = build(trusted_proxies=value)
    assert settings.trusted_proxies == "none"
    assert settings.trusted_proxy_networks == ()


@pytest.mark.parametrize(
    "bad", ["*", "0.0.0.0/0", "::/0", "caddy", "10.0.0.5/24", "300.1.1.1", "10.0.0.1, *"]
)
def test_trusted_proxies_refuse_everyone_and_garbage(bad: str) -> None:
    with pytest.raises(ValidationError, match="TRUSTED_PROXIES"):
        build(trusted_proxies=bad)


def test_prod_requires_trusted_proxies_decision() -> None:
    with pytest.raises(ValidationError, match="TRUSTED_PROXIES"):
        prod()
    assert prod(trusted_proxies="none").trusted_proxy_networks == ()
    assert len(prod(trusted_proxies="172.29.53.10").trusted_proxy_networks) == 1


# --- Ortam adı (CFG-01) ---


def test_app_env_has_no_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APP_ENV", raising=False)
    with pytest.raises(ValidationError, match="app_env"):
        Settings(_env_file=None, database_url=DB_URL, jwt_secret=GOOD_SECRET)  # type: ignore[call-arg]


@pytest.mark.parametrize("bad", ["", "production", "dev", "PROD "])
def test_app_env_must_be_exact(bad: str) -> None:
    with pytest.raises(ValidationError):
        build(app_env=bad)


# --- Veritabanı zaman aşımları (DB-04) ---


def test_db_timeout_defaults() -> None:
    settings = build()
    assert settings.db_connect_timeout_seconds == 10
    assert settings.db_query_timeout_seconds == 30
    assert settings.db_pool_timeout_seconds == 10


@pytest.mark.parametrize(
    "field", ["db_connect_timeout_seconds", "db_query_timeout_seconds", "db_pool_timeout_seconds"]
)
@pytest.mark.parametrize("bad", [0, -1, 301])
def test_db_timeouts_cannot_be_disabled_or_huge(field: str, bad: int) -> None:
    # 0 pyodbc'de "sınırsız" demektir.
    with pytest.raises(ValidationError, match="zaman aşımı"):
        build(**{field: bad})
