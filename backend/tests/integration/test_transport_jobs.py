"""Sefer uç noktaları (P2a): gerçek SQL Server + HTTP.

Kapsam: BR-JOB-01/02/03, AT-01/02 (izolasyon, başka tenant'ın kartı), iyimser kilit
(`row_version`), numara üretimi (tenant+yıl bazında, eşzamanlı), kopyalama, liste, yetki matrisi.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.core.context import RequestContext, Role
from tests.integration.api_helpers import login_headers
from tests.integration.sql_helpers import run_sql, scalar
from tests.integration.transport_helpers import (
    JOBS,
    AccountFactory,
    Headers,
    create_job,
    make_cards,
    operator,
    patch_job,
)
from tests.integration.transport_helpers import (
    audit_rows as _audit,
)
from tests.integration.transport_helpers import (
    data_of as _data,
)
from tests.integration.transport_helpers import (
    error_of as _error,
)
from tests.integration.transport_helpers import (
    force_job as _force,
)
from tests.integration.transport_helpers import (
    post_card as _post_card,
)

NUMBER = re.compile(r"^S-\d{4}-\d{6}$")


# ============================================================================== oluşturma


class TestCreate:
    def test_empty_draft_is_valid_and_numbered(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """BR-JOB-01: yalnız tenant ve numara zorunlu; gövde boş olabilir."""
        account, headers = operator(client, create_account)
        job = create_job(client, headers)

        assert NUMBER.match(job["job_number"]), job["job_number"]
        assert job["job_number"].endswith("-000001")
        assert (job["execution_status"], job["invoicing_status"]) == ("DRAFT", "UNBILLED")
        assert (job["price_type"], job["currency"]) == ("PER_UNIT", "TRY")
        assert re.fullmatch(r"[0-9a-f]{16}", job["row_version"])
        assert job["delivered_at"] is None and job["updated_at"] is None
        assert "tenant_id" not in job

        rows = _audit(engine, account.tenant_id, "JOB_CREATED", job["id"])
        assert len(rows) == 1
        assert rows[0]["job_number"]["new"] == job["job_number"]

    def test_full_draft_resolves_names(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        cards = make_cards(client, headers)
        job = create_job(
            client,
            headers,
            **cards,
            origin_address="Dilovası",
            destination_address="Ankara",
            cargo_description="Torbalı çimento",
            actual_quantity="26",
            unit="TON",
            product_code="CMT-1",
            price_type="PER_TRIP",
            unit_price="15000",
            planned_date="2026-11-20",
            notes="Not",
        )
        assert job["customer_name"] == "Müşteri A.Ş."
        assert job["shipper_name"] == "Gönderen Ltd."
        assert job["receiver_name"] == "Alıcı Ltd."
        assert job["driver_name"] == "Ali Yılmaz"
        assert job["vehicle_plate"].startswith("34J")
        # Kanonik ölçek (26 değil 26.000, 15000 değil 15000.00)
        assert (job["actual_quantity"], job["unit_price"]) == ("26.000", "15000.00")
        assert job["planned_date"] == "2026-11-20"

    def test_blank_strings_become_null_and_plate_is_normalized(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        job = create_job(
            client, headers, origin_address="  ", notes="", trailer_plate=" 34 drs-456 "
        )
        assert (job["origin_address"], job["notes"]) == (None, None)
        assert job["trailer_plate"] == "34DRS456"

    @pytest.mark.parametrize(
        "body",
        [
            {"unit": "LITRE"},
            {"price_type": "PER_KM"},
            {"actual_quantity": "-1"},
            {"billable_quantity": "-0.001"},
            {"unit_price": "-5"},
            {"actual_quantity": "1.0001"},  # DECIMAL(18,3): yuvarlanmaz, reddedilir
            {"unit_price": "10.005"},
            {"trailer_plate": "34 ŞAB 12"},
            {"notes": "x" * 1001},
            {"cargo_description": "x" * 501},
            {"customer_id": 0},
            {"planned_date": "20.11.2026"},
            # istekle DEĞİŞTİRİLEMEYEN alanlar
            {"execution_status": "DELIVERED"},
            {"invoicing_status": "INVOICED"},
            {"job_number": "S-1999-000001"},
            {"currency": "USD"},
            {"tenant_id": 1},
            {"delivered_at": "2026-11-20T10:00:00"},
        ],
    )
    def test_invalid_or_forbidden_fields_are_422(
        self, client: TestClient, create_account: AccountFactory, body: dict[str, Any]
    ) -> None:
        _, headers = operator(client, create_account)
        response = client.post(JOBS, json=body, headers=headers)
        assert response.status_code == 422, body
        assert _error(response)["code"] == "VALIDATION_ERROR"


class TestNumbering:
    def test_sequential_per_tenant_and_independent_between_tenants(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """AT-01 ruhu: her şirketin sayacı kendine aittir."""
        _, a = operator(client, create_account)
        _, b = operator(client, create_account)
        numbers_a = [create_job(client, a)["job_number"] for _ in range(3)]
        number_b = create_job(client, b)["job_number"]

        suffixes = [n.rsplit("-", 1)[1] for n in numbers_a]
        assert suffixes == ["000001", "000002", "000003"]
        assert number_b.endswith("-000001")  # B'nin sayacı A'dan etkilenmedi

    def test_year_comes_from_istanbul_and_counter_is_per_year(
        self,
        client: TestClient,
        create_account: AccountFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """D4: yıl oluşturma anındaki İstanbul yılıdır; yeni yıl sayacı 1'den başlar."""
        _, headers = operator(client, create_account)
        first = create_job(client, headers)["job_number"]
        monkeypatch.setattr("app.services.numbering.today_istanbul", lambda: date(2031, 1, 1))
        new_year = create_job(client, headers)["job_number"]
        assert new_year == "S-2031-000001"
        monkeypatch.undo()
        again = create_job(client, headers)["job_number"]
        assert again.endswith("-000002")  # eski yılın sayacı kaldığı yerden
        assert first.endswith("-000001")

    def test_failed_creation_does_not_burn_a_number(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        create_job(client, headers)
        bad = client.post(JOBS, json={"vehicle_id": 999999999}, headers=headers)
        assert bad.status_code == 422
        assert create_job(client, headers)["job_number"].endswith("-000002")  # 3 değil

    def test_twenty_parallel_creations_get_unique_gapless_numbers(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """Yeni şirkette yılın İLK numarası yarışı dahil: sayaç satırı henüz yok."""
        _, headers = operator(client, create_account)

        def one(_: int) -> Any:
            return client.post(JOBS, json={}, headers=headers)

        with ThreadPoolExecutor(max_workers=10) as pool:
            responses = list(pool.map(one, range(20)))

        assert [r.status_code for r in responses] == [201] * 20, [r.text for r in responses][:2]
        numbers = sorted(int(_data(r)["job_number"].rsplit("-", 1)[1]) for r in responses)
        assert numbers == list(range(1, 21))  # benzersiz VE boşluksuz (hepsi commit oldu)


class TestReferences:
    def test_other_tenants_cards_are_422_indistinguishable_from_missing(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """AT-02: başka şirketin kartı, olmayan kartla AYNI yanıtı verir (varlık sızmaz)."""
        _, a = operator(client, create_account)
        _, b = operator(client, create_account)
        cards_a = make_cards(client, a)

        for field in ("customer_id", "shipper_id", "receiver_id", "vehicle_id", "driver_id"):
            foreign = client.post(JOBS, json={field: cards_a[field]}, headers=b)
            missing = client.post(JOBS, json={field: 999999999}, headers=b)
            assert foreign.status_code == missing.status_code == 422, field
            assert _error(foreign)["details"] == _error(missing)["details"]
            assert _error(foreign)["message"] == _error(missing)["message"]
            assert _error(foreign)["details"][0] == {"field": field, "rule": "not_found"}

    def test_inactive_cards_are_rejected(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        cards = make_cards(client, headers)
        for path, field in (
            ("vehicles", "vehicle_id"),
            ("drivers", "driver_id"),
            ("parties", "customer_id"),
        ):
            client.patch(
                f"/api/v1/{path}/{cards[field]}", json={"is_active": False}, headers=headers
            )
            response = client.post(JOBS, json={field: cards[field]}, headers=headers)
            assert response.status_code == 422, field
            assert _error(response)["details"][0] == {"field": field, "rule": "inactive"}

    def test_party_role_must_match(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        cards = make_cards(client, headers)
        # gönderen kartı müşteri olarak, müşteri kartı alıcı olarak kullanılamaz
        wrong = {
            "customer_id": cards["shipper_id"],
            "shipper_id": cards["receiver_id"],
            "receiver_id": cards["customer_id"],
        }
        for field, party_id in wrong.items():
            response = client.post(JOBS, json={field: party_id}, headers=headers)
            assert response.status_code == 422, field
            assert _error(response)["details"][0] == {"field": field, "rule": "party_role"}

    def test_one_party_may_hold_several_roles(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        both = _post_card(
            client, headers, "parties", {"name": "Hem Hem", "is_customer": True, "is_shipper": True}
        )
        job = create_job(client, headers, customer_id=both, shipper_id=both)
        assert job["customer_id"] == job["shipper_id"] == both


# ============================================================================== güncelleme


class TestUpdate:
    def test_partial_update_bumps_version_and_audits_only_changes(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        account, headers = operator(client, create_account)
        job = create_job(client, headers, cargo_description="Çimento", notes="ilk")

        response = patch_job(client, headers, job, notes="ikinci", unit="TON")
        assert response.status_code == 200, response.text
        updated = _data(response)
        assert (updated["notes"], updated["unit"]) == ("ikinci", "TON")
        assert updated["cargo_description"] == "Çimento"  # gönderilmeyen değişmedi
        assert updated["row_version"] != job["row_version"]
        assert updated["updated_at"] is not None

        rows = _audit(engine, account.tenant_id, "JOB_UPDATED", job["id"])
        assert [set(r) for r in rows] == [{"notes", "unit"}]
        assert rows[0]["notes"] == {"old": "ilk", "new": "ikinci"}

    def test_null_clears_nullable_but_price_type_cannot_be_null(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        job = create_job(client, headers, notes="x", unit_price="10")
        cleared = _data(patch_job(client, headers, job, notes=None, unit_price=None))
        assert (cleared["notes"], cleared["unit_price"]) == (None, None)
        assert patch_job(client, headers, cleared, price_type=None).status_code == 422

    def test_noop_update_writes_nothing(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        account, headers = operator(client, create_account)
        job = create_job(client, headers, notes="aynı")
        response = patch_job(client, headers, job, notes="aynı")
        assert response.status_code == 200
        assert _data(response)["row_version"] == job["row_version"]  # sürüm hareket etmedi
        assert _audit(engine, account.tenant_id, "JOB_UPDATED", job["id"]) == []

    def test_row_version_is_required_and_validated(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        job = create_job(client, headers)
        url = f"{JOBS}/{job['id']}"
        assert client.patch(url, json={"notes": "x"}, headers=headers).status_code == 422
        for bad in ("", "xyz", "0" * 15, "0" * 17, "g" * 16):
            response = client.patch(url, json={"row_version": bad, "notes": "x"}, headers=headers)
            assert response.status_code == 422, bad

    def test_stale_version_is_409_and_does_not_overwrite(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        job = create_job(client, headers, notes="orijinal")
        assert patch_job(client, headers, job, notes="birinci").status_code == 200

        stale = patch_job(client, headers, job, notes="bayat")  # eski sürümle
        assert stale.status_code == 409
        error = _error(stale)
        assert error["code"] == "CONCURRENT_MODIFICATION"
        assert error["details"][0] == {"field": "row_version", "rule": "stale"}
        assert _data(client.get(f"{JOBS}/{job['id']}", headers=headers))["notes"] == "birinci"

    def test_latest_version_can_be_chained(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        job = create_job(client, headers)
        for index in range(3):
            job = _data(patch_job(client, headers, job, notes=f"sürüm {index}"))
        assert job["notes"] == "sürüm 2"

    def test_two_simultaneous_updates_with_same_version_exactly_one_wins(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """Eşzamanlı iki operatör: biri 200, diğeri 409; ASLA ikisi 200 ya da 500."""
        _, headers = operator(client, create_account)
        for attempt in range(10):
            job = create_job(client, headers)

            def write(label: str, job: dict[str, Any] = job) -> int:
                return int(patch_job(client, headers, job, notes=label).status_code)

            with ThreadPoolExecutor(max_workers=2) as pool:
                codes = sorted(pool.map(write, ["A", "B"]))
            assert codes == [200, 409], f"deneme {attempt}: {codes}"

    def test_status_cannot_be_changed_through_patch(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        job = create_job(client, headers)
        for field, value in (("execution_status", "DELIVERED"), ("invoicing_status", "INVOICED")):
            assert patch_job(client, headers, job, **{field: value}).status_code == 422
        assert (
            scalar(engine, "SELECT execution_status FROM transport_jobs WHERE id = :i", i=job["id"])
            == "DRAFT"
        )

    def test_changing_to_foreign_or_inactive_card_is_422_but_unchanged_stale_ref_is_fine(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, a = operator(client, create_account)
        _, b = operator(client, create_account)
        cards = make_cards(client, a)
        other = make_cards(client, b)
        job = create_job(client, a, vehicle_id=cards["vehicle_id"])

        foreign = patch_job(client, a, job, vehicle_id=other["vehicle_id"])
        assert foreign.status_code == 422

        # Araç sonradan pasifleşti: başka bir alanı düzenlemek hâlâ mümkün olmalı...
        client.patch(
            f"/api/v1/vehicles/{cards['vehicle_id']}", json={"is_active": False}, headers=a
        )
        ok = patch_job(client, a, job, notes="araç pasif ama dokunmadım")
        assert ok.status_code == 200
        # ...ama pasif aracı (yeniden) seçmek olmaz
        again = patch_job(client, a, _data(ok), vehicle_id=cards["vehicle_id"], notes="x")
        assert again.status_code == 200  # aynı değer: değişiklik değil, doğrulanmaz
        spare = _post_card(
            client,
            a,
            "vehicles",
            {"plate_number": "34PASIF1", "vehicle_type": "TRUCK", "ownership_type": "OWNED"},
        )
        client.patch(f"/api/v1/vehicles/{spare}", json={"is_active": False}, headers=a)
        assert patch_job(client, a, _data(again), vehicle_id=spare).status_code == 422

    def test_isolation_between_tenants(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, a = operator(client, create_account)
        _, b = operator(client, create_account)
        job = create_job(client, a, notes="A'nın")

        assert client.get(f"{JOBS}/{job['id']}", headers=b).status_code == 404
        assert patch_job(client, b, job, notes="ele geçirildi").status_code == 404
        assert client.post(f"{JOBS}/{job['id']}/duplicate", headers=b).status_code == 404
        missing = client.get(f"{JOBS}/999999999", headers=b)
        foreign = client.get(f"{JOBS}/{job['id']}", headers=b)
        assert _error(foreign) == _error(missing)  # "var ama senin değil" demez
        assert _data(client.get(f"{JOBS}/{job['id']}", headers=a))["notes"] == "A'nın"


class TestStateLocksBrJob03:
    """DRAFT dışında irsaliyeye basılan alanlar kilitlidir; fiyat INVOICED'a kadar serbesttir."""

    LOCKED: ClassVar[dict[str, str]] = {
        "origin_address": "Yeni",
        "destination_address": "Yeni",
        "trailer_plate": "34YENI1",
        "cargo_description": "Yeni",
        "actual_quantity": "99",
        "unit": "KG",
        "product_code": "YENI",
        "shipper_waybill_ref": "YENI-1",
    }

    def _dispatched(
        self, client: TestClient, engine: Engine, headers: Headers
    ) -> tuple[dict[str, Any], dict[str, int]]:
        cards = make_cards(client, headers)
        job = create_job(
            client,
            headers,
            **cards,
            origin_address="Eski",
            destination_address="Eski",
            trailer_plate="34ESKI1",
            cargo_description="Eski",
            actual_quantity="10",
            unit="TON",
            product_code="ESKI",
            shipper_waybill_ref="ESKI-1",
            unit_price="100",
        )
        _force(engine, job["id"], execution_status="DISPATCHED")
        return _data(client.get(f"{JOBS}/{job['id']}", headers=headers)), cards

    @pytest.mark.parametrize("field", sorted(LOCKED))
    def test_each_printed_field_is_locked_after_draft(
        self, client: TestClient, engine: Engine, create_account: AccountFactory, field: str
    ) -> None:
        _, headers = operator(client, create_account)
        job, _ = self._dispatched(client, engine, headers)
        response = patch_job(client, headers, job, **{field: self.LOCKED[field]})
        assert response.status_code == 409, field
        error = _error(response)
        assert error["code"] == "INVALID_STATE_TRANSITION"
        assert error["details"] == [{"field": field, "rule": "BR-JOB-03"}]

    def test_party_vehicle_and_driver_are_locked_too(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        job, _ = self._dispatched(client, engine, headers)
        spare = make_cards(client, headers)
        for field in ("shipper_id", "receiver_id", "vehicle_id", "driver_id"):
            response = patch_job(client, headers, job, **{field: spare[field]})
            assert response.status_code == 409, field
            assert _error(response)["details"][0]["field"] == field

    def test_all_locked_fields_are_reported_at_once(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        job, _ = self._dispatched(client, engine, headers)
        response = patch_job(client, headers, job, cargo_description="A", unit="KG", notes="ok")
        assert response.status_code == 409
        assert [d["field"] for d in _error(response)["details"]] == ["cargo_description", "unit"]

    def test_resubmitting_unchanged_locked_values_is_allowed(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """Formlar tüm alanları geri gönderir: aynı değer kilit hatası olmamalı."""
        _, headers = operator(client, create_account)
        job, _ = self._dispatched(client, engine, headers)
        response = patch_job(
            client,
            headers,
            job,
            cargo_description="Eski",
            unit="TON",
            actual_quantity="10",
            notes="y",
        )
        assert response.status_code == 200, response.text

    def test_price_customer_notes_and_date_stay_editable_until_invoiced(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        job, cards = self._dispatched(client, engine, headers)
        new_customer = _post_card(
            client, headers, "parties", {"name": "Yeni Müşteri", "is_customer": True}
        )
        response = patch_job(
            client,
            headers,
            job,
            price_type="PER_TRIP",
            unit_price="20000",
            billable_quantity="25",
            customer_id=new_customer,
            notes="güncel not",
            planned_date="2026-12-01",
        )
        assert response.status_code == 200, response.text
        data = _data(response)
        assert (data["unit_price"], data["price_type"], data["customer_id"]) == (
            "20000.00",
            "PER_TRIP",
            new_customer,
        )
        assert cards["customer_id"] != new_customer

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("unit_price", "1"),
            ("price_type", "PER_TRIP"),
            ("billable_quantity", "9"),
            ("customer_id", None),
        ],
    )
    def test_financial_fields_are_locked_once_invoiced(
        self,
        client: TestClient,
        engine: Engine,
        create_account: AccountFactory,
        field: str,
        value: Any,
    ) -> None:
        _, headers = operator(client, create_account)
        job, cards = self._dispatched(client, engine, headers)
        _force(engine, job["id"], invoicing_status="INVOICED", execution_status="DELIVERED")
        job = _data(client.get(f"{JOBS}/{job['id']}", headers=headers))
        if field == "customer_id" and value is None:
            value = cards["shipper_id"]  # geçerli ama farklı bir kimlik gerekir
            run_sql(engine, "UPDATE parties SET is_customer = 1 WHERE id = :i", i=value)
        response = patch_job(client, headers, job, **{field: value})
        assert response.status_code == 409, field
        assert _error(response)["details"][0] == {"field": field, "rule": "BR-JOB-03"}
        # notlar yine de düzenlenebilir
        assert patch_job(client, headers, job, notes="fatura sonrası not").status_code == 200

    def test_cancelled_job_cannot_be_edited_at_all(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        job = create_job(client, headers, notes="x")
        _force(engine, job["id"], execution_status="CANCELLED")
        job = _data(client.get(f"{JOBS}/{job['id']}", headers=headers))
        response = patch_job(client, headers, job, notes="y")
        assert response.status_code == 409
        assert _error(response)["code"] == "INVALID_STATE_TRANSITION"


# ============================================================================== kopyalama


class TestDuplicate:
    def test_copies_the_route_but_not_the_shipment_specifics(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        account, headers = operator(client, create_account)
        cards = make_cards(client, headers)
        source = create_job(
            client,
            headers,
            **cards,
            origin_address="Dilovası",
            destination_address="Ankara",
            trailer_plate="34DRS456",
            cargo_description="Çimento",
            actual_quantity="26",
            billable_quantity="25",
            unit="TON",
            product_code="CMT-1",
            price_type="PER_TRIP",
            unit_price="15000",
            shipper_waybill_ref="MC-1",
            planned_date="2026-11-20",
            notes="özel not",
        )
        _force(engine, source["id"], execution_status="DELIVERED", invoicing_status="INVOICED")

        response = client.post(f"{JOBS}/{source['id']}/duplicate", headers=headers)
        assert response.status_code == 201, response.text
        copy = _data(response)

        assert copy["id"] != source["id"]
        assert copy["job_number"] != source["job_number"] and NUMBER.match(copy["job_number"])
        assert (copy["execution_status"], copy["invoicing_status"]) == ("DRAFT", "UNBILLED")
        # kopyalananlar
        for field in (
            *cards,
            "origin_address",
            "destination_address",
            "trailer_plate",
            "cargo_description",
            "unit",
            "product_code",
            "price_type",
        ):
            assert copy[field] == source[field], field
        assert copy["unit_price"] == "15000.00"
        # kopyalanmayanlar
        for field in (
            "actual_quantity",
            "billable_quantity",
            "shipper_waybill_ref",
            "planned_date",
            "notes",
            "delivered_at",
            "cancel_reason",
        ):
            assert copy[field] is None, field

        rows = _audit(engine, account.tenant_id, "JOB_DUPLICATED", copy["id"])
        assert rows[0]["source_job_id"]["new"] == source["id"]

    def test_duplicate_of_a_cancelled_job_is_allowed(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        job = create_job(client, headers, cargo_description="Tekrar")
        _force(engine, job["id"], execution_status="CANCELLED")
        response = client.post(f"{JOBS}/{job['id']}/duplicate", headers=headers)
        assert response.status_code == 201
        assert _data(response)["execution_status"] == "DRAFT"


# ============================================================================== liste


class TestList:
    def test_filters_ordering_and_pagination(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        cards = make_cards(client, headers)
        other_customer = _post_card(
            client, headers, "parties", {"name": "Diğer Müşteri", "is_customer": True}
        )
        j1 = create_job(
            client,
            headers,
            customer_id=cards["customer_id"],
            planned_date="2026-11-10",
            cargo_description="Çimento torba",
        )
        j2 = create_job(
            client,
            headers,
            customer_id=other_customer,
            planned_date="2026-11-15",
            shipper_waybill_ref="FBR-777",
        )
        j3 = create_job(
            client, headers, customer_id=cards["customer_id"], planned_date="2026-11-20"
        )
        _force(engine, j3["id"], execution_status="DISPATCHED")
        _force(engine, j2["id"], invoicing_status="INVOICED", execution_status="DELIVERED")

        def ids(query: str) -> list[int]:
            response = client.get(f"{JOBS}{query}", headers=headers)
            assert response.status_code == 200, response.text
            return [j["id"] for j in _data(response)]

        assert ids("") == [j3["id"], j2["id"], j1["id"]]  # en yeni üstte
        assert ids("?status=DISPATCHED") == [j3["id"]]
        assert ids("?status=DRAFT") == [j1["id"]]
        assert ids("?invoicing_status=INVOICED") == [j2["id"]]
        assert set(ids(f"?customer_id={cards['customer_id']}")) == {j1["id"], j3["id"]}
        assert ids("?from=2026-11-15&to=2026-11-15") == [j2["id"]]  # uçlar DAHİL
        assert set(ids("?from=2026-11-15")) == {j2["id"], j3["id"]}
        assert ids("?to=2026-11-09") == []
        assert ids("?q=torba") == [j1["id"]]  # malın cinsi
        assert ids("?q=fbr-777") == [j2["id"]]  # fabrika belge no, harf duyarsız
        assert ids(f"?q={j3['job_number']}") == [j3["id"]]  # sefer no
        assert ids("?status=DRAFT&customer_id=" + str(other_customer)) == []  # AND

        page = client.get(f"{JOBS}?page=2&page_size=2", headers=headers).json()
        assert [j["id"] for j in page["data"]] == [j1["id"]]
        assert (page["meta"]["total"], page["meta"]["page"], page["meta"]["page_size"]) == (3, 2, 2)

    def test_names_are_present_in_list_rows(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        create_job(client, headers, **make_cards(client, headers))
        row = _data(client.get(JOBS, headers=headers))[0]
        assert (row["customer_name"], row["driver_name"]) == ("Müşteri A.Ş.", "Ali Yılmaz")

    def test_list_is_tenant_scoped_and_validates_parameters(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, a = operator(client, create_account)
        _, b = operator(client, create_account)
        create_job(client, a)
        assert _data(client.get(JOBS, headers=b)) == []
        for bad in ("?status=WRONG", "?page=0", "?page_size=101", "?from=nope", "?customer_id=0"):
            assert client.get(f"{JOBS}{bad}", headers=a).status_code == 422, bad

    def test_like_wildcards_in_search_are_literal(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, headers = operator(client, create_account)
        percent = create_job(client, headers, cargo_description="Yüzde %50 karışım")
        create_job(client, headers, cargo_description="Başka yük")
        response = client.get(JOBS, params={"q": "Y%50"}, headers=headers)
        assert _data(response) == []  # '%' joker olsaydı 'Yüzde %50'yi eşlerdi
        found = client.get(JOBS, params={"q": "%50"}, headers=headers)
        assert [j["id"] for j in _data(found)] == [percent["id"]]


# ============================================================================== yetki


class TestPermissions:
    @pytest.mark.parametrize(
        ("role", "can_write"),
        [
            ("ADMIN", True),
            ("OPERATOR", True),
            ("DISPATCHER", True),  # irsaliye hazırlayıcı: sefer girer (ADR-09)
            ("FINANCE", False),
            ("VIEWER", False),
        ],
    )
    def test_matrix(
        self, client: TestClient, create_account: AccountFactory, role: str, can_write: bool
    ) -> None:
        owner = create_account(role="OPERATOR")
        job = create_job(client, login_headers(client, owner))
        account = create_account(role=role, tenant_id=owner.tenant_id)
        headers = login_headers(client, account)

        assert client.get(JOBS, headers=headers).status_code == 200  # herkes okur
        assert client.get(f"{JOBS}/{job['id']}", headers=headers).status_code == 200
        expected = {True: (201, 200, 201), False: (403, 403, 403)}[can_write]
        created = client.post(JOBS, json={}, headers=headers)
        patched = patch_job(client, headers, job, notes="x")
        duplicated = client.post(f"{JOBS}/{job['id']}/duplicate", headers=headers)
        assert (created.status_code, patched.status_code, duplicated.status_code) == expected, role

    def test_unauthenticated_is_401(self, client: TestClient) -> None:
        assert client.get(JOBS).status_code == 401
        assert client.post(JOBS, json={}).status_code == 401
        assert client.patch(f"{JOBS}/1", json={}).status_code == 401
        assert client.post(f"{JOBS}/1/duplicate").status_code == 401


class TestLayeredPermissions:
    """Yetki İKİ katmanda doğrulanır (BR-SEC-03); biri diğerini maskelediği için ayrı sınanır."""

    def test_endpoint_layer_refuses_before_the_service_is_reached(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """Servisi hiçbir şey kontrol etmeyen bir sahtesiyle değiştirir: 403'ü endpoint vermeli."""
        from app.api.deps import get_transport_service

        called: list[str] = []

        class Spy:
            def __getattr__(self, name: str) -> Any:
                def record(*args: Any, **kwargs: Any) -> None:
                    called.append(name)
                    raise AssertionError(f"servis çağrıldı: {name}")

                return record

        owner = create_account(role="OPERATOR")
        job = create_job(client, login_headers(client, owner))
        headers = login_headers(client, create_account(role="FINANCE", tenant_id=owner.tenant_id))

        client.app.dependency_overrides[get_transport_service] = lambda: Spy()  # type: ignore[attr-defined]
        try:
            responses = [
                client.post(JOBS, json={}, headers=headers),
                client.patch(
                    f"{JOBS}/{job['id']}", json={"row_version": "0" * 16}, headers=headers
                ),
                client.post(f"{JOBS}/{job['id']}/duplicate", headers=headers),
            ]
        finally:
            client.app.dependency_overrides.pop(get_transport_service, None)  # type: ignore[attr-defined]

        assert [r.status_code for r in responses] == [403, 403, 403]
        assert called == [], f"endpoint izni atladı, servis çağrıldı: {called}"

    @pytest.mark.parametrize("role", [Role.FINANCE, Role.VIEWER])
    def test_service_layer_refuses_even_when_called_directly(
        self, engine: Engine, create_account: AccountFactory, role: Role
    ) -> None:
        from sqlalchemy.orm import Session

        from app.core.errors import AppError, ErrorCode
        from app.schemas.transport import JobCreate, JobUpdate
        from app.services.transport_service import TransportService

        account = create_account(role=role.value)
        ctx = RequestContext(account.user_id, account.tenant_id, role, account.email, "T")
        with Session(engine, expire_on_commit=False) as session:
            service = TransportService(session)
            for call in (
                lambda: service.create_draft(ctx, JobCreate()),
                lambda: service.update(ctx, 1, JobUpdate(row_version="0" * 16)),
                lambda: service.duplicate(ctx, 1),
            ):
                with pytest.raises(AppError) as caught:
                    call()
                assert caught.value.code is ErrorCode.FORBIDDEN
