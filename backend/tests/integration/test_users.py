"""Kullanıcı yönetimi (davet, liste, yeniden gönder, pasifleştirme): gerçek SQL Server.

Her test kendi şirketini açar (conftest.py `create_account`); gerçek posta gitmez (MailBox).
Bu dosyada 2 adımlı doğrulama KAPALI (giriş tek adım); davet sonrası tam akış
test_account_flows.py'de.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.integration.api_helpers import ACCEPT, LOGIN, ME, USERS, invite, login_headers, new_email
from tests.integration.conftest import Account, MailBox
from tests.integration.sql_helpers import age_account_tokens, expire_account_tokens, scalar

AccountFactory = Callable[..., Account]
ClientFactory = Callable[..., TestClient]


@pytest.fixture
def client(make_client: ClientFactory) -> TestClient:  # type: ignore[override]
    return make_client(mfa_enabled=False)


def status_of(client: TestClient, headers: dict[str, str], email: str) -> str:
    rows = client.get(USERS, headers=headers).json()["data"]
    return next(row["status"] for row in rows if row["email"] == email)


# --------------------------------------------------------------------------- davet


def test_invite_creates_an_inactive_user_and_mails_a_link(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    email = new_email()

    response = invite(client, login_headers(client, admin), email, "FINANCE")

    assert response.status_code == 201
    data = response.json()["data"]
    assert data["sent"] is True
    assert data["user"]["email"] == email
    assert data["user"]["role"] == "FINANCE"
    assert data["user"]["status"] == "invited"
    # Davet e-postası kişiye gitti ve bağlantıyı # parçasında taşıyor (sunucu günlüğüne düşmez).
    assert len(mailbox.mails) == 1 and mailbox.mails[0].to == email
    kind, token = mailbox.last_link()
    assert kind == "invite"
    assert "/#invite=" in mailbox.mails[0].body
    # Anahtar yanıtta YOK; veritabanında yalnızca özeti var; kullanıcı pasif ve parolası
    # kullanılamaz.
    assert token not in response.text
    stored = scalar(
        engine, "SELECT token_hash FROM account_tokens WHERE user_id = :u", u=data["user"]["id"]
    )
    assert isinstance(stored, str) and len(stored.strip()) == 64 and token not in stored
    active = scalar(engine, "SELECT is_active FROM users WHERE id = :u", u=data["user"]["id"])
    assert active in (0, False)
    created_by = scalar(
        engine, "SELECT created_by FROM account_tokens WHERE user_id = :u", u=data["user"]["id"]
    )
    assert created_by == admin.user_id


def test_invited_person_cannot_log_in_before_setting_a_password(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox
) -> None:
    admin = create_account(role="ADMIN")
    email = new_email()
    invite(client, login_headers(client, admin), email)
    del mailbox
    response = client.post(LOGIN, json={"email": email, "password": "herhangi-bir-parola-1"})
    assert response.status_code == 401
    assert response.json()["error"]["message"] == "E-posta veya parola hatalı."


@pytest.mark.parametrize("role", ["OPERATOR", "FINANCE", "DISPATCHER", "VIEWER"])
def test_only_admins_can_manage_users(
    client: TestClient, create_account: AccountFactory, role: str
) -> None:
    staff = create_account(role=role)
    headers = login_headers(client, staff)

    assert invite(client, headers, new_email()).status_code == 403
    assert client.get(USERS, headers=headers).status_code == 403
    assert client.post(f"{USERS}/1/resend-invite", headers=headers).status_code == 403
    assert client.post(f"{USERS}/1/deactivate", headers=headers).status_code == 403
    assert client.post(f"{USERS}/1/activate", headers=headers).status_code == 403
    change = client.patch(f"{USERS}/1/role", headers=headers, json={"role": "VIEWER"})
    assert change.status_code == 403


def test_user_management_requires_authentication(client: TestClient) -> None:
    assert client.get(USERS).status_code == 401
    assert (
        client.post(USERS, json={"email": "a@b.com", "full_name": "A", "role": "ADMIN"}).status_code
        == 401
    )


def test_taken_emails_get_the_same_generic_error_for_every_tenant(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox
) -> None:
    admin = create_account(role="ADMIN")
    colleague = create_account(role="OPERATOR", tenant_id=admin.tenant_id)
    other_company = create_account(role="ADMIN")
    headers = login_headers(client, admin)

    same_tenant = invite(client, headers, colleague.email)
    other_tenant = invite(client, headers, other_company.email)

    assert same_tenant.status_code == other_tenant.status_code == 422
    assert same_tenant.json()["error"] == other_tenant.json()["error"]  # hangisi olduğu belli olmaz
    assert same_tenant.json()["error"]["message"] == "Bu e-posta adresi kullanılamıyor."
    assert mailbox.mails == []


def test_inviting_the_same_address_twice_is_refused(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox
) -> None:
    headers = login_headers(client, create_account(role="ADMIN"))
    email = new_email()
    assert invite(client, headers, email).status_code == 201
    assert invite(client, headers, email.upper()).status_code == 422  # büyük/küçük harf fark etmez
    assert len(mailbox.mails) == 1


def test_invalid_invite_input_is_rejected(
    client: TestClient, create_account: AccountFactory
) -> None:
    headers = login_headers(client, create_account(role="ADMIN"))
    for body in (
        {"email": "eposta-degil", "full_name": "A", "role": "ADMIN"},
        {"email": new_email(), "full_name": "   ", "role": "ADMIN"},
        {"email": new_email(), "full_name": "A", "role": "ROOT"},
        {"email": new_email(), "full_name": "A" * 151, "role": "ADMIN"},
    ):
        assert client.post(USERS, headers=headers, json=body).status_code == 422


# --------------------------------------------------------------------------- liste ve şirket sınırı


def test_list_shows_only_my_company_and_the_status(
    client: TestClient, create_account: AccountFactory
) -> None:
    admin = create_account(role="ADMIN")
    stranger = create_account(role="ADMIN")
    inactive = create_account(role="OPERATOR", tenant_id=admin.tenant_id, active=False)
    headers = login_headers(client, admin)
    invited_email = new_email()
    invite(client, headers, invited_email)

    rows = client.get(USERS, headers=headers).json()["data"]
    by_email = {row["email"]: row["status"] for row in rows}

    assert by_email == {admin.email: "active", inactive.email: "inactive", invited_email: "invited"}
    assert stranger.email not in by_email
    assert all("password" not in row and "tenant_id" not in row for row in rows)
    assert [row["email"] for row in rows] == sorted(by_email)  # e-postaya göre sıralı


def test_other_companys_users_are_not_found(
    client: TestClient, create_account: AccountFactory
) -> None:
    admin = create_account(role="ADMIN")
    stranger = create_account(role="OPERATOR")
    headers = login_headers(client, admin)

    for path in ("resend-invite", "deactivate", "activate"):
        response = client.post(f"{USERS}/{stranger.user_id}/{path}", headers=headers)
        assert response.status_code == 404, path
        assert response.json()["error"]["code"] == "NOT_FOUND"
    assert client.post(f"{USERS}/999999999/deactivate", headers=headers).status_code == 404


# --------------------------------------------------------------------------- yeniden gönderme


def test_resend_is_throttled_then_replaces_the_old_link(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    admin = create_account(role="ADMIN")
    headers = login_headers(client, admin)
    email = new_email()
    user_id = invite(client, headers, email).json()["data"]["user"]["id"]
    _, first = mailbox.last_link()

    blocked = client.post(f"{USERS}/{user_id}/resend-invite", headers=headers).json()["data"]
    assert blocked["sent"] is False and 1 <= blocked["retry_after_seconds"] <= 61
    assert len(mailbox.mails) == 1  # bekleme süresinde yeni posta yok

    age_account_tokens(engine, user_id)
    allowed = client.post(f"{USERS}/{user_id}/resend-invite", headers=headers).json()["data"]
    assert allowed["sent"] is True and len(mailbox.mails) == 2
    _, second = mailbox.last_link()
    assert second != first
    # Eski bağlantı artık geçersiz, yenisi geçerli.
    password = f"yeni-parola-{uuid.uuid4().hex[:8]}"
    assert client.post(ACCEPT, json={"token": first, "password": password}).status_code == 422
    assert client.post(ACCEPT, json={"token": second, "password": password}).status_code == 200


def test_hourly_limit_stops_more_invites(
    make_client: ClientFactory,
    create_account: AccountFactory,
    mailbox: MailBox,
    engine: Engine,
) -> None:
    client = make_client(mfa_enabled=False, account_token_max_per_hour=2)
    headers = login_headers(client, create_account(role="ADMIN"))
    user_id = invite(client, headers, new_email()).json()["data"]["user"]["id"]  # 1. davet
    age_account_tokens(engine, user_id)
    assert client.post(f"{USERS}/{user_id}/resend-invite", headers=headers).json()["data"]["sent"]
    age_account_tokens(engine, user_id)  # bekleme doldu ama saatlik sınır (2) doldu

    blocked = client.post(f"{USERS}/{user_id}/resend-invite", headers=headers).json()["data"]

    assert blocked["sent"] is False and blocked["retry_after_seconds"] > 60
    assert len(mailbox.mails) == 2


def test_resend_only_works_for_pending_invites(
    client: TestClient, create_account: AccountFactory
) -> None:
    admin = create_account(role="ADMIN")
    colleague = create_account(role="OPERATOR", tenant_id=admin.tenant_id)
    response = client.post(
        f"{USERS}/{colleague.user_id}/resend-invite", headers=login_headers(client, admin)
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "INVALID_STATE_TRANSITION"


def test_expired_pending_invite_can_still_be_resent(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    headers = login_headers(client, create_account(role="ADMIN"))
    user_id = invite(client, headers, new_email()).json()["data"]["user"]["id"]
    expire_account_tokens(engine, user_id)
    age_account_tokens(engine, user_id)
    assert (
        status_of(client, headers, mailbox.mails[0].to) == "invited"
    )  # süresi dolsa da davet bekliyor
    assert client.post(f"{USERS}/{user_id}/resend-invite", headers=headers).json()["data"]["sent"]


# --------------------------------------------------------------------------- pasifleştirme


def test_admin_cannot_deactivate_self_or_the_last_admin(
    client: TestClient, create_account: AccountFactory
) -> None:
    admin = create_account(role="ADMIN")
    headers = login_headers(client, admin)
    response = client.post(f"{USERS}/{admin.user_id}/deactivate", headers=headers)
    assert response.status_code == 409
    assert "Kendi hesabınızı" in response.json()["error"]["message"]

    second = create_account(role="ADMIN", tenant_id=admin.tenant_id)
    # İkinci yönetici, birincisini kapatabilir (şirkette hâlâ bir aktif yönetici kalır) ...
    other_headers = login_headers(client, second)
    assert (
        client.post(f"{USERS}/{admin.user_id}/deactivate", headers=other_headers).status_code == 200
    )
    # ... ama artık TEK yönetici kaldı: kendini de başkasını da kapatamaz.
    only = client.post(f"{USERS}/{second.user_id}/deactivate", headers=other_headers)
    assert only.status_code == 409


def test_last_admin_cannot_be_deactivated_by_someone_else(
    client: TestClient, create_account: AccountFactory
) -> None:
    admin = create_account(role="ADMIN")
    # İkinci yönetici pasif olsa bile "son AKTİF yönetici" korunur; ayrıca operatör yönetici
    # değildir.
    create_account(role="ADMIN", tenant_id=admin.tenant_id, active=False)
    create_account(role="OPERATOR", tenant_id=admin.tenant_id)
    response = client.post(
        f"{USERS}/{admin.user_id}/deactivate", headers=login_headers(client, admin)
    )
    assert response.status_code == 409  # kendisi olduğu için de, son yönetici olduğu için de


def test_deactivation_blocks_login_and_existing_tokens_then_activation_restores(
    client: TestClient, create_account: AccountFactory
) -> None:
    admin = create_account(role="ADMIN")
    worker = create_account(role="OPERATOR", tenant_id=admin.tenant_id)
    admin_headers = login_headers(client, admin)
    worker_headers = login_headers(client, worker)
    assert client.get(ME, headers=worker_headers).status_code == 200

    result = client.post(f"{USERS}/{worker.user_id}/deactivate", headers=admin_headers)
    assert result.status_code == 200 and result.json()["data"]["status"] == "inactive"
    assert client.get(ME, headers=worker_headers).status_code == 401  # açık oturum anında düşer
    login = client.post(LOGIN, json={"email": worker.email, "password": worker.password})
    assert login.status_code == 401

    again = client.post(f"{USERS}/{worker.user_id}/activate", headers=admin_headers)
    assert again.status_code == 200 and again.json()["data"]["status"] == "active"
    assert (
        client.post(LOGIN, json={"email": worker.email, "password": worker.password}).status_code
        == 200
    )


def test_deactivating_an_invited_user_cancels_the_invite_and_activation_is_refused(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox
) -> None:
    headers = login_headers(client, create_account(role="ADMIN"))
    email = new_email()
    user_id = invite(client, headers, email).json()["data"]["user"]["id"]
    _, token = mailbox.last_link()

    # Davet bekleyen kullanıcı doğrudan etkinleştirilemez (parolasını kendisi belirlemeli).
    refused = client.post(f"{USERS}/{user_id}/activate", headers=headers)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "INVALID_STATE_TRANSITION"

    # Pasifleştirmek daveti iptal eder: bağlantı artık çalışmaz, durum "inactive" olur.
    assert (
        client.post(f"{USERS}/{user_id}/deactivate", headers=headers).json()["data"]["status"]
        == "inactive"
    )
    response = client.post(ACCEPT, json={"token": token, "password": "gecerli-parola-123"})
    assert response.status_code == 422
    assert status_of(client, headers, email) == "inactive"


# --------------------------------------------------------------------------- sızıntı


def test_link_token_never_appears_in_logs_or_responses(
    client: TestClient,
    create_account: AccountFactory,
    mailbox: MailBox,
    caplog: pytest.LogCaptureFixture,
) -> None:
    headers = login_headers(client, create_account(role="ADMIN"))
    with caplog.at_level(logging.DEBUG):
        response = invite(client, headers, new_email())
        listing = client.get(USERS, headers=headers)
    _, token = mailbox.last_link()
    for text_ in (caplog.text, response.text, listing.text):
        assert token not in text_
