"""Güvenlik başlıkları (FE-02) ve istek gövdesi sınırı (FILE-01/DOS) birim testleri: DB GEREKMEZ."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from app.core.logo import MAX_LOGO_BYTES
from app.core.security_headers import STRICT_CSP, SecurityHeadersMiddleware
from app.main import create_app
from tests.unit.test_app_wiring import settings_for

LIMIT = 1024 * 1024
LOGIN = "/api/v1/auth/login"
ORIGIN = "http://localhost:5173"
EXPECTED = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "cache-control": "no-store",
    "cross-origin-opener-policy": "same-origin",
    "content-security-policy": STRICT_CSP,
}


def local_client(**overrides: object) -> TestClient:
    values: dict[str, object] = {"mfa_enabled": False, "cors_origins": ORIGIN, **overrides}
    return TestClient(create_app(settings_for("local", **values)), raise_server_exceptions=False)


def assert_hardened(headers: object) -> None:
    for name, value in EXPECTED.items():
        assert headers[name] == value, name  # type: ignore[index]


# --------------------------------------------------------------------------- güvenlik başlıkları


def test_error_responses_carry_security_headers() -> None:
    client = local_client()
    assert_hardened(client.get("/yok").headers)  # 404
    assert_hardened(client.put(LOGIN).headers)  # 405


def test_hsts_only_in_prod() -> None:
    assert "strict-transport-security" not in local_client().get("/yok").headers
    prod = TestClient(create_app(settings_for("prod")))
    response = prod.get("/yok")
    assert response.headers["strict-transport-security"] == "max-age=31536000"
    assert_hardened(response.headers)


def test_swagger_page_has_no_csp_but_schema_does() -> None:
    client = local_client()
    docs = client.get("/docs")
    assert docs.status_code == 200
    assert "content-security-policy" not in docs.headers  # dış script yükler (yalnız geliştirmede)
    assert docs.headers["x-frame-options"] == "DENY"
    assert client.get("/openapi.json").headers["content-security-policy"] == STRICT_CSP


def test_endpoint_specific_headers_are_not_overridden() -> None:
    # Logo ucu gibi kendi kuralını veren yanıt korunur; eksikler tamamlanır.
    async def logo(request: object) -> PlainTextResponse:
        del request
        return PlainTextResponse(
            "x",
            headers={"Cache-Control": "private, no-cache", "Content-Security-Policy": "sandbox"},
        )

    app = Starlette(routes=[Route("/logo", logo)])
    app.add_middleware(SecurityHeadersMiddleware, hsts=False, docs_enabled=False)
    response = TestClient(app).get("/logo")
    assert response.headers["cache-control"] == "private, no-cache"
    assert response.headers["content-security-policy"] == "sandbox"
    assert response.headers["x-content-type-options"] == "nosniff"


# --------------------------------------------------------------------------- gövde sınırı


def test_declared_oversize_body_is_refused_with_envelope_cors_and_headers() -> None:
    response = local_client().post(
        LOGIN,
        content=b"x" * (LIMIT + 1),
        headers={"Content-Type": "application/json", "Origin": ORIGIN},
    )
    body = response.json()
    assert response.status_code == 413
    assert body["success"] is False
    assert body["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert body["meta"]["request_id"] == response.headers["X-Request-ID"]
    assert response.headers["access-control-allow-origin"] == ORIGIN  # tarayıcı okuyabilsin
    assert_hardened(response.headers)


def test_streamed_oversize_body_is_cut_while_reading() -> None:
    def chunks() -> Iterator[bytes]:
        for _ in range(11):
            yield b"x" * 100_000  # Content-Length yok (chunked)

    response = local_client().post(
        LOGIN, content=chunks(), headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_body_at_the_limit_reaches_the_endpoint() -> None:
    # Tam sınırda: geçer, uç kendi doğrulamasını yapar (geçersiz JSON -> 422, 413 değil).
    response = local_client().post(
        LOGIN, content=b"x" * LIMIT, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422


def test_body_limit_is_configurable() -> None:
    client = local_client(max_request_body_bytes=MAX_LOGO_BYTES)
    response = client.post(
        LOGIN, content=b"x" * (MAX_LOGO_BYTES + 1), headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413


@pytest.mark.parametrize("bad", [0, MAX_LOGO_BYTES - 1, 10 * 1024 * 1024 + 1])
def test_body_limit_range_keeps_logo_upload_possible(bad: int) -> None:
    with pytest.raises(ValidationError, match="MAX_REQUEST_BODY_BYTES"):
        settings_for("local", mfa_enabled=False, max_request_body_bytes=bad)


def test_default_body_limit_is_one_mebibyte() -> None:
    assert settings_for("local", mfa_enabled=False).max_request_body_bytes == LIMIT
