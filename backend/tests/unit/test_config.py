"""core/config.py birim testleri: güvensiz ayar uygulamayı açtırmamalı, secret sızmamalı."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings

GOOD_SECRET = "test-only-secret-0123456789-abcdefghijklmnop"
DB_URL = "mssql+pyodbc://u:p@localhost:1433/ftl?driver=ODBC+Driver+18+for+SQL+Server"


def build(**overrides: object) -> Settings:
    # _env_file=None: gerçek .env dosyası testi etkilemesin.
    values: dict[str, object] = {"database_url": DB_URL, "jwt_secret": GOOD_SECRET}
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_valid_settings_load() -> None:
    settings = build()
    assert settings.jwt_expire_minutes == 480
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


def test_docs_are_disabled_in_prod() -> None:
    assert build(app_env="prod").docs_enabled is False


def test_cors_origins_are_split_and_trimmed() -> None:
    settings = build(cors_origins=" http://localhost:5173 , https://app.example.com ,")
    assert settings.cors_origin_list == ["http://localhost:5173", "https://app.example.com"]
    assert build().cors_origin_list == []
