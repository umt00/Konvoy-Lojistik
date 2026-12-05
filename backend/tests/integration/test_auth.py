"""Giriş ve token doğrulama entegrasyon testleri (BR-SEC-01..03, ADR-09/10).

Gerçek SQL Server kullanır. Her test kendi şirketini/kullanıcısını açar (conftest.py).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.core.config import Settings
from app.core.context import Role
from app.core.security import create_access_token, decode_access_token
from tests.integration.conftest import Account

LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"
AccountFactory = Callable[..., Account]


def login(client: TestClient, email: str, password: str):  # type: ignore[no-untyped-def]
    return client.post(LOGIN, json={"email": email, "password": password})


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def token_for(settings: Settings, account: Account, **overrides: object) -> str:
    args: dict[str, object] = {
        "user_id": account.user_id,
        "tenant_id": account.tenant_id,
        "role": Role(account.role),
        "amr": ("pwd",),
        "token_version": 0,
        "secret": settings.jwt_secret.get_secret_value(),
        "expires_minutes": 60,
    }
    args.update(overrides)
    token, _ = create_access_token(**args)  # type: ignore[arg-type]
    return token


# --------------------------------------------------------------------------- giriş


def test_login_success_returns_token_and_user(
    client: TestClient, create_account: AccountFactory, settings: Settings
) -> None:
    account = create_account(role="ADMIN")
    response = login(client, account.email, account.password)

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["error"] is None
    data = body["data"]
    assert data["token_type"] == "bearer"
    assert data["expires_in"] == settings.jwt_expire_minutes * 60 or abs(
        data["expires_in"] - settings.jwt_expire_minutes * 60
    ) <= 5
    assert data["user"] == {
        "id": account.user_id,
        "tenant_id": account.tenant_id,
        "email": account.email,
        "full_name": "Test Kullanıcı",
        "role": "ADMIN",
    }
    # Parola ya da özeti hiçbir yerde dönmemeli.
    assert "password" not in response.text.lower()
    assert "argon2" not in response.text.lower()
    # İzleme kimliği hem başlıkta hem zarfta, ikisi aynı.
    assert response.headers["X-Request-ID"] == body["meta"]["request_id"]


def test_login_token_has_expected_claims(
    client: TestClient, create_account: AccountFactory, settings: Settings
) -> None:
    account = create_account(role="FINANCE")
    token = login(client, account.email, account.password).json()["data"]["access_token"]
    claims = decode_access_token(token, secret=settings.jwt_secret.get_secret_value())

    assert claims.user_id == account.user_id
    assert claims.tenant_id == account.tenant_id
    assert claims.role is Role.FINANCE
    assert claims.amr == ("pwd",)  # OTP eklenince ("otp",) olacak


def test_login_updates_last_login(
    client: TestClient, create_account: AccountFactory, engine: Engine
) -> None:
    account = create_account()
    assert login(client, account.email, account.password).status_code == 200
    with engine.connect() as connection:
        last = connection.execute(
            text("SELECT last_login_at FROM users WHERE id = :i"), {"i": account.user_id}
        ).scalar_one()
    assert last is not None


def test_login_email_is_case_and_space_insensitive(
    client: TestClient, create_account: AccountFactory
) -> None:
    account = create_account()
    response = login(client, f"  {account.email.upper()} ", account.password)
    assert response.status_code == 200


def test_failures_are_indistinguishable(
    client: TestClient, create_account: AccountFactory
) -> None:
    """Yanlış parola, olmayan e-posta, pasif kullanıcı, pasif şirket: HEPSİ aynı yanıt."""
    good = create_account()
    inactive_user = create_account(active=False)
    inactive_tenant = create_account(tenant_active=False)

    responses = [
        login(client, good.email, "yanlis-parola"),
        login(client, "kayitsiz-kisi@konvoytest.com", "herhangi-parola"),
        login(client, inactive_user.email, inactive_user.password),
        login(client, inactive_tenant.email, inactive_tenant.password),
    ]
    errors = []
    for response in responses:
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
        body = response.json()
        assert body["success"] is False
        assert body["data"] is None
        errors.append((body["error"]["code"], body["error"]["message"]))
    assert len(set(errors)) == 1
    assert errors[0] == ("UNAUTHORIZED", "E-posta veya parola hatalı.")


def test_validation_error_does_not_echo_password(client: TestClient) -> None:
    secret_password = "ECHO-TEST-parola-9"
    payload = {"email": "bu-bir-eposta-degil", "password": secret_password}
    response = client.post(LOGIN, json=payload)

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert any(detail["field"] == "email" for detail in body["error"]["details"])
    assert secret_password not in response.text


def test_overlong_password_is_rejected_before_hashing(client: TestClient) -> None:
    response = client.post(LOGIN, json={"email": "a@konvoytest.com", "password": "x" * 129})
    assert response.status_code == 422


# --------------------------------------------------------------------------- /auth/me


def test_me_with_valid_token(
    client: TestClient, create_account: AccountFactory, settings: Settings
) -> None:
    account = create_account(role="OPERATOR")
    response = client.get(ME, headers=bearer(token_for(settings, account)))

    assert response.status_code == 200
    assert response.json()["data"]["email"] == account.email
    assert response.json()["data"]["role"] == "OPERATOR"


def test_me_without_token_is_401(client: TestClient) -> None:
    response = client.get(ME)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_me_with_garbage_token_is_401(client: TestClient) -> None:
    assert client.get(ME, headers=bearer("bu.bir.token-degil")).status_code == 401


def test_me_with_expired_token_is_401(
    client: TestClient, create_account: AccountFactory, settings: Settings
) -> None:
    account = create_account()
    old = datetime.now(UTC) - timedelta(hours=5)
    token = token_for(settings, account, now=old, expires_minutes=60)
    assert client.get(ME, headers=bearer(token)).status_code == 401


def test_me_with_token_signed_by_other_secret_is_401(
    client: TestClient, create_account: AccountFactory, settings: Settings
) -> None:
    account = create_account()
    token = token_for(settings, account, secret="baska-bir-gizli-anahtar-0123456789-abcdefgh")
    assert client.get(ME, headers=bearer(token)).status_code == 401


def test_deactivated_user_is_rejected_even_with_valid_token(
    client: TestClient, create_account: AccountFactory, settings: Settings, engine: Engine
) -> None:
    account = create_account()
    token = token_for(settings, account)
    assert client.get(ME, headers=bearer(token)).status_code == 200

    with engine.begin() as connection:
        connection.execute(
            text("UPDATE users SET is_active = 0 WHERE id = :i"), {"i": account.user_id}
        )
    assert client.get(ME, headers=bearer(token)).status_code == 401


def test_deactivated_tenant_is_rejected_even_with_valid_token(
    client: TestClient, create_account: AccountFactory, settings: Settings, engine: Engine
) -> None:
    account = create_account()
    token = token_for(settings, account)
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE tenants SET is_active = 0 WHERE id = :t"), {"t": account.tenant_id}
        )
    assert client.get(ME, headers=bearer(token)).status_code == 401


def test_role_changed_after_issue_is_rejected(
    client: TestClient, create_account: AccountFactory, settings: Settings, engine: Engine
) -> None:
    account = create_account(role="ADMIN")
    token = token_for(settings, account)  # token ADMIN diyor
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE users SET role = 'OPERATOR' WHERE id = :i"), {"i": account.user_id}
        )
    assert client.get(ME, headers=bearer(token)).status_code == 401


def test_token_with_foreign_tenant_id_is_rejected(
    client: TestClient, create_account: AccountFactory, settings: Settings
) -> None:
    """Başka şirketin kimliğiyle imzalı (ama doğru anahtarla) token bile kullanıcıyı bulamaz."""
    alice = create_account()
    bob = create_account()
    forged = token_for(settings, alice, tenant_id=bob.tenant_id)
    response = client.get(ME, headers=bearer(forged))
    assert response.status_code == 401


# --------------------------------------------------------------------------- genel


def test_health_reports_database_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["data"] == {"status": "ok", "database": "ok"}


def test_swagger_and_openapi_are_available_in_non_prod(client: TestClient) -> None:
    assert client.get("/docs").status_code == 200
    schema = client.get("/openapi.json").json()
    assert "/api/v1/auth/login" in schema["paths"]
    assert "/api/v1/auth/me" in schema["paths"]
    # Swagger'daki "Authorize" düğmesi için güvenlik şeması tanımlı olmalı.
    assert schema["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"


def test_unknown_route_returns_envelope_404(client: TestClient) -> None:
    response = client.get("/api/v1/yok-boyle-bir-yol")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"
