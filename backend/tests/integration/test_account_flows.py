"""Davet kabulü, parola sıfırlama ve girişle birleşimi: GERÇEK SQL Server, sahte e-posta.

Her test kendi şirketini açar; gerçek posta gitmez (MailBox). Anahtarlar yalnızca sahte posta
kutusundan
okunur (gerçek akıştaki gibi): yanıtlarda ve günlüklerde asla görünmemelidir.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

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
from tests.integration.sql_helpers import age_account_tokens, expire_account_tokens, scalar

AccountFactory = Callable[..., Account]
ClientFactory = Callable[..., TestClient]
STRONG = "kirmizi-balkon-kalemi-42"


def strong_password() -> str:
    return f"parola-{uuid.uuid4().hex[:12]}"


def invited_user(
    plain: TestClient, create_account: AccountFactory, mailbox: MailBox
) -> tuple[str, int, str]:
    """Bir yönetici bir çalışan davet eder. (e-posta, kullanıcı no, davet anahtarı) döndürür."""
    admin = create_account(role="ADMIN")
    email = new_email()
    user_id = invite(plain, login_headers(plain, admin), email).json()["data"]["user"]["id"]
    kind, token = mailbox.last_link()
    assert kind == "invite"
    return email, user_id, token


# --------------------------------------------------------------------------- tam akış


def test_invite_accept_then_two_step_login(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    """Yönetici davet eder → kişi parolasını BELİRLER → parola + e-posta koduyla girer."""
    plain = make_client(mfa_enabled=False)
    secure = make_client()  # 2 adımlı doğrulama AÇIK: çalışan gerçek kurallarla girer
    admin = create_account(role="ADMIN")
    admin_headers = login_headers(plain, admin)
    email = new_email()
    invite(plain, admin_headers, email, "FINANCE")
    _, token = mailbox.last_link()
    password = strong_password()

    accepted = secure.post(ACCEPT, json={"token": token, "password": password})
    assert accepted.status_code == 200
    assert accepted.json()["data"] == {"status": "password_set"}
    assert password not in accepted.text
    # Parola veritabanında düz değil Argon2 özeti olarak durur; yönetici onu hiç bilmedi.
    stored = scalar(engine, "SELECT password_hash FROM users WHERE email = :e", e=email)
    assert isinstance(stored, str) and stored.startswith("$argon2") and password not in stored

    # Giriş 1. adım: parola doğru, kod e-postaya gider; 2. adım: kod → erişim.
    step1 = secure.post(LOGIN, json={"email": email, "password": password})
    assert step1.json()["data"]["status"] == "mfa_required"
    challenge = step1.json()["data"]["challenge_token"]
    step2 = secure.post(VERIFY, json={"challenge_token": challenge, "code": mailbox.last_code()})
    assert step2.status_code == 200 and step2.json()["data"]["user"]["role"] == "FINANCE"
    token_header = {"Authorization": f"Bearer {step2.json()['data']['access_token']}"}
    assert secure.get(ME, headers=token_header).json()["data"]["email"] == email

    # Yönetici listesinde artık "active"; davet bağlantısı tek kullanımlıktı.
    rows = plain.get(USERS, headers=admin_headers).json()["data"]
    assert next(r["status"] for r in rows if r["email"] == email) == "active"
    assert (
        plain.post(ACCEPT, json={"token": token, "password": strong_password()}).status_code == 422
    )


# --------------------------------------------------------------------------- geçersiz bağlantılar


def test_every_kind_of_bad_link_gets_the_same_error(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    plain = make_client(mfa_enabled=False)
    _, user_id, token = invited_user(plain, create_account, mailbox)
    garbage = "x" * 43

    # Süresi dolmuş bağlantı
    expire_account_tokens(engine, user_id)
    expired = plain.post(ACCEPT, json={"token": token, "password": STRONG})
    # Hiç var olmayan anahtar
    unknown = plain.post(ACCEPT, json={"token": garbage, "password": STRONG})
    # Yanlış amaçlı anahtar: parola sıfırlama için istenen anahtarı davet kabulünde kullanmak
    other = create_account(role="OPERATOR")
    plain.post(FORGOT, json={"email": other.email})
    _, reset_token = mailbox.last_link()
    wrong_purpose = plain.post(ACCEPT, json={"token": reset_token, "password": STRONG})

    for response in (expired, unknown, wrong_purpose):
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert expired.json()["error"] == unknown.json()["error"] == wrong_purpose.json()["error"]
    assert "geçersiz" in expired.json()["error"]["message"]


def test_malformed_input_is_rejected_before_touching_anything(make_client: ClientFactory) -> None:
    plain = make_client(mfa_enabled=False)
    for body in (
        {"token": "kisa", "password": STRONG},
        {"token": "x" * 43},
        {"token": "x" * 43, "password": ""},
        {"token": "x" * 43, "password": "p" * 129},
        {},
    ):
        assert plain.post(ACCEPT, json=body).status_code == 422


# --------------------------------------------------------------------------- parola kuralları


@pytest.mark.parametrize(
    "bad_password",
    ["kisa", "1234567890", "aaaaaaaaaaaa", "Password123"],
)
def test_weak_password_is_refused_and_the_link_stays_usable(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox, bad_password: str
) -> None:
    plain = make_client(mfa_enabled=False)
    _, _, token = invited_user(plain, create_account, mailbox)

    refused = plain.post(ACCEPT, json={"token": token, "password": bad_password})

    assert refused.status_code == 422
    assert refused.json()["error"]["details"][0]["field"] == "password"
    assert bad_password not in refused.text
    # Bağlantı TÜKETİLMEDİ: güçlü parolayla aynı bağlantı çalışır.
    assert (
        plain.post(ACCEPT, json={"token": token, "password": strong_password()}).status_code == 200
    )


def test_password_may_not_be_the_email_or_contain_it(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox
) -> None:
    plain = make_client(mfa_enabled=False)
    email, _, token = invited_user(plain, create_account, mailbox)
    local = email.split("@")[0]
    for bad in (email, local, f"benim-{local}-parolam"):
        response = plain.post(ACCEPT, json={"token": token, "password": bad})
        assert response.status_code == 422, bad
    assert (
        plain.post(ACCEPT, json={"token": token, "password": strong_password()}).status_code == 200
    )


def test_two_simultaneous_clicks_set_the_password_only_once(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox
) -> None:
    plain = make_client(mfa_enabled=False)
    _, _, token = invited_user(plain, create_account, mailbox)
    clients = [make_client(mfa_enabled=False) for _ in range(6)]

    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(
            pool.map(
                lambda c: (
                    c.post(ACCEPT, json={"token": token, "password": strong_password()}).status_code
                ),
                clients,
            )
        )

    assert sorted(statuses) == [200, 422, 422, 422, 422, 422]  # tam olarak BİR kez


# --------------------------------------------------------------------------- parolamı unuttum


def test_forgot_password_answer_never_reveals_whether_the_account_exists(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox
) -> None:
    plain = make_client(mfa_enabled=False)
    known = create_account(role="OPERATOR")

    real = plain.post(FORGOT, json={"email": known.email})
    unknown = plain.post(FORGOT, json={"email": new_email()})

    assert real.status_code == unknown.status_code == 200
    assert real.json()["data"] == unknown.json()["data"]  # birebir aynı yanıt
    assert "kayıtlıysa" in real.json()["data"]["message"]
    assert len(mailbox.mails) == 1  # yalnızca gerçek hesaba gitti
    assert mailbox.mails[0].to == known.email
    assert mailbox.last_link()[0] == "reset"


def test_forgot_password_sends_nothing_to_inactive_or_invited_accounts(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox
) -> None:
    plain = make_client(mfa_enabled=False)
    admin = create_account(role="ADMIN")
    deactivated = create_account(role="OPERATOR", tenant_id=admin.tenant_id, active=False)
    invited = new_email()
    invite(plain, login_headers(plain, admin), invited)
    mailbox.mails.clear()
    inactive_tenant = create_account(role="OPERATOR", tenant_active=False)

    for email in (deactivated.email, invited, inactive_tenant.email):
        assert plain.post(FORGOT, json={"email": email}).status_code == 200
    assert mailbox.mails == []


def test_forgot_password_is_throttled_without_changing_the_answer(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    plain = make_client(mfa_enabled=False, account_token_max_per_hour=2)
    account = create_account(role="OPERATOR")

    first = plain.post(FORGOT, json={"email": account.email})
    second = plain.post(FORGOT, json={"email": account.email})  # bekleme süresi içinde
    assert first.json()["data"] == second.json()["data"]
    assert len(mailbox.mails) == 1

    age_account_tokens(engine, account.user_id)
    plain.post(FORGOT, json={"email": account.email})  # 2. bağlantı
    age_account_tokens(engine, account.user_id)
    plain.post(FORGOT, json={"email": account.email})  # saatlik sınır (2) dolu
    assert len(mailbox.mails) == 2


def test_forgot_password_rejects_a_malformed_email(make_client: ClientFactory) -> None:
    assert (
        make_client(mfa_enabled=False).post(FORGOT, json={"email": "eposta-degil"}).status_code
        == 422
    )


# --------------------------------------------------------------------------- sıfırlama


def test_reset_changes_the_password_and_the_link_works_once(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox
) -> None:
    plain = make_client(mfa_enabled=False)
    account = create_account(role="OPERATOR")
    plain.post(FORGOT, json={"email": account.email})
    _, token = mailbox.last_link()
    new_password = strong_password()

    done = plain.post(RESET, json={"token": token, "password": new_password})

    assert done.status_code == 200 and done.json()["data"] == {"status": "password_set"}
    assert (
        plain.post(LOGIN, json={"email": account.email, "password": new_password}).status_code
        == 200
    )
    assert (
        plain.post(LOGIN, json={"email": account.email, "password": account.password}).status_code
        == 401
    )
    assert (
        plain.post(RESET, json={"token": token, "password": strong_password()}).status_code == 422
    )


def test_reset_link_expires(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    plain = make_client(mfa_enabled=False)
    account = create_account(role="OPERATOR")
    plain.post(FORGOT, json={"email": account.email})
    _, token = mailbox.last_link()
    expire_account_tokens(engine, account.user_id)
    assert (
        plain.post(RESET, json={"token": token, "password": strong_password()}).status_code == 422
    )


def test_an_invite_link_cannot_reset_a_password_and_vice_versa(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox
) -> None:
    plain = make_client(mfa_enabled=False)
    _, _, invite_token = invited_user(plain, create_account, mailbox)
    assert plain.post(RESET, json={"token": invite_token, "password": STRONG}).status_code == 422


def test_reset_is_refused_if_the_account_was_deactivated_meanwhile(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox
) -> None:
    plain = make_client(mfa_enabled=False)
    admin = create_account(role="ADMIN")
    worker = create_account(role="OPERATOR", tenant_id=admin.tenant_id)
    plain.post(FORGOT, json={"email": worker.email})
    _, token = mailbox.last_link()

    plain.post(f"{USERS}/{worker.user_id}/deactivate", headers=login_headers(plain, admin))

    assert (
        plain.post(RESET, json={"token": token, "password": strong_password()}).status_code == 422
    )


def test_reset_cancels_a_pending_login_code(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox
) -> None:
    """Eski parolayla başlamış bir girişin e-posta kodu, sıfırlamadan sonra işe yaramaz."""
    secure = make_client()
    account = create_account(role="OPERATOR")
    step1 = secure.post(LOGIN, json={"email": account.email, "password": account.password})
    challenge = step1.json()["data"]["challenge_token"]
    pending_code = mailbox.last_code()

    secure.post(FORGOT, json={"email": account.email})
    _, token = mailbox.last_link()
    assert (
        secure.post(RESET, json={"token": token, "password": strong_password()}).status_code == 200
    )

    stale = secure.post(VERIFY, json={"challenge_token": challenge, "code": pending_code})
    assert stale.status_code == 401


def test_new_password_must_follow_the_policy_on_reset_too(
    make_client: ClientFactory, create_account: AccountFactory, mailbox: MailBox
) -> None:
    plain = make_client(mfa_enabled=False)
    account = create_account(role="OPERATOR")
    plain.post(FORGOT, json={"email": account.email})
    _, token = mailbox.last_link()
    assert plain.post(RESET, json={"token": token, "password": "kisa"}).status_code == 422
    assert plain.post(RESET, json={"token": token, "password": account.email}).status_code == 422
    assert (
        plain.post(RESET, json={"token": token, "password": strong_password()}).status_code == 200
    )


# --------------------------------------------------------------------------- sızıntı


def test_link_tokens_and_passwords_never_reach_the_logs(
    make_client: ClientFactory,
    create_account: AccountFactory,
    mailbox: MailBox,
    caplog: pytest.LogCaptureFixture,
) -> None:
    plain = make_client(mfa_enabled=False)
    account = create_account(role="OPERATOR")
    new_password = strong_password()
    with caplog.at_level(logging.DEBUG):
        reset_response = plain.post(FORGOT, json={"email": account.email})
        _, token = mailbox.last_link()
        done = plain.post(RESET, json={"token": token, "password": new_password})
        refused = plain.post(RESET, json={"token": token, "password": "kisa"})
    for text_ in (caplog.text, reset_response.text, done.text, refused.text):
        assert token not in text_ and new_password not in text_
