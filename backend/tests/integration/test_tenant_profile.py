"""Şirket profili ve logo uç noktaları: gerçek SQL Server + HTTP.

Odak: yetki (yalnız ADMIN yazar), tenant izolasyonu, yükleme sınırları (akış halinde de), güvenlik
başlıkları, denetim kaydında logo BAYTI olmaması ve `logo_data`'nın gereksiz yere yüklenmemesi.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.context import RequestContext, Role
from app.core.db import get_engine
from app.core.errors import AppError, ErrorCode
from app.core.logo import MAX_LOGO_BYTES
from app.schemas.tenant import TenantUpdate
from app.services.tenant_service import TenantService
from tests.image_samples import GOOD_SVG, make_jpeg, make_png
from tests.integration.api_helpers import login_headers
from tests.integration.conftest import Account
from tests.integration.sql_helpers import scalar

TENANT = "/api/v1/tenant"
LOGO = "/api/v1/tenant/logo"
AccountFactory = Callable[..., Account]

PNG = make_png()
JPEG = make_jpeg()
SVG = GOOD_SVG.encode()


def _data(response: Any) -> Any:
    return response.json()["data"]


def _upload(
    client: TestClient, headers: dict[str, str], body: bytes | Iterator[bytes], kind: str | None
) -> Any:
    request_headers = dict(headers)
    if kind is not None:
        request_headers["Content-Type"] = kind
    return client.post(LOGO, content=body, headers=request_headers)


def _audit(engine: Engine, tenant_id: int, action: str) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT changes FROM audit_log WHERE tenant_id = :t AND action = :a ORDER BY id"),
            {"t": tenant_id, "a": action},
        ).scalars()
        return [json.loads(row) if row else {} for row in rows]


def _admin_and_other(
    client: TestClient, create_account: AccountFactory, other_role: str = "OPERATOR"
) -> tuple[Account, dict[str, str], dict[str, str]]:
    admin = create_account(role="ADMIN")
    other = create_account(role=other_role, tenant_id=admin.tenant_id)
    return admin, login_headers(client, admin), login_headers(client, other)


# ============================================================================== profil


class TestProfile:
    @pytest.mark.parametrize("role", ["ADMIN", "OPERATOR", "FINANCE", "DISPATCHER", "VIEWER"])
    def test_every_role_can_read_own_company(
        self, client: TestClient, create_account: AccountFactory, role: str
    ) -> None:
        account = create_account(role=role)
        response = client.get(TENANT, headers=login_headers(client, account))
        assert response.status_code == 200, response.text
        profile = _data(response)
        assert profile["title"].startswith("Test Şirketi")
        assert (profile["tax_office"], profile["tax_number"]) == ("Test VD", "1234567890")
        assert profile["has_logo"] is False
        assert profile["logo_updated_at"] is None
        assert profile["default_vat_rate"] == "0.2000"  # para/oran JSON'da string (float değil)
        assert profile["default_withholding_rate"] == "0.2000"
        # iç alanlar ve ham logo dışarı sızmaz
        assert {"id", "tenant_id", "logo_data", "is_active"}.isdisjoint(profile)

    def test_each_tenant_sees_only_its_own_profile(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        a, b = create_account(role="ADMIN"), create_account(role="ADMIN")
        title_a = _data(client.get(TENANT, headers=login_headers(client, a)))["title"]
        title_b = _data(client.get(TENANT, headers=login_headers(client, b)))["title"]
        assert title_a != title_b
        assert title_a.endswith(a.email.split("-")[1].split("@")[0])

    def test_unauthenticated_is_401(self, client: TestClient) -> None:
        for call in (
            lambda: client.get(TENANT),
            lambda: client.patch(TENANT, json={}),
            lambda: client.get(LOGO),
            lambda: client.post(LOGO, content=PNG, headers={"Content-Type": "image/png"}),
            lambda: client.delete(LOGO),
        ):
            assert call().status_code == 401

    @pytest.mark.parametrize("role", ["OPERATOR", "FINANCE", "DISPATCHER", "VIEWER"])
    def test_only_admin_may_change_the_company(
        self, client: TestClient, create_account: AccountFactory, role: str
    ) -> None:
        headers = login_headers(client, create_account(role=role))
        response = client.patch(TENANT, json={"title": "Ele Geçirildi"}, headers=headers)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "FORBIDDEN"

    def test_admin_updates_partially_and_it_is_audited(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin = create_account(role="ADMIN")
        headers = login_headers(client, admin)
        before = _data(client.get(TENANT, headers=headers))

        response = client.patch(
            TENANT,
            json={
                "title": "Yeni Unvan A.Ş.",
                "phone": "0262 555 00 00",
                "default_vat_rate": "0.1000",
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        after = _data(response)
        assert (after["title"], after["phone"], after["default_vat_rate"]) == (
            "Yeni Unvan A.Ş.",
            "0262 555 00 00",
            "0.1000",
        )
        # Gönderilmeyenler değişmedi
        assert after["tax_office"] == before["tax_office"]
        assert after["address"] == before["address"]
        assert after["default_withholding_rate"] == before["default_withholding_rate"]

        rows = _audit(engine, admin.tenant_id, "TENANT_PROFILE_UPDATED")
        assert len(rows) == 1
        assert set(rows[0]) == {"title", "phone", "default_vat_rate"}  # yalnız değişenler
        assert rows[0]["default_vat_rate"] == {"old": "0.2000", "new": "0.1000"}

    def test_noop_update_writes_no_audit(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin = create_account(role="ADMIN")
        headers = login_headers(client, admin)
        same = _data(client.get(TENANT, headers=headers))["title"]
        assert client.patch(TENANT, json={"title": same}, headers=headers).status_code == 200
        assert _audit(engine, admin.tenant_id, "TENANT_PROFILE_UPDATED") == []

    def test_phone_null_clears_but_required_fields_cannot_be_null(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        client.patch(TENANT, json={"phone": "0212"}, headers=headers)
        cleared = client.patch(TENANT, json={"phone": None}, headers=headers)
        assert _data(cleared)["phone"] is None
        for field in ("title", "tax_office", "tax_number", "address", "default_vat_rate"):
            response = client.patch(TENANT, json={field: None}, headers=headers)
            assert response.status_code == 422, field

    @pytest.mark.parametrize(
        "body",
        [
            {"tax_number": "123"},
            {"tax_number": "12345abcde"},
            {"title": ""},
            {"title": "x" * 201},
            {"default_vat_rate": "1.5"},
            {"default_vat_rate": "-0.1"},
            {"default_withholding_rate": "0.12345"},  # fazla ondalık: yuvarlanmaz, reddedilir
            {"code": "HACK"},  # kimlik değiştirilemez
            {"is_active": False},  # hesap durumu değiştirilemez
            {"tenant_id": 1},
        ],
    )
    def test_invalid_or_forbidden_fields_are_422(
        self, client: TestClient, create_account: AccountFactory, body: dict[str, Any]
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        assert client.patch(TENANT, json=body, headers=headers).status_code == 422, body

    def test_code_and_activity_really_unchanged(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin = create_account(role="ADMIN")
        headers = login_headers(client, admin)
        client.patch(TENANT, json={"code": "HACK", "is_active": False}, headers=headers)
        row = scalar(engine, "SELECT code FROM tenants WHERE id = :t", t=admin.tenant_id)
        assert row != "HACK"
        assert scalar(engine, "SELECT is_active FROM tenants WHERE id = :t", t=admin.tenant_id) == 1

    def test_change_affects_only_own_tenant(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        a, b = create_account(role="ADMIN"), create_account(role="ADMIN")
        headers_b = login_headers(client, b)
        before = _data(client.get(TENANT, headers=headers_b))
        client.patch(TENANT, json={"title": "Sadece A"}, headers=login_headers(client, a))
        assert _data(client.get(TENANT, headers=headers_b)) == before


# ============================================================================== logo


class TestLogoLifecycle:
    def test_upload_download_roundtrip_with_security_headers(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, operator_h = _admin_and_other(client, create_account)

        uploaded = _upload(client, admin_h, PNG, "image/png")
        assert uploaded.status_code == 200, uploaded.text
        assert _data(uploaded)["has_logo"] is True
        assert _data(uploaded)["logo_updated_at"] is not None

        # Şirketin HER çalışanı (yalnız admin değil) logoyu görebilir: arayüz herkes için çizer.
        for headers in (admin_h, operator_h):
            download = client.get(LOGO, headers=headers)
            assert download.status_code == 200
            assert download.content == PNG  # bayt bayt aynı
            assert download.headers["content-type"] == "image/png"

        h = client.get(LOGO, headers=admin_h).headers
        assert h["x-content-type-options"] == "nosniff"
        assert "sandbox" in h["content-security-policy"]
        assert "default-src 'none'" in h["content-security-policy"]
        assert h["cache-control"] == "private, no-cache"  # paylaşımlı önbellek (proxy) tutmasın
        assert h["etag"].startswith('"') and len(h["etag"]) > 10
        # Profilde de görünür
        assert _data(client.get(TENANT, headers=operator_h))["has_logo"] is True

    @pytest.mark.parametrize(
        ("kind", "body"),
        [("image/png", PNG), ("image/jpeg", JPEG), ("image/svg+xml", SVG)],
    )
    def test_all_three_formats_roundtrip(
        self, client: TestClient, create_account: AccountFactory, kind: str, body: bytes
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        assert _upload(client, headers, body, kind).status_code == 200
        download = client.get(LOGO, headers=headers)
        assert (download.content, download.headers["content-type"].split(";")[0]) == (body, kind)

    def test_content_type_parameters_and_case_are_tolerated(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        assert _upload(client, headers, PNG, "IMAGE/PNG; charset=binary").status_code == 200

    def test_etag_revalidation_returns_304_without_body(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        _upload(client, headers, PNG, "image/png")
        first = client.get(LOGO, headers=headers)
        etag = first.headers["etag"]

        cached = client.get(LOGO, headers={**headers, "If-None-Match": etag})
        assert cached.status_code == 304
        assert cached.content == b""
        assert cached.headers["etag"] == etag
        assert "nosniff" in cached.headers["x-content-type-options"]

        # Logo değişince ETag de değişir; eski ETag artık 200 + yeni içerik döndürür
        _upload(client, headers, SVG, "image/svg+xml")
        stale = client.get(LOGO, headers={**headers, "If-None-Match": etag})
        assert stale.status_code == 200
        assert stale.content == SVG
        assert stale.headers["etag"] != etag

    def test_replace_overwrites_and_each_change_is_audited_without_bytes(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin = create_account(role="ADMIN")
        headers = login_headers(client, admin)
        _upload(client, headers, SVG, "image/svg+xml")
        _upload(client, headers, PNG, "image/png")

        assert client.get(LOGO, headers=headers).content == PNG  # sonuncu kazanır
        rows = _audit(engine, admin.tenant_id, "TENANT_LOGO_CHANGED")
        assert len(rows) == 2
        assert rows[0]["content_type"]["new"] == "image/svg+xml"
        assert rows[1]["content_type"]["new"] == "image/png"
        assert rows[1]["size_bytes"]["new"] == len(PNG)  # sayı olarak (JSON int)
        # Denetim kaydında logo İÇERİĞİ yok: yalnız tür, boyut, kısa özet
        raw = json.dumps(rows)
        assert "<svg" not in raw and "PNG" not in raw and "iVBOR" not in raw
        assert len(rows[1]["sha256"]["new"]) == 16
        # BEYAZ LİSTE: yalnız bu alanlar yazılabilir. Yeni bir alan (örn. ham bayt, hex, base64)
        # eklenirse bu test kırılır; "içerik sızdı mı" diye metin aramaktan daha sağlamdır.
        assert set(rows[1]) == {"operation", "content_type", "size_bytes", "sha256"}
        assert PNG.hex()[:24] not in raw
        assert all(len(str(v["new"])) <= 32 for v in rows[1].values())

    def test_delete_is_idempotent_and_audited_once(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin = create_account(role="ADMIN")
        headers = login_headers(client, admin)

        nothing = client.delete(LOGO, headers=headers)  # hiç logo yokken
        assert nothing.status_code == 200
        assert _audit(engine, admin.tenant_id, "TENANT_LOGO_CHANGED") == []

        _upload(client, headers, PNG, "image/png")
        removed = client.delete(LOGO, headers=headers)
        assert _data(removed)["has_logo"] is False
        assert client.get(LOGO, headers=headers).status_code == 404
        assert client.delete(LOGO, headers=headers).status_code == 200  # tekrar: hata yok

        rows = _audit(engine, admin.tenant_id, "TENANT_LOGO_CHANGED")
        assert [r.get("operation", {}).get("new") for r in rows] == ["set", "cleared"]

    def test_download_without_logo_is_404(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        response = client.get(LOGO, headers=headers)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "NOT_FOUND"

    def test_logos_are_isolated_between_tenants(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        a = login_headers(client, create_account(role="ADMIN"))
        b = login_headers(client, create_account(role="ADMIN"))
        _upload(client, a, PNG, "image/png")

        assert client.get(LOGO, headers=b).status_code == 404  # B'nin logosu yok; A'nınkini GÖRMEZ
        assert _data(client.get(TENANT, headers=b))["has_logo"] is False
        _upload(client, b, SVG, "image/svg+xml")
        assert client.get(LOGO, headers=a).content == PNG  # A'nınki B'den etkilenmedi
        assert client.get(LOGO, headers=b).content == SVG
        client.delete(LOGO, headers=b)
        assert client.get(LOGO, headers=a).status_code == 200  # B'nin silmesi A'yı etkilemez

    @pytest.mark.parametrize("role", ["OPERATOR", "FINANCE", "DISPATCHER", "VIEWER"])
    def test_only_admin_may_upload_or_delete(
        self, client: TestClient, create_account: AccountFactory, role: str
    ) -> None:
        _, admin_h, other_h = _admin_and_other(client, create_account, role)
        _upload(client, admin_h, PNG, "image/png")

        assert _upload(client, other_h, SVG, "image/svg+xml").status_code == 403
        assert client.delete(LOGO, headers=other_h).status_code == 403
        assert client.get(LOGO, headers=admin_h).content == PNG  # dokunulmadı
        assert client.get(LOGO, headers=other_h).status_code == 200  # ama okuyabilir


class TestUploadValidation:
    @pytest.mark.parametrize(
        "kind", [None, "", "text/plain", "image/gif", "image/webp", "application/json"]
    )
    def test_unsupported_or_missing_content_type(
        self, client: TestClient, create_account: AccountFactory, kind: str | None
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        response = _upload(client, headers, PNG, kind)
        assert response.status_code == 422, kind
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"

    def test_declared_type_must_match_content(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        assert _upload(client, headers, JPEG, "image/png").status_code == 422
        assert _upload(client, headers, PNG, "image/jpeg").status_code == 422
        assert (
            _upload(
                client, headers, b"<html><script>alert(1)</script></html>", "image/svg+xml"
            ).status_code
            == 422
        )
        assert (
            _upload(client, headers, b"MZ\x90\x00 portable executable", "image/png").status_code
            == 422
        )

    def test_malicious_svg_is_rejected_with_field_detail(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        evil = (
            b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><script>x()</script></svg>'
        )
        response = _upload(client, headers, evil, "image/svg+xml")
        assert response.status_code == 422
        detail = response.json()["error"]["details"][0]
        assert (detail["field"], detail["rule"]) == ("logo", "invalid_logo")
        assert client.get(LOGO, headers=headers).status_code == 404  # kaydedilmedi

    def test_empty_body_is_422(self, client: TestClient, create_account: AccountFactory) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        assert _upload(client, headers, b"", "image/png").status_code == 422

    def test_size_limit_is_exact(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """512 KB tam sınırda kabul (DB CHECK de aynı sınır), 1 bayt fazlada ret."""
        account = create_account(role="ADMIN")
        headers = login_headers(client, account)

        at_limit = PNG + b"\x00" * (MAX_LOGO_BYTES - len(PNG))
        assert len(at_limit) == MAX_LOGO_BYTES
        assert _upload(client, headers, at_limit, "image/png").status_code == 200
        stored = scalar(
            engine,
            "SELECT DATALENGTH(logo_data) FROM tenants WHERE id = :t",
            t=account.tenant_id,
        )
        assert stored == MAX_LOGO_BYTES

        over = PNG + b"\x00" * (MAX_LOGO_BYTES - len(PNG) + 1)
        response = _upload(client, headers, over, "image/png")
        assert response.status_code == 422
        assert "512 KB" in response.json()["error"]["message"]
        assert client.get(LOGO, headers=headers).content == at_limit  # eski logo korundu

    def test_oversized_streamed_body_without_content_length_is_cut_off(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """Content-Length yoksa (chunked) bile sınır aşılınca reddedilir; 500 yok."""
        headers = login_headers(client, create_account(role="ADMIN"))

        def post(chunk_count: int) -> Response:
            chunks = [PNG] + [b"\x00" * 65536] * chunk_count

            def generate() -> Iterator[bytes]:
                yield from chunks

            return client.post(
                LOGO, content=generate(), headers={**headers, "Content-Type": "image/png"}
            )

        # 512 KB < ~650 KB < 1 MiB: logo ucunun kendi sınırı keser.
        logo_limit = post(10)
        assert logo_limit.status_code == 422, logo_limit.status_code
        assert "512 KB" in logo_limit.json()["error"]["message"]
        # ~2.6 MB: genel gövde sınırı (1 MiB) keser. Test istemcisi gövdeyi tek mesajda iletir;
        # gerçek parça parça okumada erken kesilme `test_streamed_oversize_stops_reading_early`'de.
        too_big = post(40)
        assert too_big.status_code == 413, too_big.status_code
        assert too_big.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"

    def test_huge_declared_length_is_rejected_before_reading(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        # Logo sınırı (512 KB) ile genel gövde sınırı (1 MiB) arası: logo ucu 422 döner.
        response = _upload(client, headers, b"\x00" * (MAX_LOGO_BYTES * 3 // 2), "image/png")
        assert response.status_code == 422
        # Genel sınırın üstü: istek uca hiç ulaşmaz, 413 (E adımı, FILE-01).
        response = _upload(client, headers, b"\x00" * (MAX_LOGO_BYTES * 3), "image/png")
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"

    def test_failed_upload_keeps_existing_logo(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        _upload(client, headers, PNG, "image/png")
        assert _upload(client, headers, b"<svg onload='x'/>", "image/svg+xml").status_code == 422
        assert client.get(LOGO, headers=headers).content == PNG

    def test_forbidden_user_cannot_make_the_server_read_a_large_body(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """Yetki, gövde okunmadan ÖNCE kontrol edilir: izinsiz kullanıcı 403 alır (422 değil)."""
        headers = login_headers(client, create_account(role="OPERATOR"))
        response = _upload(client, headers, b"\x00" * (MAX_LOGO_BYTES * 2), "image/png")
        assert response.status_code == 403


# ============================================================================== performans / DB


class TestStorage:
    def test_logo_binary_is_not_loaded_unless_asked(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """`deferred`: profil okumak ve giriş yapmak 512 KB'lık ikili veriyi TAŞIMAMALI."""
        account = create_account(role="ADMIN")
        headers = login_headers(client, account)
        _upload(client, headers, PNG, "image/png")

        statements: list[str] = []

        def capture(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
            statements.append(statement)

        app_engine = get_engine()  # uygulamanın havuzu (testlerin `engine` havuzu değil)
        event.listen(app_engine, "before_cursor_execute", capture)
        try:
            client.get(TENANT, headers=headers)
            profile_sql = " ".join(statements)
            statements.clear()
            login_headers(client, account)  # giriş de tenant'ı okur
            login_sql = " ".join(statements)
            statements.clear()
            client.get(LOGO, headers=headers)
            logo_sql = " ".join(statements)
        finally:
            event.remove(app_engine, "before_cursor_execute", capture)

        assert "logo_data" not in profile_sql, "profil okuması logo baytlarını da çekti"
        assert "logo_data" not in login_sql, "giriş logo baytlarını da çekti"
        assert "logo_data" in logo_sql  # logo istenince tabii ki okunur

    def test_database_rejects_bad_logo_even_if_the_api_is_bypassed(
        self, engine: Engine, create_account: AccountFactory
    ) -> None:
        """CK_tenants_logo: ikinci savunma (ham SQL ile API atlansa bile)."""
        account = create_account(role="ADMIN")
        bad_updates = [
            "UPDATE tenants SET logo_data = 0x89504E47, logo_content_type = 'text/html', "
            "logo_updated_at = SYSUTCDATETIME() WHERE id = :t",
            "UPDATE tenants SET logo_data = 0x89504E47 WHERE id = :t",  # tür ve zaman yok
            "UPDATE tenants SET logo_content_type = 'image/png' WHERE id = :t",  # veri yok
            "UPDATE tenants SET logo_data = 0x, logo_content_type = 'image/png', "
            "logo_updated_at = SYSUTCDATETIME() WHERE id = :t",  # boş
        ]
        for sql in bad_updates:
            with engine.connect() as connection:
                transaction = connection.begin()
                try:
                    with pytest.raises(DBAPIError) as caught:
                        connection.execute(text(sql), {"t": account.tenant_id})
                    assert "CK_tenants_logo" in str(caught.value.orig), sql
                finally:
                    transaction.rollback()


# ============================================================================== servis ve ham ASGI


class TestServiceLevelDefence:
    """BR-SEC-03: izin endpoint'te VE serviste doğrulanır. Endpoint atlansa bile servis reddeder."""

    @pytest.mark.parametrize("role", [Role.OPERATOR, Role.FINANCE, Role.DISPATCHER, Role.VIEWER])
    def test_service_refuses_writes_without_user_manage(
        self, engine: Engine, create_account: AccountFactory, role: Role
    ) -> None:
        account = create_account(role=role.value)
        ctx = RequestContext(account.user_id, account.tenant_id, role, account.email, "T")
        with Session(engine, expire_on_commit=False) as session:
            service = TenantService(session)
            with pytest.raises(AppError) as caught:
                service.set_logo(ctx, "image/png", PNG)
            assert caught.value.code is ErrorCode.FORBIDDEN
            with pytest.raises(AppError):
                service.clear_logo(ctx)
            with pytest.raises(AppError):
                service.update_profile(ctx, TenantUpdate(title="x"))
            assert service.get_profile(ctx).has_logo is False  # okuma serbest


def _asgi_post_logo(
    app: Any, token_header: str, chunks: list[bytes], declared_length: int | None
) -> tuple[int, int, str]:
    """Uygulamayı HAM ASGI ile çağırır. (durum kodu, uygulamanın okuduğu parça sayısı, gövde).

    TestClient gövdeyi baştan okur ve 'sunucu ne kadar okudu' görülemez; burada `receive` parça
    sayar. Böylece 'sınır aşılınca okumayı bırakır' iddiası ÖLÇÜLEBİLİR.
    """
    import asyncio

    reads = 0
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        nonlocal reads
        if reads >= len(chunks):
            return {"type": "http.request", "body": b"", "more_body": False}
        chunk = chunks[reads]
        reads += 1
        return {"type": "http.request", "body": chunk, "more_body": reads < len(chunks)}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    headers = [
        (b"host", b"testserver"),
        (b"authorization", token_header.encode()),
        (b"content-type", b"image/png"),
    ]
    if declared_length is not None:
        headers.append((b"content-length", str(declared_length).encode()))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": LOGO,
        "raw_path": LOGO.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }
    asyncio.run(app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return int(start["status"]), reads, body.decode()


class TestRawBodyHandling:
    def test_declared_oversize_is_rejected_without_reading_the_body(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        # Bildirilen boyut logo sınırını aşıyor (genel sınırın altında): logo ucu okumadan 422.
        status, reads, body = _asgi_post_logo(
            client.app, headers["Authorization"], [b"\x00" * 65536] * 100, MAX_LOGO_BYTES * 3 // 2
        )
        assert status == 422, body
        assert reads == 0, f"başlık boyutu aşıyordu ama gövde {reads} parça okundu"
        # Genel sınırı aşıyor: ara katman okumadan 413.
        status, reads, body = _asgi_post_logo(
            client.app, headers["Authorization"], [b"\x00" * 65536] * 100, MAX_LOGO_BYTES * 20
        )
        assert status == 413, body
        assert reads == 0, f"başlık boyutu aşıyordu ama gövde {reads} parça okundu"

    def test_streamed_oversize_stops_reading_early(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """Content-Length YOK (chunked): sınır aşılınca kalan parçalar OKUNMAMALI."""
        headers = login_headers(client, create_account(role="ADMIN"))
        chunk = 65536
        chunks = [b"\x00" * chunk] * 200  # ~13 MB sunuluyor
        status, reads, body = _asgi_post_logo(client.app, headers["Authorization"], chunks, None)

        assert status == 422, body
        limit_chunks = MAX_LOGO_BYTES // chunk + 1  # sınırı aşan ilk parça dahil
        assert reads <= limit_chunks + 1, (
            f"{reads}/{len(chunks)} parça okundu (sınır ~{limit_chunks})"
        )
        assert reads < len(chunks) // 10  # 13 MB'ın tamamı belleğe alınmadı

    def test_valid_upload_through_raw_asgi_works(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """Pozitif kontrol: ham ASGI yolu geçerli yüklemeyi başarıyla işler."""
        headers = login_headers(client, create_account(role="ADMIN"))
        status, reads, _ = _asgi_post_logo(client.app, headers["Authorization"], [PNG], len(PNG))
        assert status == 200
        assert reads >= 1
