"""Entegrasyon testleri için ortak API yardımcıları (adresler, giriş, davet)."""

from __future__ import annotations

import uuid

import httpx
from fastapi.testclient import TestClient

from tests.integration.conftest import Account

USERS = "/api/v1/users"
LOGIN = "/api/v1/auth/login"
VERIFY = "/api/v1/auth/mfa/verify"
ME = "/api/v1/auth/me"
ACCEPT = "/api/v1/auth/accept-invite"
FORGOT = "/api/v1/auth/forgot-password"
RESET = "/api/v1/auth/reset-password"


def new_email() -> str:
    return f"davet-{uuid.uuid4().hex[:10]}@konvoytest.com"


def login_headers(client: TestClient, account: Account) -> dict[str, str]:
    """2 adımlı doğrulaması KAPALI bir istemciyle giriş yapar; Authorization başlığını döndürür."""
    response = client.post(LOGIN, json={"email": account.email, "password": account.password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['data']['access_token']}"}


def invite(
    client: TestClient, headers: dict[str, str], email: str, role: str = "OPERATOR"
) -> httpx.Response:
    return client.post(
        USERS, headers=headers, json={"email": email, "full_name": "Ayşe Deneme", "role": role}
    )
