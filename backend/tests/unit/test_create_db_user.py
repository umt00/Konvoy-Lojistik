"""scripts/create_db_user.py doğrulama kuralları (veritabanı gerekmez)."""

from __future__ import annotations

import pytest

from scripts import create_db_user

# Betik `migrate` modülünü kendi yoluyla yükler; fırlattığı sınıf bu. (`scripts.migrate` ayrı bir
# modül nesnesi olduğundan onun MigrationError'ı farklı bir sınıf sayılır.)
MigrationError = create_db_user.MigrationError

GOOD = "Aa1!" + "b" * 12


@pytest.mark.parametrize("name", ["ftl_app", "App1", "_x", "a" * 64])
def test_valid_login_names(name: str) -> None:
    create_db_user.check_login_name(name)


@pytest.mark.parametrize("name", ["", "1abc", "a b", "a]; DROP LOGIN sa;--", "a-b", "a" * 65, "ı"])
def test_invalid_login_names_are_refused(name: str) -> None:
    with pytest.raises(MigrationError):
        create_db_user.check_login_name(name)


def test_valid_password() -> None:
    create_db_user.check_password(GOOD)
    create_db_user.check_password("K" + "0123456789abcdef0123" + "!9A")


@pytest.mark.parametrize(
    "bad",
    [
        "Kisa1!",  # çok kısa
        "a" * 12,  # tek tür karakter
        "abcdefgh1234",  # küçük harf + rakam: yalnızca iki tür
        "Aa1!" + "b" * 11 + "'",  # tırnak: SQL metnine girmemeli
        "Aa1!" + "b" * 8 + " bbb",  # boşluk
        "Aa1!" + "b" * 8 + ";--x",  # noktalı virgül / yorum
        "Aa1!" + "ş" * 10,  # izin verilmeyen karakter
    ],
)
def test_weak_or_unsafe_passwords_are_refused_without_echo(bad: str) -> None:
    with pytest.raises(MigrationError) as info:
        create_db_user.check_password(bad)
    assert bad not in str(info.value)
