"""Uygulama kablolaması birim testleri: veritabanı GEREKTİRMEZ.

`create_app()` sahte ayarlarla kurulur; hata zarfı, request_id ve prod'da Swagger'ın
kapalı olması gibi davranışlar burada sınanır.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.main import create_app

SECRET = "test-only-secret-0123456789-abcdefghijklmnop"
DB_URL = "mssql+pyodbc://u:p@localhost:1433/ftl?driver=ODBC+Driver+18+for+SQL+Server"


def settings_for(env: str = "local", **overrides: object) -> Settings:
    values: dict[str, object] = {"database_url": DB_URL, "jwt_secret": SECRET, "app_env": env}
    if env == "prod":  # prod'da MFA zorunlu: geçerli bir SMTP ayarı gerekir
        values.update(
            mfa_enabled=True,
            smtp_host="smtp.example.com",
            mail_from="a@example.com",
            app_public_url="https://konvoy.example.com",
            trusted_proxies="172.29.53.10",
        )
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_docs_are_available_in_local() -> None:
    client = TestClient(create_app(settings_for("local")))
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_docs_and_openapi_are_hidden_in_prod() -> None:
    client = TestClient(create_app(settings_for("prod")))
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_openapi_declares_bearer_security_scheme() -> None:
    schema = create_app(settings_for()).openapi()
    assert schema["components"]["securitySchemes"]["HTTPBearer"] == {
        "type": "http",
        "scheme": "bearer",
        "description": "`POST /api/v1/auth/login` ile alınan access_token değerini yapıştırın.",
    }


def test_unknown_route_uses_error_envelope_and_request_id() -> None:
    client = TestClient(create_app(settings_for()))
    response = client.get("/yok")
    body = response.json()

    assert response.status_code == 404
    assert body["success"] is False
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["meta"]["request_id"] == response.headers["X-Request-ID"]


def test_valid_incoming_request_id_is_kept_and_unsafe_one_replaced() -> None:
    client = TestClient(create_app(settings_for()))

    kept = client.get("/yok", headers={"X-Request-ID": "istemci-kimligi-123"})
    assert kept.headers["X-Request-ID"] == "istemci-kimligi-123"

    # Boşluk içeren değer geçersizdir (log kirletme önlemi): yenisi üretilir.
    replaced = client.get("/yok", headers={"X-Request-ID": "kotu deger"})
    assert replaced.headers["X-Request-ID"] != "kotu deger"
    assert len(replaced.headers["X-Request-ID"]) >= 8


def test_unhandled_error_does_not_leak_details() -> None:
    app = create_app(settings_for())

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("GIZLI-AYRINTI-sifre=123")

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/boom")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "GIZLI-AYRINTI" not in response.text
    assert "Traceback" not in response.text


def test_protected_route_requires_token_without_touching_database() -> None:
    """Token yoksa veritabanına hiç gidilmeden 401 dönmeli."""
    settings = settings_for()
    app = create_app(settings)
    # Gerçek oturum ve ortam ayarı yerine sahteleri: veritabanına dokunulursa test kırılır.
    app.dependency_overrides[get_session] = lambda: object()
    app.dependency_overrides[get_settings] = lambda: settings
    client = TestClient(app, raise_server_exceptions=False)

    response = client.get("/api/v1/auth/me")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"
