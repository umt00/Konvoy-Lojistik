"""Oturum iptali ve sessiz yenileme (yönerge SES-01, SES-03, CON-02): GERÇEK SQL Server.

Kural: kullanıcının "kart sürümü" (`users.token_version`) artınca elindeki TÜM token'lar düşer.
Artıran olaylar: çıkış, parola sıfırlama, rol değişimi, pasife alma, yeniden aktifleştirme ve
komut satırından toplu iptal. Her olay burada GERÇEK istek dizisiyle sınanır (sayaç DB'ye elle
yazılarak değil).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.context import Role
from app.core.security import create_access_token, decode_access_token
from app.repositories.user_repository import UserRepository
from scripts import revoke_sessions
from tests.integration.api_helpers import FORGOT, LOGIN, ME, RESET, USERS, login_headers
from tests.integration.conftest import Account, MailBox
from tests.integration.sql_helpers import run_sql, scalar

AccountFactory = Callable[..., Account]
ClientFactory = Callable[..., TestClient]

REFRESH = "/api/v1/auth/refresh"
LOGOUT = "/api/v1/auth/logout"
NEW_PASSWORD = "yesil-cati-penceresi-71"


def version_of(engine: Engine, account: Account) -> int:
    sql = "SELECT token_version FROM users WHERE id = :id"
    return int(str(scalar(engine, sql, id=account.user_id)))


def set_version(engine: Engine, account: Account, value: int) -> None:
    """Başlangıç sürümünü sıfırdan farklı yapar: "= 1" ile "+= 1" ayırt edilebilsin (TEST-04)."""
    run_sql(
        engine, "UPDATE users SET token_version = :v WHERE id = :id", v=value, id=account.user_id
    )


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def token_of(headers: dict[str, str]) -> str:
    return headers["Authorization"].removeprefix("Bearer ")


def audit_actions(engine: Engine, account: Account) -> list[str]:
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT action FROM audit_log WHERE tenant_id = :t ORDER BY id"),
            {"t": account.tenant_id},
        )
        return [row[0] for row in rows]


# --------------------------------------------------------------------------- çıkış


def test_logout_revokes_every_open_session_of_the_user(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    account = create_account(role="OPERATOR")
    set_version(engine, account, 5)
    phone = login_headers(client, account)
    laptop = login_headers(client, account)
    assert client.get(ME, headers=phone).status_code == 200
    assert client.get(ME, headers=laptop).status_code == 200

    response = client.post(LOGOUT, headers=phone)

    assert response.status_code == 200
    assert response.json()["data"] == {"message": "Çıkış yapıldı."}
    assert version_of(engine, account) == 6  # SQL içinde +1 (5 -> 6), "= 1" değil
    for headers in (phone, laptop):
        rejected = client.get(ME, headers=headers)
        assert rejected.status_code == 401
        assert rejected.json()["error"]["code"] == "UNAUTHORIZED"
    assert "LOGOUT" in audit_actions(engine, account)
    # Yeniden giriş çalışır ve yeni token geçerlidir.
    assert client.get(ME, headers=login_headers(client, account)).status_code == 200


def test_logout_does_not_touch_other_users(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    leaver = create_account(role="OPERATOR")
    colleague = create_account(role="VIEWER", tenant_id=leaver.tenant_id)
    colleague_headers = login_headers(client, colleague)

    assert client.post(LOGOUT, headers=login_headers(client, leaver)).status_code == 200

    assert client.get(ME, headers=colleague_headers).status_code == 200
    assert version_of(engine, colleague) == 0


def test_logout_requires_a_valid_session(client: TestClient) -> None:
    response = client.post(LOGOUT)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


# --------------------------------------------------------------------------- kimlik değişimi


def test_password_reset_revokes_sessions_opened_with_the_old_password(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    plain = make_client(mfa_enabled=False)
    account = create_account(role="OPERATOR")
    stolen = login_headers(plain, account)  # parolayı çalan kişinin oturumu

    plain.post(FORGOT, json={"email": account.email})
    _, link_token = mailbox.last_link()
    assert (
        plain.post(RESET, json={"token": link_token, "password": NEW_PASSWORD}).status_code == 200
    )

    assert plain.get(ME, headers=stolen).status_code == 401
    fresh = plain.post(LOGIN, json={"email": account.email, "password": NEW_PASSWORD})
    assert plain.get(ME, headers=bearer(fresh.json()["data"]["access_token"])).status_code == 200


def test_role_change_revokes_sessions_even_if_changed_back(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    """Rol değişip ESKİ role geri dönse bile eski token canlanmaz (rol karşılaştırması yetmez)."""
    admin = create_account(role="ADMIN")
    worker = create_account(role="OPERATOR", tenant_id=admin.tenant_id)
    admin_headers = login_headers(client, admin)
    worker_headers = login_headers(client, worker)

    for role in ("VIEWER", "OPERATOR"):
        changed = client.patch(
            f"{USERS}/{worker.user_id}/role", headers=admin_headers, json={"role": role}
        )
        assert changed.status_code == 200, changed.text

    assert client.get(ME, headers=worker_headers).status_code == 401
    assert version_of(engine, worker) == 2


def test_reactivation_does_not_revive_tokens_from_before_deactivation(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    worker = create_account(role="OPERATOR", tenant_id=admin.tenant_id)
    admin_headers = login_headers(client, admin)
    worker_headers = login_headers(client, worker)

    assert (
        client.post(f"{USERS}/{worker.user_id}/deactivate", headers=admin_headers).status_code
        == 200
    )
    assert (
        client.post(f"{USERS}/{worker.user_id}/activate", headers=admin_headers).status_code == 200
    )

    assert client.get(ME, headers=worker_headers).status_code == 401
    assert version_of(engine, worker) == 2


def test_token_with_a_stale_version_is_rejected(
    client: TestClient, create_account: AccountFactory, engine: Engine, settings: Settings
) -> None:
    account = create_account(role="OPERATOR")
    set_version(engine, account, 3)

    def token(version: int) -> str:
        value, _ = create_access_token(
            user_id=account.user_id,
            tenant_id=account.tenant_id,
            role=Role(account.role),
            amr=("pwd",),
            token_version=version,
            secret=settings.jwt_secret.get_secret_value(),
            expires_minutes=60,
        )
        return value

    assert client.get(ME, headers=bearer(token(3))).status_code == 200  # kontrol grubu
    for wrong in (2, 4):  # eski de, "ileriden" uydurma da reddedilir
        assert client.get(ME, headers=bearer(token(wrong))).status_code == 401


# --------------------------------------------------------------------------- sessiz yenileme


def test_refresh_returns_a_new_token_with_the_same_session_start(
    client: TestClient, create_account: AccountFactory, settings: Settings
) -> None:
    account = create_account(role="OPERATOR")
    started = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=3)
    old, _ = create_access_token(
        user_id=account.user_id,
        tenant_id=account.tenant_id,
        role=Role(account.role),
        amr=("pwd", "otp"),
        token_version=0,
        secret=settings.jwt_secret.get_secret_value(),
        expires_minutes=60,
        session_started_at=started,
    )

    response = client.post(REFRESH, headers=bearer(old))

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    new_claims = decode_access_token(
        data["access_token"], secret=settings.jwt_secret.get_secret_value()
    )
    assert new_claims.session_started_at == started
    assert new_claims.amr == ("pwd", "otp")
    assert new_claims.token_version == 0
    assert data["user"]["id"] == account.user_id
    assert 0 < data["expires_in"] <= settings.jwt_expire_minutes * 60
    assert client.get(ME, headers=bearer(data["access_token"])).status_code == 200


def test_refresh_cannot_extend_a_session_past_its_absolute_limit(
    client: TestClient, create_account: AccountFactory, settings: Settings
) -> None:
    account = create_account(role="OPERATOR")
    now = datetime.now(UTC)
    limit = timedelta(hours=settings.session_max_hours)

    def token_started(ago: timedelta) -> str:
        value, _ = create_access_token(
            user_id=account.user_id,
            tenant_id=account.tenant_id,
            role=Role(account.role),
            amr=("pwd",),
            token_version=0,
            secret=settings.jwt_secret.get_secret_value(),
            expires_minutes=60,  # token kendisi hâlâ geçerli
            session_started_at=now - ago,
            now=now,
        )
        return value

    over = client.post(REFRESH, headers=bearer(token_started(limit + timedelta(minutes=1))))
    assert over.status_code == 401
    assert over.json()["error"]["code"] == "UNAUTHORIZED"

    near = client.post(REFRESH, headers=bearer(token_started(limit - timedelta(minutes=5))))
    assert near.status_code == 200
    # Yeni token oturumun bittiği anı geçmez: en çok ~5 dakika.
    assert near.json()["data"]["expires_in"] <= 5 * 60


def test_refresh_is_refused_after_logout_and_for_expired_or_missing_tokens(
    client: TestClient, create_account: AccountFactory, settings: Settings
) -> None:
    account = create_account(role="OPERATOR")
    headers = login_headers(client, account)
    assert client.post(LOGOUT, headers=headers).status_code == 200
    assert client.post(REFRESH, headers=headers).status_code == 401

    expired, _ = create_access_token(
        user_id=account.user_id,
        tenant_id=account.tenant_id,
        role=Role(account.role),
        amr=("pwd",),
        token_version=1,
        secret=settings.jwt_secret.get_secret_value(),
        expires_minutes=5,
        now=datetime.now(UTC) - timedelta(hours=1),
    )
    assert client.post(REFRESH, headers=bearer(expired)).status_code == 401
    assert client.post(REFRESH).status_code == 401


def test_refresh_requires_the_second_factor_when_mfa_is_on(
    make_client: ClientFactory, create_account: AccountFactory, settings: Settings
) -> None:
    """Yenileme, MFA atlanmış (yalnız parola) token'ı "terfi" ettiremez."""
    secure = make_client()
    account = create_account(role="OPERATOR")
    password_only, _ = create_access_token(
        user_id=account.user_id,
        tenant_id=account.tenant_id,
        role=Role(account.role),
        amr=("pwd",),
        token_version=0,
        secret=settings.jwt_secret.get_secret_value(),
        expires_minutes=60,
    )
    assert secure.post(REFRESH, headers=bearer(password_only)).status_code == 401


# --------------------------------------------------------------------------- eşzamanlılık


def test_concurrent_revocations_are_not_lost(
    create_account: AccountFactory, engine: Engine
) -> None:
    """İki eşzamanlı iptal iki artış yapar (CON-02). Python'da oku-artır-yaz biri yutardı."""
    account = create_account(role="OPERATOR")
    set_version(engine, account, 7)
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def revoke() -> None:
        try:
            with Session(engine) as session, session.begin():
                barrier.wait(timeout=10)
                assert UserRepository(session, account.tenant_id).revoke_sessions(account.user_id)
        except BaseException as exc:  # thread hatası testte görünsün
            errors.append(exc)

    threads = [threading.Thread(target=revoke) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not errors
    assert version_of(engine, account) == 9


def test_revoke_in_another_tenant_finds_nobody(
    create_account: AccountFactory, engine: Engine
) -> None:
    """Tenant'a kilitli: başka şirketin repository'si bu kullanıcının sürümünü artıramaz."""
    victim = create_account(role="OPERATOR")
    other = create_account(role="ADMIN")
    with Session(engine) as session, session.begin():
        assert UserRepository(session, other.tenant_id).revoke_sessions(victim.user_id) is False
    assert version_of(engine, victim) == 0


# --------------------------------------------------------------------------- komut satırı


def test_revoke_script_for_one_tenant_leaves_other_tenants_alone(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    first = create_account(role="ADMIN")
    second = create_account(role="OPERATOR", tenant_id=first.tenant_id)
    outsider = create_account(role="ADMIN")
    first_headers = login_headers(client, first)
    outsider_headers = login_headers(client, outsider)
    code = str(scalar(engine, "SELECT code FROM tenants WHERE id = :t", t=first.tenant_id))

    output = revoke_sessions.apply(revoke_sessions.parse_args(["--code", code]))

    assert f"{code}: 2 kullanıcının oturumu düşürüldü." in output
    assert client.get(ME, headers=first_headers).status_code == 401
    assert version_of(engine, second) == 1
    assert client.get(ME, headers=outsider_headers).status_code == 200
    assert "SESSIONS_REVOKED" in audit_actions(engine, first)
    assert "SESSIONS_REVOKED" not in audit_actions(engine, outsider)


def test_revoke_script_for_one_user(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    target = create_account(role="OPERATOR")
    colleague = create_account(role="VIEWER", tenant_id=target.tenant_id)
    target_headers = login_headers(client, target)

    revoke_sessions.apply(revoke_sessions.parse_args(["--email", target.email.upper()]))

    assert client.get(ME, headers=target_headers).status_code == 401
    assert version_of(engine, colleague) == 0


def test_revoke_script_needs_confirmation_for_everyone() -> None:
    with pytest.raises(SystemExit, match="--yes"):
        revoke_sessions.parse_args(["--all-tenants"])
    with pytest.raises(SystemExit):
        revoke_sessions.parse_args([])  # kapsam zorunlu
