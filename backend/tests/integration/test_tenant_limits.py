"""Paket sınırları (015): azami kullanıcı, azami yönetici, firma bazında AI. Gerçek SQL Server.

Sözleşmede konuşulan sayılar firma kaydında durur; şirket yöneticisi bunları DEĞİŞTİREMEZ, biz
komut satırından değiştiririz. "Koltuk" = aktif kullanıcı + daveti bekleyen kullanıcı.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.context import RequestContext, Role
from app.core.errors import AppError, ErrorCode
from app.services.ai_service import AiService
from scripts import provision_tenant, set_tenant_limits
from tests.integration.api_helpers import (
    ACCEPT,
    LOGIN,
    ME,
    USERS,
    invite,
    login_headers,
    new_email,
)
from tests.integration.conftest import Account, MailBox
from tests.integration.sql_helpers import purge_audit_log, run_sql, scalar

AccountFactory = Callable[..., Account]
ClientFactory = Callable[..., TestClient]
TENANT = "/api/v1/tenant"
PASSWORD = "Sağlam-Parola-2026!"


@pytest.fixture
def client(make_client: ClientFactory) -> TestClient:
    return make_client(mfa_enabled=False)


def limit(engine: Engine, tenant_id: int, *, users: int | None = None, admins: int | None = None,
          ai: bool = True) -> None:  # fmt: skip
    run_sql(
        engine,
        "UPDATE tenants SET max_users = :u, max_admins = :a, ai_enabled = :ai WHERE id = :t",
        u=users, a=admins, ai=ai, t=tenant_id,
    )  # fmt: skip


def error_code(response: Any) -> str:
    return str(response.json()["error"]["code"])


def seats(engine: Engine, tenant_id: int) -> int:
    return int(str(scalar(engine, "SELECT COUNT(*) FROM users WHERE tenant_id = :t", t=tenant_id)))


def user_id_of(client: TestClient, headers: dict[str, str], email: str) -> int:
    rows = client.get(USERS, headers=headers).json()["data"]
    return int(next(r["id"] for r in rows if r["email"] == email))


# ------------------------------------------------------------------------------ azami kullanıcı


def test_default_is_unlimited_and_profile_shows_it(
    client: TestClient, create_account: AccountFactory
) -> None:
    admin = create_account(role="ADMIN")
    headers = login_headers(client, admin)
    for _ in range(4):
        assert invite(client, headers, new_email()).status_code == 201
    limits = client.get(TENANT, headers=headers).json()["data"]["limits"]
    assert limits == {
        "max_users": None, "max_admins": None, "used_users": 5,
        "used_admins": 1, "ai_enabled": True,
    }  # fmt: skip


def test_invite_beyond_max_users_is_refused_and_writes_nothing(
    client: TestClient, create_account: AccountFactory, engine: Engine, mailbox: MailBox
) -> None:
    admin = create_account(role="ADMIN")
    limit(engine, admin.tenant_id, users=3)
    headers = login_headers(client, admin)
    assert invite(client, headers, new_email()).status_code == 201
    assert invite(client, headers, new_email()).status_code == 201
    mails_before = len(mailbox.mails)

    refused = invite(client, headers, new_email())

    assert refused.status_code == 409
    assert error_code(refused) == "USER_LIMIT_REACHED"
    assert "(3)" in refused.json()["error"]["message"]
    assert seats(engine, admin.tenant_id) == 3  # kullanıcı oluşmadı
    assert len(mailbox.mails) == mails_before  # e-posta gitmedi
    assert scalar(
        engine, "SELECT COUNT(*) FROM account_tokens WHERE tenant_id = :t", t=admin.tenant_id
    ) == 2  # fmt: skip


def test_a_pending_invite_holds_a_seat_and_revoking_it_frees_the_seat(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    limit(engine, admin.tenant_id, users=2)
    headers = login_headers(client, admin)
    first = new_email()
    assert invite(client, headers, first).status_code == 201
    assert error_code(invite(client, headers, new_email())) == "USER_LIMIT_REACHED"

    # "Pasifleştir", bekleyen daveti iptal eder: koltuk boşalır.
    uid = user_id_of(client, headers, first)
    assert client.post(f"{USERS}/{uid}/deactivate", headers=headers).status_code == 200
    assert invite(client, headers, new_email()).status_code == 201


def test_deactivating_an_active_user_frees_a_seat_and_reactivating_needs_one(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    staff = create_account(role="OPERATOR", tenant_id=admin.tenant_id)
    limit(engine, admin.tenant_id, users=2)
    headers = login_headers(client, admin)

    assert client.post(f"{USERS}/{staff.user_id}/deactivate", headers=headers).status_code == 200
    replacement = new_email()
    assert invite(client, headers, replacement).status_code == 201  # boşalan koltuk doldu

    reactivate = client.post(f"{USERS}/{staff.user_id}/activate", headers=headers)
    assert reactivate.status_code == 409 and error_code(reactivate) == "USER_LIMIT_REACHED"
    assert scalar(engine, "SELECT is_active FROM users WHERE id = :u", u=staff.user_id) in (
        0,
        False,
    )


def test_a_pending_invite_can_still_be_accepted_when_the_company_is_full(
    client: TestClient, create_account: AccountFactory, engine: Engine, mailbox: MailBox
) -> None:
    admin = create_account(role="ADMIN")
    limit(engine, admin.tenant_id, users=2)
    headers = login_headers(client, admin)
    email = new_email()
    invite(client, headers, email)
    token = mailbox.mails[-1].body.split("#invite=", 1)[1].split()[0]

    # Koltuk davet anında AYRILDI; kabul ek koltuk istemez (sınır dolu olsa da).
    assert client.post(ACCEPT, json={"token": token, "password": PASSWORD}).status_code == 200
    assert scalar(engine, "SELECT is_active FROM users WHERE email = :e", e=email) in (1, True)


def test_resending_an_invite_is_not_blocked_by_the_limit(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    limit(engine, admin.tenant_id, users=2)
    headers = login_headers(client, admin)
    email = new_email()
    invite(client, headers, email)
    uid = user_id_of(client, headers, email)
    # Aynı koltuk için yeni bağlantı (bekleme süresi dışında) sınırdan etkilenmez.
    response = client.post(f"{USERS}/{uid}/resend-invite", headers=headers)
    assert response.status_code == 200, response.text


def test_limit_of_one_company_does_not_affect_another(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    full = create_account(role="ADMIN")
    other = create_account(role="ADMIN")
    limit(engine, full.tenant_id, users=1)
    assert (
        error_code(invite(client, login_headers(client, full), new_email())) == "USER_LIMIT_REACHED"
    )
    assert invite(client, login_headers(client, other), new_email()).status_code == 201


def test_parallel_invites_cannot_exceed_the_limit(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    limit(engine, admin.tenant_id, users=3)  # yönetici + 2 boş koltuk
    headers = login_headers(client, admin)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: invite(client, headers, new_email()), range(6)))

    statuses = sorted(r.status_code for r in results)
    assert statuses.count(201) == 2 and statuses.count(409) == 4, statuses
    assert seats(engine, admin.tenant_id) == 3


# ------------------------------------------------------------------------------ azami yönetici


def test_invite_beyond_max_admins_is_refused_but_other_roles_still_fit(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    limit(engine, admin.tenant_id, users=10, admins=2)
    headers = login_headers(client, admin)
    assert invite(client, headers, new_email(), "ADMIN").status_code == 201  # 2. yönetici

    refused = invite(client, headers, new_email(), "ADMIN")
    assert refused.status_code == 409 and error_code(refused) == "ADMIN_LIMIT_REACHED"
    assert invite(client, headers, new_email(), "OPERATOR").status_code == 201


def test_promoting_to_admin_respects_the_admin_limit(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    staff = create_account(role="OPERATOR", tenant_id=admin.tenant_id)
    limit(engine, admin.tenant_id, users=5, admins=1)
    headers = login_headers(client, admin)

    refused = client.patch(f"{USERS}/{staff.user_id}/role", json={"role": "ADMIN"}, headers=headers)
    assert refused.status_code == 409 and error_code(refused) == "ADMIN_LIMIT_REACHED"
    assert scalar(engine, "SELECT role FROM users WHERE id = :u", u=staff.user_id) == "OPERATOR"

    limit(engine, admin.tenant_id, users=5, admins=2)  # sınır yükseltildi
    ok = client.patch(f"{USERS}/{staff.user_id}/role", json={"role": "ADMIN"}, headers=headers)
    assert ok.status_code == 200


def test_promoting_a_pending_invite_to_admin_respects_the_admin_limit(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    limit(engine, admin.tenant_id, users=5, admins=1)
    headers = login_headers(client, admin)
    email = new_email()
    assert invite(client, headers, email, "OPERATOR").status_code == 201  # davet bekliyor

    uid = user_id_of(client, headers, email)
    refused = client.patch(f"{USERS}/{uid}/role", json={"role": "ADMIN"}, headers=headers)
    assert refused.status_code == 409 and error_code(refused) == "ADMIN_LIMIT_REACHED"


def test_changing_between_non_admin_roles_is_never_limited(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    staff = create_account(role="OPERATOR", tenant_id=admin.tenant_id)
    limit(engine, admin.tenant_id, users=2, admins=1)  # dolu
    headers = login_headers(client, admin)
    ok = client.patch(f"{USERS}/{staff.user_id}/role", json={"role": "FINANCE"}, headers=headers)
    assert ok.status_code == 200


def test_reactivating_an_admin_respects_the_admin_limit(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    second = create_account(role="ADMIN", tenant_id=admin.tenant_id)
    headers = login_headers(client, admin)
    assert client.post(f"{USERS}/{second.user_id}/deactivate", headers=headers).status_code == 200
    limit(engine, admin.tenant_id, users=5, admins=1)
    assert invite(client, headers, new_email(), "OPERATOR").status_code == 201

    refused = client.post(f"{USERS}/{second.user_id}/activate", headers=headers)
    assert refused.status_code == 409 and error_code(refused) == "ADMIN_LIMIT_REACHED"


# ------------------------------------------------------------------------------ profil ve yetki


def test_admin_sees_usage_but_cannot_change_limits(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    limit(engine, admin.tenant_id, users=5, admins=2)
    headers = login_headers(client, admin)
    invite(client, headers, new_email())

    limits = client.get(TENANT, headers=headers).json()["data"]["limits"]
    assert (limits["max_users"], limits["max_admins"], limits["used_users"]) == (5, 2, 2)

    for field in ("max_users", "max_admins", "ai_enabled"):
        response = client.patch(TENANT, json={field: 999}, headers=headers)
        assert response.status_code == 422, field  # extra="forbid"
    assert scalar(engine, "SELECT max_users FROM tenants WHERE id = :t", t=admin.tenant_id) == 5


def test_database_rejects_inconsistent_limits(
    create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    for users, admins in ((0, None), (None, 0), (2, 3), (-1, None)):
        with pytest.raises(DBAPIError):
            limit(engine, admin.tenant_id, users=users, admins=admins)


# ------------------------------------------------------------------------------ AI (firma bazında)


def test_ai_can_be_switched_off_for_one_company_only(
    create_account: AccountFactory, engine: Engine
) -> None:
    on = create_account(role="OPERATOR")
    off = create_account(role="OPERATOR")
    limit(engine, off.tenant_id, ai=False)

    def ctx(account: Account) -> RequestContext:
        return RequestContext(account.user_id, account.tenant_id, Role.OPERATOR, account.email)

    # Her şirket kendi Session'ında: bir Session tek şirkete bağlanır (RLS, tenant_scope).
    with Session(engine) as session:
        assert AiService(session, enabled=True, llm=None).status(ctx(on)).enabled is True
    with Session(engine) as session:
        service = AiService(session, enabled=True, llm=None)
        assert service.status(ctx(off)).enabled is False
        with pytest.raises(AppError) as caught:
            service.parse_dispatch(ctx(off), "34 ABC 123 ile 26 ton çimento")
        assert caught.value.code == ErrorCode.NOT_FOUND
    with Session(engine) as session:
        # Sunucu düğmesi kapalıysa firma ayarı ne olursa olsun kapalı.
        assert AiService(session, enabled=False, llm=None).status(ctx(on)).enabled is False


# ------------------------------------------------------------------------------ komut satırı


@pytest.fixture
def code(engine: Engine) -> Iterator[str]:
    value = f"LM{uuid.uuid4().hex[:8]}"
    yield value
    with engine.begin() as connection:
        params = {"c": value}
        sub = "SELECT id FROM tenants WHERE code = :c"
        purge_audit_log(connection, f"tenant_id IN ({sub})", **params)
        connection.execute(text(f"DELETE FROM account_tokens WHERE tenant_id IN ({sub})"), params)
        connection.execute(text(f"DELETE FROM users WHERE tenant_id IN ({sub})"), params)
        connection.execute(text("DELETE FROM tenants WHERE code = :c"), params)


def provision_args(code: str, *invites: str, extra: list[str] | None = None) -> list[str]:
    args = [
        "--code", code, "--title", "Limit Nakliyat A.Ş.", "--tax-office", "Test VD",
        "--tax-number", "1234567890", "--address", "Test adresi",
    ]  # fmt: skip
    for item in invites:
        args += ["--invite", item]
    return args + (extra or [])


def row(engine: Engine, code: str) -> Any:
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT max_users, max_admins, ai_enabled FROM tenants WHERE code = :c"),
            {"c": code},
        ).one_or_none()


def test_provision_sets_the_package_and_enforces_it_on_the_first_team(
    code: str, engine: Engine, mailbox: MailBox
) -> None:
    boss = new_email()
    provision_tenant.main(
        provision_args(
            code, f"{boss}:ADMIN", extra=["--max-users", "3", "--max-admins", "1", "--no-ai"]
        ),
        send=mailbox.send,
    )
    assert tuple(row(engine, code)) == (3, 1, False)


def test_provision_with_a_team_larger_than_the_package_writes_nothing(
    code: str, engine: Engine, mailbox: MailBox
) -> None:
    with pytest.raises(SystemExit) as caught:
        provision_tenant.main(
            provision_args(
                code, f"{new_email()}:ADMIN", f"{new_email()}:OPERATOR", extra=["--max-users", "1"]
            ),
            send=mailbox.send,
        )
    assert "Hiçbir şey yazılmadı" in str(caught.value)
    assert row(engine, code) is None and mailbox.mails == []


def test_provision_with_two_admins_over_the_admin_limit_writes_nothing(
    code: str, engine: Engine, mailbox: MailBox
) -> None:
    with pytest.raises(SystemExit):
        provision_tenant.main(
            provision_args(
                code, f"{new_email()}:ADMIN", f"{new_email()}:ADMIN", extra=["--max-admins", "1"]
            ),
            send=mailbox.send,
        )
    assert row(engine, code) is None


def test_provision_refuses_inconsistent_or_late_limits(
    code: str, engine: Engine, mailbox: MailBox
) -> None:
    for extra in (["--max-users", "0"], ["--max-admins", "3", "--max-users", "2"]):
        with pytest.raises(SystemExit):
            provision_tenant.main(provision_args(code, f"{new_email()}:ADMIN", extra=extra))
    provision_tenant.main(provision_args(code, f"{new_email()}:ADMIN"), send=mailbox.send)
    # Şirket artık var: sınır bu araçla değişmez (yanlışlıkla ezilmesin).
    with pytest.raises(SystemExit) as caught:
        provision_tenant.main(
            provision_args(code, f"{new_email()}:OPERATOR", extra=["--max-users", "2"]),
            send=mailbox.send,
        )
    assert "set_tenant_limits" in str(caught.value)
    assert tuple(row(engine, code)) == (None, None, True)


def test_set_tenant_limits_changes_audits_and_protects_current_usage(
    code: str, engine: Engine, mailbox: MailBox, capsys: pytest.CaptureFixture[str]
) -> None:
    provision_tenant.main(
        provision_args(code, f"{new_email()}:ADMIN", f"{new_email()}:OPERATOR"), send=mailbox.send
    )
    run = set_tenant_limits.main

    assert run(["--code", code, "--max-users", "5", "--max-admins", "2", "--ai", "off"]) == 0
    assert tuple(row(engine, code)) == (5, 2, False)
    audit = scalar(
        engine,
        "SELECT COUNT(*) FROM audit_log WHERE action = N'TENANT_LIMITS_CHANGED' "
        "AND actor_user_id IS NULL AND tenant_id = (SELECT id FROM tenants WHERE code = :c)",
        c=code,
    )
    assert audit == 1

    # Kullanımın (2 koltuk, 1 yönetici) altına inilemez; hiçbir şey değişmez.
    with pytest.raises(SystemExit) as caught:
        run(["--code", code, "--max-users", "1", "--max-admins", "1"])
    assert "Hiçbir şey yazılmadı" in str(caught.value)
    with pytest.raises(SystemExit):
        run(["--code", code, "--max-users", "0"])  # 0 sessizce yok sayılmaz
    assert tuple(row(engine, code)) == (5, 2, False)

    # Yalnızca AI değişir; sayılar korunur. Sonra sınırsız yapılır.
    assert run(["--code", code, "--ai", "on"]) == 0
    assert tuple(row(engine, code)) == (5, 2, True)
    assert run(["--code", code, "--unlimited-users", "--unlimited-admins"]) == 0
    assert tuple(row(engine, code)) == (None, None, True)
    capsys.readouterr()
    assert run(["--code", code, "--show"]) == 0
    assert "kullanıcı 2/sınırsız, yönetici 1/sınırsız, AI açık" in capsys.readouterr().out
    # Değişiklik yoksa denetim kaydı da yok.
    run(["--code", code, "--ai", "on"])
    assert scalar(
        engine,
        "SELECT COUNT(*) FROM audit_log WHERE action = N'TENANT_LIMITS_CHANGED' "
        "AND tenant_id = (SELECT id FROM tenants WHERE code = :c)",
        c=code,
    ) == 3  # fmt: skip


def test_set_tenant_limits_argument_errors(code: str) -> None:
    for argv in (
        ["--code", code],  # hiçbir şey belirtilmedi
        ["--code", code, "--max-users", "3", "--unlimited-users"],
        ["--code", code, "--max-admins", "3", "--max-users", "2"],
        ["--code", "YOK-" + code, "--ai", "off"],  # olmayan şirket
    ):
        with pytest.raises(SystemExit):
            set_tenant_limits.main(argv)


def test_deactivating_a_company_locks_everyone_out_at_once_and_activating_restores_login(
    client: TestClient,
    create_account: Callable[..., Account],
    engine: Engine,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Olay müdahale planı §2: tek komutla şirketi kapat; açık oturumlar ANINDA düşer."""
    admin = create_account(role="ADMIN")
    other = create_account(role="ADMIN")  # başka şirket: etkilenmemeli
    code = str(scalar(engine, "SELECT code FROM tenants WHERE id = :t", t=admin.tenant_id))
    headers = login_headers(client, admin)
    other_headers = login_headers(client, other)
    assert client.get(ME, headers=headers).status_code == 200

    assert set_tenant_limits.main(["--code", code, "--deactivate"]) == 0
    assert "KAPATILDI; 1 kullanıcının oturumu düşürüldü" in capsys.readouterr().out
    assert client.get(ME, headers=headers).status_code == 401  # açık oturum hemen düştü
    login = client.post(LOGIN, json={"email": admin.email, "password": admin.password})
    assert login.status_code == 401  # yeni giriş de yok
    assert client.get(ME, headers=other_headers).status_code == 200  # diğer şirket çalışıyor
    assert scalar(
        engine,
        "SELECT COUNT(*) FROM audit_log WHERE action = N'TENANT_DEACTIVATED' "
        "AND actor_user_id IS NULL AND tenant_id = :t AND changes LIKE N'%sessions_revoked%'",
        t=admin.tenant_id,
    ) == 1  # fmt: skip

    assert set_tenant_limits.main(["--code", code, "--show"]) == 0
    assert "KAPALI (giriş yok)" in capsys.readouterr().out
    assert set_tenant_limits.main(["--code", code, "--deactivate"]) == 0
    assert "zaten kapalı" in capsys.readouterr().out

    assert set_tenant_limits.main(["--code", code, "--activate"]) == 0
    assert "yeniden AÇILDI" in capsys.readouterr().out
    assert client.get(ME, headers=headers).status_code == 401  # eski token geri gelmez
    assert client.get(ME, headers=login_headers(client, admin)).status_code == 200
    assert scalar(
        engine,
        "SELECT COUNT(*) FROM audit_log WHERE action = N'TENANT_ACTIVATED' AND tenant_id = :t",
        t=admin.tenant_id,
    ) == 1  # fmt: skip


def test_company_status_flags_are_given_alone(code: str) -> None:
    for argv in (
        ["--code", code, "--deactivate", "--activate"],
        ["--code", code, "--deactivate", "--max-users", "3"],
        ["--code", code, "--activate", "--show"],
    ):
        with pytest.raises(SystemExit):
            set_tenant_limits.main(argv)
