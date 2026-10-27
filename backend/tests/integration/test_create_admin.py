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
from tests.integration.conftest import MailBox
from tests.integration.sql_helpers import purge_audit_log

PASSWORD = "Test-Parola-123!"


@pytest.fixture
def tenant_code(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setenv("CREATE_ADMIN_PASSWORD", PASSWORD)
    code = f"CA{uuid.uuid4().hex[:8]}"
    yield code
    with engine.begin() as connection:
        params = {"c": code}
        subquery = "SELECT id FROM tenants WHERE code = :c"
        purge_audit_log(connection, f"tenant_id IN ({subquery})", **params)
        for table in ("account_tokens", "login_codes"):
            connection.execute(text(f"DELETE FROM {table} WHERE tenant_id IN ({subquery})"), params)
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


def test_new_roles_can_be_created_and_creation_is_audited(engine: Engine, tenant_code: str) -> None:
    admin = f"ilk-{uuid.uuid4().hex[:8]}@konvoytest.com"
    viewer = f"izleyici-{uuid.uuid4().hex[:8]}@konvoytest.com"
    run(admin, tenant_code)
    run(viewer, tenant_code, "--role", "VIEWER")

    assert user_row(engine, viewer)[0] == "VIEWER"
    with engine.connect() as connection:
        entry = connection.execute(
            text(
                "SELECT action, actor_user_id, changes FROM audit_log WHERE entity_id = "
                "(SELECT id FROM users WHERE email = :e)"
            ),
            {"e": viewer},
        ).one()
    assert entry.action == "USER_CREATED" and entry.actor_user_id is None  # komut satırı
    assert "cli_password" in entry.changes and PASSWORD not in entry.changes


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


# --------------------------------------------------------------------------- davet modu (--invite)


def invite_args(tenant_code: str, email: str, *extra: str):  # type: ignore[no-untyped-def]
    return create_admin.parse_args(
        [
            "--email",
            email,
            "--tenant-code",
            tenant_code,
            "--invite",
            "--full-name",
            "Ayşe Yılmaz",
            *extra,
        ]
    )


def test_invite_mode_creates_an_inactive_user_and_sends_the_link(
    engine: Engine, tenant_code: str, mailbox: MailBox, capsys: pytest.CaptureFixture[str]
) -> None:
    email = f"davetli-{uuid.uuid4().hex[:8]}@konvoytest.com"
    args = invite_args(tenant_code, email, "--role", "ADMIN")

    message = create_admin.create_invited_user(args, email, send=mailbox.send)

    assert "davet edildi" in message and "yeni şirket açıldı" in message
    assert len(mailbox.mails) == 1 and mailbox.mails[0].to == email
    kind, token = mailbox.last_link()
    assert kind == "invite" and token not in message
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT role, is_active, full_name FROM users WHERE email = :e"), {"e": email}
        ).one()
    assert (row[0], bool(row[1]), row[2]) == ("ADMIN", False, "Ayşe Yılmaz")
    assert token not in capsys.readouterr().out  # anahtar ekrana basılmaz


def test_invite_mode_into_an_existing_company(
    engine: Engine, tenant_code: str, mailbox: MailBox
) -> None:
    first = f"ilk-{uuid.uuid4().hex[:8]}@konvoytest.com"
    second = f"ikinci-{uuid.uuid4().hex[:8]}@konvoytest.com"
    create_admin.create_invited_user(invite_args(tenant_code, first), first, send=mailbox.send)

    message = create_admin.create_invited_user(
        invite_args(tenant_code, second, "--role", "FINANCE"), second, send=mailbox.send
    )

    assert "mevcut şirkete eklendi" in message
    with engine.connect() as connection:
        companies = connection.execute(
            text("SELECT COUNT(DISTINCT tenant_id) FROM users WHERE email IN (:a, :b)"),
            {"a": first, "b": second},
        ).scalar_one()
    assert companies == 1


def test_invite_mode_refuses_a_taken_email_and_rolls_back_the_new_company(
    engine: Engine, tenant_code: str, mailbox: MailBox
) -> None:
    taken = f"dolu-{uuid.uuid4().hex[:8]}@konvoytest.com"
    run(taken, tenant_code)  # parola modu ile zaten kayıtlı
    other_code = f"{tenant_code}X"[:20]
    try:
        with pytest.raises(SystemExit, match="Hiçbir şey yazılmadı"):
            create_admin.create_invited_user(
                invite_args(other_code, taken), taken, send=mailbox.send
            )
        assert mailbox.mails == []
        with engine.connect() as connection:
            created = connection.execute(
                text("SELECT COUNT(*) FROM tenants WHERE code = :c"), {"c": other_code}
            ).scalar_one()
        assert created == 0  # yeni şirket de geri alındı
    finally:
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM tenants WHERE code = :c"), {"c": other_code})


def test_failed_mail_leaves_the_user_invited_and_explains_how_to_resend(
    engine: Engine, tenant_code: str
) -> None:
    email = f"gonderilemedi-{uuid.uuid4().hex[:8]}@konvoytest.com"

    def broken(_mail: object) -> None:
        raise ConnectionRefusedError("sunucu kapalı")

    with pytest.raises(SystemExit) as info:
        create_admin.create_invited_user(invite_args(tenant_code, email), email, send=broken)

    assert "GÖNDERİLEMEDİ" in str(info.value) and "resend-invite" in str(info.value)
    with engine.connect() as connection:
        active = connection.execute(
            text("SELECT is_active FROM users WHERE email = :e"), {"e": email}
        ).scalar_one()
    assert not active  # davetli olarak kaldı, kaybolmadı
