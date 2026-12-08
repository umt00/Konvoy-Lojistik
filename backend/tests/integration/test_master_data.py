"""Kart uç noktaları (firma, araç, şoför): gerçek SQL Server + HTTP.

Kapsanan kurallar: AT-01 (tenant izolasyonu), BR-SEC-02 (başka tenant -> 404), BR-SEC-03 (izin
matrisi), BR-SEC-04 (denetim izi), BR-JOB-07 (plaka), KVKK (şoför TCKN maskeleme), PATCH semantiği.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tests.integration.api_helpers import login_headers
from tests.integration.conftest import Account
from tests.integration.sql_helpers import scalar

PARTIES = "/api/v1/parties"
VEHICLES = "/api/v1/vehicles"
DRIVERS = "/api/v1/drivers"

AccountFactory = Callable[..., Account]


def _data(response: Any) -> Any:
    return response.json()["data"]


def _audit_rows(
    engine: Engine, tenant_id: int, action: str, entity_id: int
) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT actor_user_id, changes FROM audit_log "
                "WHERE tenant_id = :t AND action = :a AND entity_id = :e"
            ),
            {"t": tenant_id, "a": action, "e": entity_id},
        ).all()
    return [{"actor": r[0], "changes": json.loads(r[1]) if r[1] else None} for r in rows]


def _make_party(client: TestClient, headers: dict[str, str], **overrides: Any) -> dict[str, Any]:
    body = {"name": "Gebze Çimento A.Ş.", "is_customer": True, **overrides}
    response = client.post(PARTIES, json=body, headers=headers)
    assert response.status_code == 201, response.text
    return dict(_data(response))


# ============================================================================== firma


class TestParties:
    def test_create_get_list_and_audit(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        account = create_account(role="OPERATOR")
        headers = login_headers(client, account)

        created = _make_party(
            client,
            headers,
            tax_number="1234567890",
            address="Gebze OSB",
            province_code=41,
            district_id=1338,
            email="info@gebze.example",
            is_shipper=True,
        )
        assert created["id"] > 0
        assert (created["is_customer"], created["is_shipper"], created["is_receiver"]) == (
            True,
            True,
            False,
        )
        assert created["withholding_applies"] is True  # OQ-04 varsayılanı
        assert created["is_active"] is True
        assert "tenant_id" not in created  # iç alan dışarı sızmaz

        fetched = client.get(f"{PARTIES}/{created['id']}", headers=headers)
        assert fetched.status_code == 200
        assert _data(fetched) == created

        listing = client.get(PARTIES, headers=headers).json()
        assert [p["id"] for p in listing["data"]] == [created["id"]]
        assert listing["meta"]["total"] == 1
        assert (listing["meta"]["page"], listing["meta"]["page_size"]) == (1, 50)

        # BR-SEC-04: kim oluşturdu, denetim kaydında
        rows = _audit_rows(engine, account.tenant_id, "PARTY_CREATED", created["id"])
        assert len(rows) == 1
        assert rows[0]["actor"] == account.user_id
        assert rows[0]["changes"]["name"]["new"] == "Gebze Çimento A.Ş."

    def test_blank_optional_fields_become_null(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="OPERATOR"))
        created = _make_party(client, headers, tax_number="", address="  ", email="")
        assert (created["tax_number"], created["address"], created["email"]) == (None, None, None)

    @pytest.mark.parametrize("bad", ["123", "12345678901234", "12345abcde", "1234 567890"])
    def test_invalid_tax_number_is_422(
        self, client: TestClient, create_account: AccountFactory, bad: str
    ) -> None:
        headers = login_headers(client, create_account(role="OPERATOR"))
        response = client.post(PARTIES, json={"name": "X", "tax_number": bad}, headers=headers)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"

    def test_duplicate_tax_number_is_422_per_tenant_but_allowed_across_tenants(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        a = login_headers(client, create_account(role="OPERATOR"))
        b = login_headers(client, create_account(role="OPERATOR"))
        _make_party(client, a, tax_number="9876543210")

        duplicate = client.post(
            PARTIES,
            json={"name": "Aynı VKN", "tax_number": "9876543210", "is_customer": True},
            headers=a,
        )
        assert duplicate.status_code == 422
        detail = duplicate.json()["error"]["details"][0]
        assert (detail["field"], detail["rule"]) == ("tax_number", "unique")

        # Başka şirkette aynı VKN serbest (benzersizlik tenant içindir)
        other = client.post(
            PARTIES,
            json={"name": "Diğer", "tax_number": "9876543210", "is_customer": True},
            headers=b,
        )
        assert other.status_code == 201

    def test_tenant_id_in_body_is_rejected_not_ignored(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """PROJECT_SOURCE kural 4: tenant_id istekten ASLA okunmaz. Sessiz yok sayma da yok: 422."""
        account = create_account(role="OPERATOR")
        headers = login_headers(client, account)
        response = client.post(PARTIES, json={"name": "X", "tenant_id": 1}, headers=headers)
        assert response.status_code == 422

    def test_at01_tenant_isolation(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        a = login_headers(client, create_account(role="OPERATOR"))
        b = login_headers(client, create_account(role="OPERATOR"))
        party = _make_party(client, a, name="Sadece A'nın")

        assert client.get(f"{PARTIES}/{party['id']}", headers=b).status_code == 404
        assert (
            client.patch(
                f"{PARTIES}/{party['id']}", json={"name": "Ele geçirildi"}, headers=b
            ).status_code
            == 404
        )
        # 404 gövdesi "var ama senin değil" demez: bulunmayan kayıtla BİREBİR aynı
        missing = client.get(f"{PARTIES}/999999999", headers=b)
        foreign = client.get(f"{PARTIES}/{party['id']}", headers=b)
        assert foreign.json()["error"]["code"] == missing.json()["error"]["code"] == "NOT_FOUND"
        assert foreign.json()["error"]["message"] == missing.json()["error"]["message"]

        assert client.get(PARTIES, headers=b).json()["data"] == []
        # A'nın kaydı etkilenmedi
        assert _data(client.get(f"{PARTIES}/{party['id']}", headers=a))["name"] == "Sadece A'nın"

    def test_patch_semantics_omitted_unchanged_null_clears(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        account = create_account(role="OPERATOR")
        headers = login_headers(client, account)
        party = _make_party(client, headers, province_code=6, phone="0312")

        # Gönderilmeyen alanlar değişmez
        patched = _data(
            client.patch(f"{PARTIES}/{party['id']}", json={"province_code": 35}, headers=headers)
        )
        assert (patched["province_name"], patched["phone"], patched["name"]) == (
            "İzmir",
            "0312",
            party["name"],
        )

        # null = temizle
        cleared = _data(
            client.patch(f"{PARTIES}/{party['id']}", json={"phone": None}, headers=headers)
        )
        assert cleared["phone"] is None

        # Zorunlu alana null: 422
        for required in ("name", "is_active", "is_customer"):
            response = client.patch(
                f"{PARTIES}/{party['id']}", json={required: None}, headers=headers
            )
            assert response.status_code == 422, required

        # Denetim: yalnız DEĞİŞEN alanlar yazılır
        rows = _audit_rows(engine, account.tenant_id, "PARTY_UPDATED", party["id"])
        assert [set(r["changes"]) for r in rows] == [{"province_code"}, {"phone"}]

    def test_noop_patch_writes_no_audit_row(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        account = create_account(role="OPERATOR")
        headers = login_headers(client, account)
        party = _make_party(client, headers, province_code=6)
        response = client.patch(
            f"{PARTIES}/{party['id']}", json={"province_code": 6}, headers=headers
        )
        assert response.status_code == 200
        assert _audit_rows(engine, account.tenant_id, "PARTY_UPDATED", party["id"]) == []

    def test_soft_deactivate_keeps_record_and_filters(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="OPERATOR"))
        keep = _make_party(client, headers, name="Aktif Firma")
        gone = _make_party(client, headers, name="Pasif Firma")
        client.patch(f"{PARTIES}/{gone['id']}", json={"is_active": False}, headers=headers)

        def ids(query: str) -> set[int]:
            return {
                p["id"] for p in client.get(f"{PARTIES}{query}", headers=headers).json()["data"]
            }

        assert ids("") == {keep["id"], gone["id"]}  # silinmez, listede kalır
        assert ids("?is_active=true") == {keep["id"]}
        assert ids("?is_active=false") == {gone["id"]}

    def test_search_role_filter_and_pagination(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="OPERATOR"))
        customer = _make_party(client, headers, name="Alfa Müşteri", is_customer=True)
        shipper = _make_party(
            client, headers, name="Beta Gönderen", is_customer=False, is_shipper=True
        )
        receiver = _make_party(
            client, headers, name="Gama Alıcı", is_customer=False, is_receiver=True
        )

        def ids(query: str) -> list[int]:
            return [
                p["id"] for p in client.get(f"{PARTIES}{query}", headers=headers).json()["data"]
            ]

        assert ids("?role=customer") == [customer["id"]]
        assert ids("?role=shipper") == [shipper["id"]]
        assert ids("?role=receiver") == [receiver["id"]]
        assert ids("?q=gönderen") == [
            shipper["id"]
        ]  # büyük/küçük harf duyarsız (Turkish_100_CI_AS)

        # Sıralama ada göre, sayfalama doğru
        page1 = client.get(f"{PARTIES}?page=1&page_size=2", headers=headers).json()
        page2 = client.get(f"{PARTIES}?page=2&page_size=2", headers=headers).json()
        assert [p["name"] for p in page1["data"]] == ["Alfa Müşteri", "Beta Gönderen"]
        assert [p["name"] for p in page2["data"]] == ["Gama Alıcı"]
        assert page1["meta"]["total"] == page2["meta"]["total"] == 3

    def test_search_escapes_like_wildcards(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """'%', '_' ve '[' SQL Server'da joker; kaçırılmazsa yanlış kayıtlar eşleşir.

        Her girdi, kaçışsız hâlde FARKLI (fazla) sonuç verecek şekilde seçilmiştir; böylece
        kaçış kaldırılırsa test kırılır.
        """
        headers = login_headers(client, create_account(role="OPERATOR"))
        percent = _make_party(client, headers, name="Yüzde %50 Ltd")
        _make_party(client, headers, name="Başka Firma")
        underscore = _make_party(client, headers, name="Alt_Çizgi A.Ş.")
        space = _make_party(client, headers, name="Alt Çizgi B A.Ş.")  # '_' joker olsaydı eşleşirdi
        bracket = _make_party(client, headers, name="Kutu [A] Ltd")

        def ids(q: str) -> set[int]:
            response = client.get(PARTIES, params={"q": q}, headers=headers)
            assert response.status_code == 200, f"q={q!r}: {response.text}"
            return {p["id"] for p in response.json()["data"]}

        # '%' joker olsaydı 'Y%50' -> 'Yüzde %50'yi eşler; literal olarak bu dizi YOK.
        assert ids("Y%50") == set()
        assert ids("%50") == {percent["id"]}  # literal '%50' var
        # '_' joker olsaydı 'Alt_Çizgi' iki firmayı da eşlerdi.
        assert ids("Alt_Çizgi") == {underscore["id"]}
        assert space["id"] not in ids("Alt_Çizgi")
        # '[A]' karakter sınıfı olsaydı içinde 'a' geçen HER firmayı eşlerdi.
        assert ids("[A]") == {bracket["id"]}
        assert ids("[") == {bracket["id"]}  # geçersiz kalıp hatası değil, literal arama

    def test_page_size_limit(self, client: TestClient, create_account: AccountFactory) -> None:
        headers = login_headers(client, create_account(role="OPERATOR"))
        assert client.get(f"{PARTIES}?page_size=101", headers=headers).status_code == 422
        assert client.get(f"{PARTIES}?page=0", headers=headers).status_code == 422


# ============================================================================== araç


class TestVehicles:
    def test_plate_is_normalized_and_returned_normalized(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="OPERATOR"))
        response = client.post(
            VEHICLES,
            json={
                "plate_number": " 34 abc-123 ",
                "vehicle_type": "TRACTOR",
                "ownership_type": "OWNED",
                "default_trailer_plate": "34 dr 456",
                "owner_title": "Kiralık Araç Sahibi Ltd.",
            },
            headers=headers,
        )
        assert response.status_code == 201, response.text
        vehicle = _data(response)
        assert vehicle["plate_number"] == "34ABC123"
        assert vehicle["default_trailer_plate"] == "34DR456"
        assert vehicle["owner_title"] == "Kiralık Araç Sahibi Ltd."

    @pytest.mark.parametrize("plate", ["34 ŞAB 123", "34 ABI 12ı", "", "34/ABC/123"])
    def test_invalid_plate_is_422(
        self, client: TestClient, create_account: AccountFactory, plate: str
    ) -> None:
        headers = login_headers(client, create_account(role="OPERATOR"))
        response = client.post(
            VEHICLES,
            json={"plate_number": plate, "vehicle_type": "TRUCK", "ownership_type": "OWNED"},
            headers=headers,
        )
        assert response.status_code == 422, plate

    def test_blank_trailer_is_null_and_bad_enum_is_422(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="OPERATOR"))
        ok = client.post(
            VEHICLES,
            json={
                "plate_number": "06AB123",
                "vehicle_type": "TRUCK",
                "ownership_type": "LEASED",
                "default_trailer_plate": "",
            },
            headers=headers,
        )
        assert ok.status_code == 201
        assert _data(ok)["default_trailer_plate"] is None
        bad = client.post(
            VEHICLES,
            json={"plate_number": "06AB124", "vehicle_type": "BOAT", "ownership_type": "OWNED"},
            headers=headers,
        )
        assert bad.status_code == 422

    def test_duplicate_plate_per_tenant_only(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        a = login_headers(client, create_account(role="OPERATOR"))
        b = login_headers(client, create_account(role="OPERATOR"))
        body = {"plate_number": "34 ABC 123", "vehicle_type": "TRUCK", "ownership_type": "OWNED"}
        assert client.post(VEHICLES, json=body, headers=a).status_code == 201

        # Aynı plaka, farklı yazım: normalize sonrası aynı -> reddedilir
        duplicate = client.post(VEHICLES, json={**body, "plate_number": "34-abc-123"}, headers=a)
        assert duplicate.status_code == 422
        detail = duplicate.json()["error"]["details"][0]
        assert (detail["field"], detail["rule"]) == ("plate_number", "unique")

        assert (
            client.post(VEHICLES, json=body, headers=b).status_code == 201
        )  # başka şirkette serbest

    def test_isolation_and_update_and_search(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        account = create_account(role="OPERATOR")
        a = login_headers(client, account)
        b = login_headers(client, create_account(role="OPERATOR"))
        vehicle = _data(
            client.post(
                VEHICLES,
                json={
                    "plate_number": "34ABC123",
                    "vehicle_type": "TRUCK",
                    "ownership_type": "OWNED",
                },
                headers=a,
            )
        )
        assert client.get(f"{VEHICLES}/{vehicle['id']}", headers=b).status_code == 404
        assert (
            client.patch(
                f"{VEHICLES}/{vehicle['id']}", json={"is_active": False}, headers=b
            ).status_code
            == 404
        )
        assert client.get(VEHICLES, headers=b).json()["data"] == []

        patched = client.patch(
            f"{VEHICLES}/{vehicle['id']}",
            json={"plate_number": "35 xyz 99", "owner_title": "Taşeron A.Ş."},
            headers=a,
        )
        assert _data(patched)["plate_number"] == "35XYZ99"
        assert [v["id"] for v in client.get(f"{VEHICLES}?q=taşeron", headers=a).json()["data"]] == [
            vehicle["id"]
        ]
        assert [v["id"] for v in client.get(f"{VEHICLES}?q=35xyz", headers=a).json()["data"]] == [
            vehicle["id"]
        ]
        rows = _audit_rows(engine, account.tenant_id, "VEHICLE_UPDATED", vehicle["id"])
        assert set(rows[0]["changes"]) == {"plate_number", "owner_title"}


# ============================================================================== şoför

TCKN = "12345678901"


class TestDrivers:
    def test_identity_number_is_write_only_and_masked(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """KVKK / D10: ham TCKN hiçbir yanıtta ve denetim kaydında YOK."""
        account = create_account(role="OPERATOR")
        headers = login_headers(client, account)

        created = client.post(
            DRIVERS,
            json={"full_name": "Ali Yılmaz", "identity_number": TCKN, "phone": "0532 000 00 00"},
            headers=headers,
        )
        assert created.status_code == 201, created.text
        driver = _data(created)
        assert driver["identity_number_masked"] == "*******8901"
        assert "identity_number" not in driver

        responses = [
            created.text,
            client.get(f"{DRIVERS}/{driver['id']}", headers=headers).text,
            client.get(DRIVERS, headers=headers).text,
            client.patch(f"{DRIVERS}/{driver['id']}", json={"phone": "0533"}, headers=headers).text,
        ]
        assert all(TCKN not in body for body in responses), "ham kimlik no bir yanıta sızdı"

        # Denetim kaydı: ham değer yok, yalnız 'dolu' işareti
        with engine.connect() as connection:
            leaked = connection.execute(
                text("SELECT COUNT(*) FROM audit_log WHERE tenant_id = :t AND changes LIKE :p"),
                {"t": account.tenant_id, "p": f"%{TCKN}%"},
            ).scalar_one()
        assert leaked == 0, "ham kimlik no denetim kaydına yazıldı"
        rows = _audit_rows(engine, account.tenant_id, "DRIVER_CREATED", driver["id"])
        assert rows[0]["changes"]["identity_number"]["new"] == "***"

    def test_identity_change_is_audited_without_values(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        account = create_account(role="OPERATOR")
        headers = login_headers(client, account)
        driver = _data(client.post(DRIVERS, json={"full_name": "Veli"}, headers=headers))
        assert driver["identity_number_masked"] is None

        updated = client.patch(
            f"{DRIVERS}/{driver['id']}", json={"identity_number": TCKN}, headers=headers
        )
        assert _data(updated)["identity_number_masked"] == "*******8901"
        rows = _audit_rows(engine, account.tenant_id, "DRIVER_UPDATED", driver["id"])
        assert rows[0]["changes"]["identity_number"] == {"old": None, "new": "***"}

        cleared = client.patch(
            f"{DRIVERS}/{driver['id']}", json={"identity_number": None}, headers=headers
        )
        assert _data(cleared)["identity_number_masked"] is None

    @pytest.mark.parametrize("bad", ["123", "1234567890a", "123456789012"])
    def test_invalid_identity_is_422(
        self, client: TestClient, create_account: AccountFactory, bad: str
    ) -> None:
        headers = login_headers(client, create_account(role="OPERATOR"))
        response = client.post(
            DRIVERS, json={"full_name": "X", "identity_number": bad}, headers=headers
        )
        assert response.status_code == 422

    def test_duplicate_identity_per_tenant(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        a = login_headers(client, create_account(role="OPERATOR"))
        b = login_headers(client, create_account(role="OPERATOR"))
        assert (
            client.post(
                DRIVERS, json={"full_name": "A", "identity_number": TCKN}, headers=a
            ).status_code
            == 201
        )
        duplicate = client.post(
            DRIVERS, json={"full_name": "B", "identity_number": TCKN}, headers=a
        )
        assert duplicate.status_code == 422
        assert duplicate.json()["error"]["details"][0]["field"] == "identity_number"
        assert TCKN not in duplicate.text  # hata mesajı da kimlik no sızdırmaz
        assert (
            client.post(
                DRIVERS, json={"full_name": "C", "identity_number": TCKN}, headers=b
            ).status_code
            == 201
        )

    def test_search_never_matches_identity_number(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="OPERATOR"))
        client.post(DRIVERS, json={"full_name": "Ayşe", "identity_number": TCKN}, headers=headers)
        assert client.get(DRIVERS, params={"q": TCKN}, headers=headers).json()["data"] == []
        assert client.get(DRIVERS, params={"q": "8901"}, headers=headers).json()["data"] == []
        assert len(client.get(DRIVERS, params={"q": "ayşe"}, headers=headers).json()["data"]) == 1

    def test_isolation(self, client: TestClient, create_account: AccountFactory) -> None:
        a = login_headers(client, create_account(role="OPERATOR"))
        b = login_headers(client, create_account(role="OPERATOR"))
        driver = _data(client.post(DRIVERS, json={"full_name": "Sadece A"}, headers=a))
        assert client.get(f"{DRIVERS}/{driver['id']}", headers=b).status_code == 404
        assert (
            client.patch(
                f"{DRIVERS}/{driver['id']}", json={"full_name": "x"}, headers=b
            ).status_code
            == 404
        )
        assert client.get(DRIVERS, headers=b).json()["data"] == []


# ======================================================== yetki matrisi (BR-SEC-03)

WRITE_BODIES: dict[str, dict[str, Any]] = {
    PARTIES: {"name": "Yetki Testi", "is_customer": True},
    VEHICLES: {"plate_number": "34YT001", "vehicle_type": "TRUCK", "ownership_type": "OWNED"},
    DRIVERS: {"full_name": "Yetki Testi"},
}


class TestPermissionMatrix:
    @pytest.mark.parametrize("path", [PARTIES, VEHICLES, DRIVERS])
    @pytest.mark.parametrize(
        ("role", "can_write"),
        [
            ("ADMIN", True),
            ("OPERATOR", True),
            ("FINANCE", False),  # master:read var, master:write yok
            ("DISPATCHER", False),  # kart AÇAMAZ (ADR-09)
            ("VIEWER", False),
        ],
    )
    def test_read_for_all_roles_write_only_for_admin_and_operator(
        self,
        client: TestClient,
        create_account: AccountFactory,
        path: str,
        role: str,
        can_write: bool,
    ) -> None:
        headers = login_headers(client, create_account(role=role))
        assert client.get(path, headers=headers).status_code == 200  # herkes okur
        response = client.post(path, json=WRITE_BODIES[path], headers=headers)
        assert response.status_code == (201 if can_write else 403), f"{role} {path}"
        if not can_write:
            assert response.json()["error"]["code"] == "FORBIDDEN"

    @pytest.mark.parametrize("path", [PARTIES, VEHICLES, DRIVERS, "/api/v1/note-series"])
    def test_unauthenticated_is_401(self, client: TestClient, path: str) -> None:
        assert client.get(path).status_code == 401
        assert client.post(path, json={}).status_code == 401


# ================================================ DB savunması (ADR-05 katman 3)


class TestCompositeForeignKey:
    def test_cannot_reference_another_tenants_user_as_creator(
        self, engine: Engine, create_account: AccountFactory
    ) -> None:
        """Bileşik FK (tenant_id, created_by) -> users(tenant_id, id): API'yi atlasak bile
        A şirketinin kaydı B şirketinin kullanıcısına bağlanamaz (AT-02'nin DB ayağı)."""
        a = create_account(role="ADMIN")
        b = create_account(role="ADMIN")
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                with pytest.raises(Exception) as caught:
                    connection.execute(
                        text(
                            "INSERT INTO dbo.vehicles (tenant_id, plate_number, vehicle_type, "
                            "ownership_type, created_by) "
                            "VALUES (:t, 'DBFK01', 'TRUCK', 'OWNED', :u)"
                        ),
                        {"t": a.tenant_id, "u": b.user_id},  # B'nin kullanıcısı
                    )
                assert "FOREIGN KEY" in str(caught.value)
            finally:
                transaction.rollback()
        assert (
            scalar(engine, "SELECT COUNT(*) FROM dbo.vehicles WHERE plate_number = 'DBFK01'") == 0
        )
