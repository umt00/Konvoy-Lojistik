"""scripts/provision_tenant.py: şirket + ekip kurulumu (gerçek SQL Server, sahte gönderici).

Satış senaryosu: müşteri üç e-posta verir (irsaliye hazırlayıcı, yönetici, finans); tek komutla
şirket ve üç davet kurulur. Her test kendi şirketini açar ve sonunda siler.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from scripts import provision_tenant
from tests.integration.api_helpers import ACCEPT, LOGIN, ME, USERS, new_email
from tests.integration.conftest import MailBox
from tests.integration.sql_helpers import purge_audit_log, scalar

PASSWORD = "Sağlam-Parola-2026!"
ClientFactory = Callable[..., TestClient]


@pytest.fixture
def code(engine: Engine) -> Iterator[str]:
    value = f"PV{uuid.uuid4().hex[:8]}"
    yield value
    with engine.begin() as connection:
        params = {"c": value}
        subquery = "SELECT id FROM tenants WHERE code = :c"
        purge_audit_log(connection, f"tenant_id IN ({subquery})", **params)
        for table in ("account_tokens", "login_codes"):
            connection.execute(text(f"DELETE FROM {table} WHERE tenant_id IN ({subquery})"), params)
        connection.execute(text(f"DELETE FROM users WHERE tenant_id IN ({subquery})"), params)
        connection.execute(text("DELETE FROM tenants WHERE code = :c"), params)


def argv(code: str, *invites: str) -> list[str]:
    args = [
        "--code", code, "--title", "Test Nakliyat A.Ş.", "--tax-office", "Test VD",
        "--tax-number", "1234567890", "--address", "Test adresi",
    ]  # fmt: skip
    for invite in invites:
        args += ["--invite", invite]
    return args


def tenant_count(engine: Engine, code: str) -> int:
    return int(scalar(engine, "SELECT COUNT(*) FROM tenants WHERE code = :c", c=code))  # type: ignore[call-overload]


def test_three_person_team_is_provisioned_with_the_right_roles(
    code: str, engine: Engine, mailbox: MailBox
) -> None:
    ayse, bora, cem = new_email(), new_email(), new_email()

    status = provision_tenant.main(
        argv(code, f"{ayse}:dispatcher:Ayşe Yılmaz", f"{bora}:ADMIN:Bora Demir", f"{cem}:FINANCE"),
        send=mailbox.send,
    )

    assert status == 0
    assert sorted(m.to for m in mailbox.mails) == sorted([ayse, bora, cem])
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT email, role, full_name, is_active FROM users WHERE tenant_id = "
                "(SELECT id FROM tenants WHERE code = :c)"
            ),
            {"c": code},
        ).all()
    by_email = {r.email: r for r in rows}
    assert by_email[ayse].role == "DISPATCHER" and by_email[ayse].full_name == "Ayşe Yılmaz"
    assert by_email[bora].role == "ADMIN"
    assert by_email[cem].role == "FINANCE"
    assert by_email[cem].full_name  # ad verilmezse e-postanın baş kısmından türetilir
    assert not any(r.is_active for r in rows)  # parola belirlenene kadar kimse giremez
    audit = scalar(
        engine,
        "SELECT COUNT(*) FROM audit_log WHERE action = N'USER_INVITED' AND actor_user_id IS NULL "
        "AND tenant_id = (SELECT id FROM tenants WHERE code = :c)",
        c=code,
    )
    assert audit == 3


def test_invited_team_can_set_passwords_and_gets_different_access(
    code: str, mailbox: MailBox, make_client: ClientFactory
) -> None:
    client = make_client(mfa_enabled=False)
    dispatcher, boss = new_email(), new_email()
    provision_tenant.main(
        argv(code, f"{dispatcher}:DISPATCHER", f"{boss}:ADMIN"), send=mailbox.send
    )
    for mail in mailbox.mails:
        token = mail.body.split("#invite=", 1)[1].split()[0]
        assert client.post(ACCEPT, json={"token": token, "password": PASSWORD}).status_code == 200

    def token_of(email: str) -> dict[str, str]:
        response = client.post(LOGIN, json={"email": email, "password": PASSWORD})
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['data']['access_token']}"}

    dispatcher_headers, boss_headers = token_of(dispatcher), token_of(boss)

    assert client.get(ME, headers=dispatcher_headers).json()["data"]["role"] == "DISPATCHER"
    assert client.get(USERS, headers=dispatcher_headers).status_code == 403
    assert client.get(USERS, headers=boss_headers).status_code == 200


def test_one_bad_invite_writes_nothing(code: str, engine: Engine, mailbox: MailBox) -> None:
    taken = new_email()
    provision_tenant.main(argv(code, f"{taken}:ADMIN"), send=mailbox.send)
    other = f"PV{uuid.uuid4().hex[:8]}"
    mailbox.mails.clear()

    with pytest.raises(SystemExit, match="Hiçbir şey yazılmadı"):
        provision_tenant.main(
            argv(other, f"{new_email()}:ADMIN", f"{taken}:FINANCE"), send=mailbox.send
        )

    assert tenant_count(engine, other) == 0  # şirket de geri alındı
    assert mailbox.mails == []


def test_new_company_needs_an_admin_invite(code: str, engine: Engine, mailbox: MailBox) -> None:
    with pytest.raises(SystemExit, match="en az bir ADMIN"):
        provision_tenant.main(argv(code, f"{new_email()}:VIEWER"), send=mailbox.send)

    assert tenant_count(engine, code) == 0


def test_existing_company_can_get_more_people_without_a_new_admin(
    code: str, engine: Engine, mailbox: MailBox
) -> None:
    provision_tenant.main(argv(code, f"{new_email()}:ADMIN"), send=mailbox.send)

    assert provision_tenant.main(argv(code, f"{new_email()}:VIEWER"), send=mailbox.send) == 0

    assert (
        scalar(
            engine,
            "SELECT COUNT(*) FROM users WHERE tenant_id = (SELECT id FROM tenants WHERE code = :c)",
            c=code,
        )
        == 2
    )


@pytest.mark.parametrize(
    ("invites", "message"),
    [
        (["kisi@x.com"], "Biçim"),
        (["kisi@x.com:PATRON"], "geçerli bir rol değil"),
        (["gecersiz-eposta:ADMIN"], "Geçersiz e-posta"),
        (["a@x.com:ADMIN", "A@X.com:VIEWER"], "birden çok kez"),
    ],
)
def test_invalid_input_is_rejected_before_anything_is_written(
    code: str, engine: Engine, mailbox: MailBox, invites: list[str], message: str
) -> None:
    with pytest.raises(SystemExit, match=message):
        provision_tenant.main(argv(code, *invites), send=mailbox.send)

    assert tenant_count(engine, code) == 0
    assert mailbox.mails == []


def test_a_mail_failure_keeps_the_user_invited_and_reports_it(
    code: str, engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(mail: object) -> None:
        raise ConnectionError("smtp kapalı")

    with pytest.raises(SystemExit) as caught:
        provision_tenant.main(argv(code, f"{new_email()}:ADMIN"), send=broken)

    assert caught.value.code == 1
    assert "GÖNDERİLEMEDİ" in capsys.readouterr().out
    assert tenant_count(engine, code) == 1  # kayıt durur; yeniden gönderilebilir
