"""Gerçek istemci IP'si (DOS-03): ters vekil arkasında deneme sınırı ve denetim kaydı.

Sorun: Caddy arkasında her bağlantı Caddy'den gelir. IP'ye göre sınır, vekil tanıtılmazsa tek
bir saldırganın yüzünden HERKESİ kilitler. Çözüm: yalnızca güvenilir vekilin yazdığı
`X-Forwarded-For` okunur; istemcinin uydurduğu başlık işe yaramaz.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.integration.api_helpers import LOGIN, new_email
from tests.integration.conftest import Account
from tests.integration.sql_helpers import scalar

AccountFactory = Callable[..., Account]
ClientFactory = Callable[..., TestClient]
WRONG = "kesinlikle-yanlis-parola"
CADDY = ("172.29.53.10", 40000)
ATTACKER = "198.51.100.66"
OFFICE = "203.0.113.25"
IP_LIMIT = 3


def login(client: TestClient, email: str, password: str, forwarded_for: str | None = None):  # type: ignore[no-untyped-def]
    headers = {"X-Forwarded-For": forwarded_for} if forwarded_for else {}
    return client.post(LOGIN, json={"email": email, "password": password}, headers=headers)


def behind_proxy(make_client: ClientFactory, trusted: str = CADDY[0]) -> TestClient:
    return make_client(
        peer=CADDY, mfa_enabled=False, login_ip_max_failures=IP_LIMIT, trusted_proxies=trusted
    )


def test_attacker_behind_proxy_does_not_lock_out_the_office(
    make_client: ClientFactory, create_account: AccountFactory
) -> None:
    client = behind_proxy(make_client)
    user = create_account()
    for _ in range(IP_LIMIT):
        login(client, new_email(), WRONG, forwarded_for=ATTACKER)

    assert login(client, user.email, user.password, forwarded_for=ATTACKER).status_code == 429
    assert login(client, user.email, user.password, forwarded_for=OFFICE).status_code == 200


def test_control_without_trusted_proxy_everyone_shares_one_address(
    make_client: ClientFactory, create_account: AccountFactory
) -> None:
    # Kontrol grubu: vekil tanıtılmazsa başlık okunmaz, herkes Caddy'nin IP'si görünür.
    client = behind_proxy(make_client, trusted="none")
    user = create_account()
    for _ in range(IP_LIMIT):
        login(client, new_email(), WRONG, forwarded_for=ATTACKER)

    assert login(client, user.email, user.password, forwarded_for=OFFICE).status_code == 429


def test_direct_attacker_cannot_rotate_spoofed_addresses(
    make_client: ClientFactory, create_account: AccountFactory
) -> None:
    # API'ye vekilsiz bağlanan biri her denemede farklı X-Forwarded-For yazsa da tek IP sayılır.
    client = make_client(
        peer=(ATTACKER, 50000),
        mfa_enabled=False,
        login_ip_max_failures=IP_LIMIT,
        trusted_proxies=CADDY[0],
    )
    user = create_account()
    for index in range(IP_LIMIT):
        login(client, new_email(), WRONG, forwarded_for=f"192.0.2.{index + 1}")

    assert login(client, user.email, user.password, forwarded_for="192.0.2.99").status_code == 429


def test_spoofed_prefix_through_proxy_is_ignored(
    make_client: ClientFactory, create_account: AccountFactory
) -> None:
    # Saldırgan başlığa sahte adres koyar; vekil gerçek adresini SONA ekler. Sayılan gerçek olandır.
    client = behind_proxy(make_client)
    user = create_account()
    for index in range(IP_LIMIT):
        login(client, new_email(), WRONG, forwarded_for=f"192.0.2.{index + 1}, {ATTACKER}")

    assert login(client, user.email, user.password, forwarded_for=ATTACKER).status_code == 429


def test_audit_log_records_the_real_client_address(
    make_client: ClientFactory, create_account: AccountFactory, engine: Engine
) -> None:
    client = behind_proxy(make_client)
    user = create_account()

    assert login(client, user.email, user.password, forwarded_for=OFFICE).status_code == 200

    recorded = scalar(
        engine,
        "SELECT TOP 1 ip FROM audit_log WHERE actor_user_id = :u ORDER BY id DESC",
        u=user.user_id,
    )
    assert recorded == OFFICE
