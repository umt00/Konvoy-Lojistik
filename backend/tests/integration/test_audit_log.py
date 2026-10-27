"""Denetim izi (audit_log) ve izne dayalı yetki: gerçek SQL Server.

Kanıtlanan: her yazan akış kayıt bırakır, kayıt iş geri alınınca gider, değişmezdir, gizli alan
içermez, başka şirkete görünmez ve yalnızca `audit:read` izni olan rol okuyabilir.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from tests.integration.api_helpers import (
    ACCEPT,
    FORGOT,
    LOGIN,
    ME,
    RESET,
    USERS,
    VERIFY,
    invite,
    login_headers,
    new_email,
)
from tests.integration.conftest import Account, MailBox
from tests.integration.sql_helpers import age_account_tokens, run_sql, scalar

AUDIT = "/api/v1/audit-log"
STRONG_PASSWORD = "Sağlam-Parola-2026!"
AccountFactory = Callable[..., Account]
ClientFactory = Callable[..., TestClient]


@pytest.fixture
def client(make_client: ClientFactory) -> TestClient:  # type: ignore[override]
    return make_client(mfa_enabled=False)


def rows(engine: Engine, tenant_id: int, **where: object) -> list[dict[str, Any]]:
    clauses = "".join(f" AND {column} = :{column}" for column in where)
    with engine.connect() as connection:
        result = connection.execute(
            text(f"SELECT * FROM audit_log WHERE tenant_id = :tenant_id{clauses} ORDER BY id"),
            {"tenant_id": tenant_id, **where},
        )
        return [dict(row) for row in result.mappings()]


def actions(engine: Engine, tenant_id: int) -> list[str]:
    return [row["action"] for row in rows(engine, tenant_id)]


def user_id_of(engine: Engine, email: str) -> int:
    return int(scalar(engine, "SELECT id FROM users WHERE email = :e", e=email))  # type: ignore[call-overload]


# --------------------------------------------------------------------------- kullanıcı yönetimi


def test_invite_leaves_a_trace_with_the_actor_and_request_info(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    email = new_email()

    response = invite(client, login_headers(client, admin), email, "DISPATCHER")

    assert response.status_code == 201
    entry = rows(engine, admin.tenant_id, action="USER_INVITED")[0]
    assert entry["actor_user_id"] == admin.user_id
    assert entry["actor_email"] == admin.email  # anlık kopya
    assert entry["entity_type"] == "user"
    assert entry["entity_id"] == response.json()["data"]["user"]["id"]
    assert entry["request_id"] == response.headers["X-Request-ID"]
    assert entry["ip"]
    changes = json.loads(entry["changes"])
    assert changes["email"]["new"] == email
    assert changes["role"]["new"] == "DISPATCHER"


def test_audit_log_never_contains_secrets(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    email = new_email()
    headers = login_headers(client, admin)
    invite(client, headers, email)
    _, token = mailbox.last_link()
    client.post(ACCEPT, json={"token": token, "password": STRONG_PASSWORD})
    client.post(LOGIN, json={"email": email, "password": "yanlış-parola-123"})

    blob = json.dumps(rows(engine, admin.tenant_id), default=str).lower()

    for secret in (token.lower(), STRONG_PASSWORD.lower(), "argon2", "password_hash"):
        assert secret not in blob


def test_a_failed_action_leaves_no_trace(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    # Aynı transaction'da yazıldığı için iş geri alınırsa kayıt da gider.
    admin = create_account(role="ADMIN")
    headers = login_headers(client, admin)
    taken = create_account(role="OPERATOR")
    before = len(rows(engine, admin.tenant_id))

    response = invite(client, headers, taken.email)

    assert response.status_code == 422
    assert len(rows(engine, admin.tenant_id)) == before


def test_resend_and_status_changes_are_recorded(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    staff = create_account(role="OPERATOR", tenant_id=admin.tenant_id)
    headers = login_headers(client, admin)
    email = new_email()
    invited = invite(client, headers, email).json()["data"]["user"]["id"]

    limited = client.post(f"{USERS}/{invited}/resend-invite", headers=headers)
    assert limited.json()["data"]["sent"] is False  # bekleme süresi: kayıt yazılmaz
    age_account_tokens(engine, invited)
    assert client.post(f"{USERS}/{invited}/resend-invite", headers=headers).json()["data"]["sent"]
    client.post(f"{USERS}/{staff.user_id}/deactivate", headers=headers)
    client.post(f"{USERS}/{staff.user_id}/activate", headers=headers)
    client.post(f"{USERS}/{staff.user_id}/activate", headers=headers)  # zaten aktif: kayıt yok
    client.post(f"{USERS}/{invited}/deactivate", headers=headers)  # bekleyen daveti iptal

    assert actions(engine, admin.tenant_id) == [
        "LOGIN_SUCCEEDED",
        "USER_INVITED",
        "USER_INVITE_RESENT",
        "USER_DEACTIVATED",
        "USER_ACTIVATED",
        "USER_DEACTIVATED",
    ]
    first = rows(engine, admin.tenant_id, action="USER_DEACTIVATED")[0]
    assert json.loads(first["changes"]) == {"is_active": {"old": True, "new": False}}
    revoked = rows(engine, admin.tenant_id, action="USER_DEACTIVATED")[1]
    assert json.loads(revoked["changes"]) == {"pending_invite": {"old": True, "new": False}}


def test_role_change_is_recorded_and_ends_the_open_session(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    staff = create_account(role="OPERATOR", tenant_id=admin.tenant_id)
    staff_headers = login_headers(client, staff)
    assert client.get(ME, headers=staff_headers).status_code == 200

    response = client.patch(
        f"{USERS}/{staff.user_id}/role",
        headers=login_headers(client, admin),
        json={"role": "VIEWER"},
    )

    assert response.status_code == 200 and response.json()["data"]["role"] == "VIEWER"
    entry = rows(engine, admin.tenant_id, action="USER_ROLE_CHANGED")[0]
    assert json.loads(entry["changes"]) == {"role": {"old": "OPERATOR", "new": "VIEWER"}}
    assert entry["actor_user_id"] == admin.user_id and entry["entity_id"] == staff.user_id
    # Eski token'daki rol artık veritabanıyla uyuşmuyor: oturum kapanır.
    assert client.get(ME, headers=staff_headers).status_code == 401
    assert client.get(ME, headers=login_headers(client, staff)).status_code == 200


def test_role_change_rules(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    other_company = create_account(role="OPERATOR")
    headers = login_headers(client, admin)

    own = client.patch(f"{USERS}/{admin.user_id}/role", headers=headers, json={"role": "VIEWER"})
    foreign = client.patch(
        f"{USERS}/{other_company.user_id}/role", headers=headers, json={"role": "VIEWER"}
    )
    invalid = client.patch(f"{USERS}/{admin.user_id}/role", headers=headers, json={"role": "ROOT"})
    same = client.patch(
        f"{USERS}/{other_company.user_id}/role", headers=headers, json={"role": "OPERATOR"}
    )

    assert own.status_code == 409  # kendi rolünü değiştiremez
    assert foreign.status_code == 404  # başka şirketin kullanıcısı görünmez
    assert invalid.status_code == 422
    assert same.status_code == 404
    assert not rows(engine, admin.tenant_id, action="USER_ROLE_CHANGED")
    assert scalar(engine, "SELECT role FROM users WHERE id = :u", u=other_company.user_id) == (
        "OPERATOR"
    )


def test_unchanged_role_writes_nothing(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    staff = create_account(role="FINANCE", tenant_id=admin.tenant_id)

    response = client.patch(
        f"{USERS}/{staff.user_id}/role",
        headers=login_headers(client, admin),
        json={"role": "FINANCE"},
    )

    assert response.status_code == 200
    assert not rows(engine, admin.tenant_id, action="USER_ROLE_CHANGED")


# --------------------------------------------------------------------------- hesap akışları


def test_invite_acceptance_and_password_reset_are_recorded_under_the_persons_name(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    email = new_email()
    invite(client, login_headers(client, admin), email)
    _, token = mailbox.last_link()
    assert (
        client.post(ACCEPT, json={"token": token, "password": STRONG_PASSWORD}).status_code == 200
    )
    person = user_id_of(engine, email)

    assert client.post(FORGOT, json={"email": email}).status_code == 200
    _, reset_token = mailbox.last_link()
    new_password = STRONG_PASSWORD + "-Yeni"
    assert (
        client.post(RESET, json={"token": reset_token, "password": new_password}).status_code == 200
    )

    mine = [r for r in rows(engine, admin.tenant_id) if r["actor_user_id"] == person]
    assert [r["action"] for r in mine] == [
        "INVITE_ACCEPTED",
        "PASSWORD_RESET_REQUESTED",
        "PASSWORD_RESET_COMPLETED",
    ]
    assert all(r["actor_email"] == email for r in mine)
    assert json.loads(mine[0]["changes"]) == {"is_active": {"old": False, "new": True}}


def test_forgot_password_for_unknown_email_writes_nothing(
    client: TestClient, engine: Engine
) -> None:
    before = scalar(engine, "SELECT COUNT(*) FROM audit_log")

    assert client.post(FORGOT, json={"email": new_email()}).status_code == 200

    assert scalar(engine, "SELECT COUNT(*) FROM audit_log") == before


def test_login_success_and_failures_are_recorded(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    user = create_account(role="OPERATOR")
    inactive = create_account(role="OPERATOR", active=False, tenant_id=user.tenant_id)

    bad = client.post(LOGIN, json={"email": user.email, "password": "yanlış-parola-123"})
    gone = client.post(LOGIN, json={"email": inactive.email, "password": inactive.password})
    ok = client.post(LOGIN, json={"email": user.email, "password": user.password})

    assert (bad.status_code, gone.status_code, ok.status_code) == (401, 401, 200)
    # Yanıt kullanıcıya ayrıntı vermez; kayıt nedenini tutar (hata fırlasa da KALIR).
    entries = rows(engine, user.tenant_id)
    assert [(e["action"], e["actor_user_id"]) for e in entries] == [
        ("LOGIN_FAILED", user.user_id),
        ("LOGIN_FAILED", inactive.user_id),
        ("LOGIN_SUCCEEDED", user.user_id),
    ]
    assert json.loads(entries[0]["changes"])["reason"]["new"] == "wrong_password"
    assert json.loads(entries[1]["changes"])["reason"]["new"] == "inactive"


def test_login_with_unknown_email_is_not_written_to_the_database(
    client: TestClient, engine: Engine
) -> None:
    before = scalar(engine, "SELECT COUNT(*) FROM audit_log")

    response = client.post(LOGIN, json={"email": new_email(), "password": "herhangi-parola-1"})

    assert response.status_code == 401
    assert scalar(engine, "SELECT COUNT(*) FROM audit_log") == before


def test_two_step_login_records_mfa_failure_and_success(
    make_client: ClientFactory,
    create_account: AccountFactory,
    mailbox: MailBox,
    engine: Engine,
) -> None:
    client = make_client()
    user = create_account(role="ADMIN")
    step1 = client.post(LOGIN, json={"email": user.email, "password": user.password})
    ticket = step1.json()["data"]["challenge_token"]

    wrong = client.post(VERIFY, json={"challenge_token": ticket, "code": "000000"})
    right = client.post(VERIFY, json={"challenge_token": ticket, "code": mailbox.last_code()})

    assert (wrong.status_code, right.status_code) == (401, 200)
    assert actions(engine, user.tenant_id) == ["MFA_FAILED", "LOGIN_SUCCEEDED"]


# --------------------------------------------------------------------------- değişmezlik


def test_audit_rows_cannot_be_changed_or_deleted_even_by_the_owner(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    login_headers(client, admin)  # en az bir satır oluşsun
    entry = rows(engine, admin.tenant_id)[0]

    for statement in (
        "UPDATE audit_log SET action = N'SAHTE' WHERE id = :i",
        "DELETE FROM audit_log WHERE id = :i",
    ):
        with pytest.raises(DBAPIError, match="APPEND_ONLY"), engine.begin() as connection:
            connection.execute(text(statement), {"i": entry["id"]})

    assert rows(engine, admin.tenant_id, id=entry["id"])[0]["action"] == entry["action"]


def test_actor_snapshot_survives_a_later_email_change(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    invite(client, login_headers(client, admin), new_email())
    run_sql(engine, "UPDATE users SET email = :e WHERE id = :u", e=new_email(), u=admin.user_id)

    entry = rows(engine, admin.tenant_id, action="USER_INVITED")[0]

    assert entry["actor_email"] == admin.email  # o günkü adres, sonra değişse de


# --------------------------------------------------------------------------- GET /audit-log


def test_admin_reads_the_log_with_filters_and_paging(
    client: TestClient, create_account: AccountFactory
) -> None:
    admin = create_account(role="ADMIN")
    headers = login_headers(client, admin)
    for _ in range(3):
        invite(client, headers, new_email())

    everything = client.get(AUDIT, headers=headers)
    page = client.get(AUDIT, headers=headers, params={"page_size": 2, "page": 2})
    invited = client.get(AUDIT, headers=headers, params={"action": "USER_INVITED"})
    mine = client.get(AUDIT, headers=headers, params={"actor_user_id": admin.user_id})
    nobody = client.get(AUDIT, headers=headers, params={"actor_user_id": admin.user_id + 10**9})

    assert everything.status_code == 200
    meta = everything.json()["meta"]
    assert meta["total"] == 4 and meta["page"] == 1 and meta["page_size"] == 50
    data = everything.json()["data"]
    assert [e["action"] for e in data] == ["USER_INVITED"] * 3 + [
        "LOGIN_SUCCEEDED"
    ]  # yeniden eskiye
    assert page.json()["meta"]["page"] == 2 and len(page.json()["data"]) == 2
    assert invited.json()["meta"]["total"] == 3
    assert mine.json()["meta"]["total"] == 4
    assert nobody.json()["data"] == []
    assert data[0]["changes"]["role"]["new"] == "OPERATOR"
    assert data[0]["actor_email"] == admin.email


def test_log_is_limited_to_the_callers_company(
    client: TestClient, create_account: AccountFactory
) -> None:
    first, second = create_account(role="ADMIN"), create_account(role="ADMIN")
    invite(client, login_headers(client, first), new_email())
    headers = login_headers(client, second)

    entries = client.get(AUDIT, headers=headers).json()["data"]

    assert {e["actor_user_id"] for e in entries} == {second.user_id}


def test_log_paging_is_validated(client: TestClient, create_account: AccountFactory) -> None:
    headers = login_headers(client, create_account(role="ADMIN"))

    assert client.get(AUDIT, headers=headers, params={"page_size": 1000}).status_code == 422
    assert client.get(AUDIT, headers=headers, params={"page": 0}).status_code == 422


@pytest.mark.parametrize("role", ["OPERATOR", "FINANCE", "DISPATCHER", "VIEWER"])
def test_only_roles_with_audit_read_can_read_the_log(
    client: TestClient, create_account: AccountFactory, role: str
) -> None:
    headers = login_headers(client, create_account(role=role))

    assert client.get(AUDIT, headers=headers).status_code == 403


def test_log_requires_authentication(client: TestClient) -> None:
    assert client.get(AUDIT).status_code == 401
