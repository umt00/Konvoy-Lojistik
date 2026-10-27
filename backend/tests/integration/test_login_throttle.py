"""Parola deneme sınırı (OQ-21): gerçek SQL Server."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.integration.api_helpers import FORGOT, LOGIN, RESET, new_email
from tests.integration.conftest import Account, MailBox
from tests.integration.sql_helpers import run_sql, scalar

AccountFactory = Callable[..., Account]
ClientFactory = Callable[..., TestClient]
WRONG = "kesinlikle-yanlis-parola"


@pytest.fixture
def client(make_client: ClientFactory) -> TestClient:  # type: ignore[override]
    return make_client(mfa_enabled=False)


def attempt(client: TestClient, email: str, password: str = WRONG):  # type: ignore[no-untyped-def]
    return client.post(LOGIN, json={"email": email, "password": password})


def age_throttle(engine: Engine, minutes: int) -> None:
    """Tüm sayaçları `minutes` dakika geriye çeker (pencere/kilit süresi dolsun)."""
    run_sql(
        engine,
        "UPDATE login_throttle SET window_started_at = DATEADD(minute, -:m, window_started_at), "
        "locked_until = DATEADD(minute, -:m, locked_until), "
        "updated_at = DATEADD(minute, -:m, updated_at)",
        m=minutes,
    )


def test_account_is_locked_after_five_wrong_passwords_even_for_the_right_one(
    client: TestClient, create_account: AccountFactory
) -> None:
    user = create_account()

    first_five = [attempt(client, user.email).status_code for _ in range(5)]
    right_password = attempt(client, user.email, user.password)

    assert first_five == [401] * 5
    assert right_password.status_code == 429
    body = right_password.json()
    assert body["error"]["code"] == "RATE_LIMITED"
    assert "dakika sonra tekrar deneyin" in body["error"]["message"]
    assert 880 <= int(right_password.headers["Retry-After"]) <= 905  # ~15 dk (saniye yuvarlaması)


def test_unknown_email_is_throttled_exactly_like_a_known_one(
    client: TestClient, create_account: AccountFactory
) -> None:
    known, unknown = create_account().email, new_email()

    for email in (known, unknown):
        for _ in range(5):
            attempt(client, email)
    locked = {email: attempt(client, email) for email in (known, unknown)}

    assert {r.status_code for r in locked.values()} == {429}
    messages = {r.json()["error"]["message"] for r in locked.values()}
    assert len(messages) == 1  # hesabın var olup olmadığı yanıttan anlaşılmaz


def test_correct_password_resets_the_counter(
    client: TestClient, create_account: AccountFactory
) -> None:
    user = create_account()

    for _ in range(4):
        attempt(client, user.email)
    assert attempt(client, user.email, user.password).status_code == 200
    again = [attempt(client, user.email).status_code for _ in range(4)]

    assert again == [401] * 4  # sayaç sıfırlanmıştı: 4 hata daha kilitlemez


def test_lock_is_per_email_not_global(client: TestClient, create_account: AccountFactory) -> None:
    victim, other = create_account(), create_account()
    for _ in range(5):
        attempt(client, victim.email)

    assert attempt(client, victim.email, victim.password).status_code == 429
    assert attempt(client, other.email, other.password).status_code == 200


def test_lock_expires(client: TestClient, create_account: AccountFactory, engine: Engine) -> None:
    user = create_account()
    for _ in range(5):
        attempt(client, user.email)
    assert attempt(client, user.email, user.password).status_code == 429

    age_throttle(engine, minutes=16)

    assert attempt(client, user.email, user.password).status_code == 200


def test_failures_outside_the_window_do_not_add_up(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    user = create_account()
    for _ in range(4):
        attempt(client, user.email)
    run_sql(
        engine,
        "UPDATE login_throttle SET window_started_at = DATEADD(minute, -20, SYSUTCDATETIME())",
    )

    after_window = [attempt(client, user.email).status_code for _ in range(4)]

    assert after_window == [401] * 4  # yeni pencere: toplam 8 hata olsa da kilit yok
    assert attempt(client, user.email, user.password).status_code == 200


def test_ip_limit_locks_everyone_from_that_address(
    make_client: ClientFactory, create_account: AccountFactory
) -> None:
    client = make_client(mfa_enabled=False, login_ip_max_failures=3)
    user = create_account()

    for _ in range(3):
        attempt(client, new_email())  # her seferinde farklı (kayıtsız) e-posta

    assert attempt(client, user.email, user.password).status_code == 429


def test_password_reset_lifts_the_lock(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox
) -> None:
    user = create_account()
    for _ in range(5):
        attempt(client, user.email)
    assert attempt(client, user.email, user.password).status_code == 429

    assert client.post(FORGOT, json={"email": user.email}).status_code == 200  # sınırsız
    _, token = mailbox.last_link()
    new_password = "Yepyeni-Parola-2026!"
    assert client.post(RESET, json={"token": token, "password": new_password}).status_code == 200

    assert attempt(client, user.email, new_password).status_code == 200


def test_lock_is_audited_once_and_unknown_emails_are_not_stored(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    user = create_account()
    for _ in range(7):
        attempt(client, user.email)
    before = scalar(engine, "SELECT COUNT(*) FROM audit_log")
    attempt(client, new_email())

    assert scalar(engine, "SELECT COUNT(*) FROM audit_log") == before  # kayıtsız e-posta yazılmaz
    actions = scalar(
        engine,
        "SELECT STRING_AGG(action, ',') WITHIN GROUP (ORDER BY id) FROM audit_log "
        "WHERE tenant_id = :t",
        t=user.tenant_id,
    )
    assert (
        actions == "LOGIN_FAILED,LOGIN_FAILED,LOGIN_FAILED,LOGIN_FAILED,LOGIN_FAILED,LOGIN_LOCKED"
    )
    # Ham e-posta/IP saklanmaz: yalnızca özet.
    assert scalar(engine, "SELECT COUNT(*) FROM login_throttle WHERE key_hash LIKE '%@%'") == 0


def test_parallel_guesses_cannot_exceed_the_counter(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    user = create_account()

    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(lambda _: attempt(client, user.email).status_code, range(16)))

    assert set(statuses) <= {401, 429}  # 500 (çakışma) yok
    assert 429 in statuses
    # İki satır var: e-posta (en çok 5) ve IP (tüm denemeler). Küçük olan e-posta sayacıdır.
    email_counter = scalar(engine, "SELECT MIN(failures) FROM login_throttle")
    assert email_counter is not None and int(email_counter) <= 5  # type: ignore[call-overload]
