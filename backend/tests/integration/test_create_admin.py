"""scripts/create_admin.py entegrasyon testleri (gerçek SQL Server, geçici şirketler).

Betik, kullanıcı hesabı açmanın tek yolu olduğu için rol seçimi ve çift kayıt koruması sınanır.
Her test kendi şirketini açar ve sonunda siler; gerçek hesaplara dokunulmaz.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, text

from app.core.security import verify_password
from scripts import create_admin

PASSWORD = "Test-Parola-123!"


@pytest.fixture
def tenant_code(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setenv("CREATE_ADMIN_PASSWORD", PASSWORD)
    code = f"CA{uuid.uuid4().hex[:8]}"
    yield code
    with engine.begin() as connection:
        params = {"c": code}
        subquery = "SELECT id FROM tenants WHERE code = :c"
        connection.execute(text(f"DELETE FROM login_codes WHERE tenant_id IN ({subquery})"), params)
        connection.execute(text(f"DELETE FROM users WHERE tenant_id IN ({subquery})"), params)
        connection.execute(text("DELETE FROM tenants WHERE code = :c"), params)


def run(email: str, code: str, *extra: str) -> int:
    return create_admin.main(["--email", email, "--tenant-code", code, *extra])


def user_row(engine: Engine, email: str) -> tuple[str, str]:
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT role, password_hash FROM users WHERE email = :e"), {"e": email}
        ).one()
    return str(row[0]), str(row[1])


def test_first_user_is_admin_and_password_is_hashed(engine: Engine, tenant_code: str) -> None:
    email = f"ilk-{uuid.uuid4().hex[:8]}@konvoytest.com"
    assert run(email, tenant_code) == 0
    role, password_hash = user_row(engine, email)
    assert role == "ADMIN"
    assert PASSWORD not in password_hash
    assert verify_password(PASSWORD, password_hash)


def test_second_user_joins_existing_tenant_with_chosen_role(
    engine: Engine, tenant_code: str, capsys: pytest.CaptureFixture[str]
) -> None:
    first = f"ilk-{uuid.uuid4().hex[:8]}@konvoytest.com"
    second = f"calisan-{uuid.uuid4().hex[:8]}@konvoytest.com"
    run(first, tenant_code)
    run(second, tenant_code, "--role", "OPERATOR", "--full-name", "Ayşe Yılmaz")

    assert "mevcut şirkete eklendi" in capsys.readouterr().out
    assert user_row(engine, second)[0] == "OPERATOR"
    with engine.connect() as connection:
        tenants = connection.execute(
            text("SELECT COUNT(DISTINCT tenant_id) FROM users WHERE email IN (:a, :b)"),
            {"a": first, "b": second},
        ).scalar_one()
    assert tenants == 1  # ikisi de aynı şirkette


def test_duplicate_email_is_refused(tenant_code: str) -> None:
    email = f"cift-{uuid.uuid4().hex[:8]}@konvoytest.com"
    run(email, tenant_code)
    with pytest.raises(SystemExit, match="zaten kayıtlı"):
        run(email, tenant_code)


def test_invalid_role_and_email_are_refused(tenant_code: str) -> None:
    with pytest.raises(SystemExit):
        run("a@konvoytest.com", tenant_code, "--role", "ROOT")  # argparse reddeder
    with pytest.raises(SystemExit, match="Geçersiz e-posta"):
        run("bu-bir-eposta-degil", tenant_code)


def test_short_password_is_refused(tenant_code: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CREATE_ADMIN_PASSWORD", "kisa")
    with pytest.raises(SystemExit, match="en az 10"):
        run("kisa@konvoytest.com", tenant_code)
