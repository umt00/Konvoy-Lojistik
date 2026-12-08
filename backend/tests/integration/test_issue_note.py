"""İrsaliye düzenleme (issue-note), P2b: gerçek SQL Server + HTTP.

Kapsam: AT-03 (paralel boşluksuz numara), AT-04 (idempotency, çift tık), AT-05 (rollback ->
numara harcanmaz), AT-09 (koçan bitişi), BR-NOTE-01..06, snapshot doğruluğu, sefer kilidi, yetki.

NOT (D3): paralellik testleri YEREL Docker SQL Server'da (Apple Silicon, Rosetta) koşar. Sonuçlar
"yerel/Rosetta" etiketlidir; ortak x86 makinede bir kez daha koşulmadan AT-03/04 kanonik sayılmaz.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.core.context import RequestContext, Role
from tests.integration.api_helpers import login_headers
from tests.integration.transport_helpers import (
    JOBS,
    AccountFactory,
    audit_rows,
    create_job,
    data_of,
    error_of,
    force_job,
    issue,
    make_cards,
    make_series,
    new_key,
    patch_job,
    ready_job,
    workspace,
)


def notes_in_db(engine: Engine, tenant_id: int) -> list[tuple[int, str, str]]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT sequence_number, document_number, status FROM transport_notes "
                "WHERE tenant_id = :t ORDER BY sequence_number"
            ),
            {"t": tenant_id},
        ).all()
    return [(int(r[0]), str(r[1]), str(r[2])) for r in rows]


def series_next(engine: Engine, series_id: int) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text("SELECT next_number FROM note_series WHERE id = :i"), {"i": series_id}
            ).scalar_one()
        )


def job_status(engine: Engine, job_id: int) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT execution_status FROM transport_jobs WHERE id = :i"), {"i": job_id}
            ).scalar_one()
        )


# ============================================================================== temel akış


class TestIssueHappyPath:
    def test_issues_a_note_and_dispatches_the_job(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        job = ready_job(client, op_h)

        response = issue(client, op_h, job["id"])
        assert response.status_code == 201, response.text
        note = data_of(response)
        assert note["document_number"] == "A-000001"
        assert (note["series_code"], note["sequence_number"]) == ("A", 1)
        assert (note["status"], note["print_count"], note["template_version"]) == (
            "ISSUED",
            0,
            "matbu-v1",
        )
        assert note["job_id"] == job["id"] and note["job_number"] == job["job_number"]

        # sefer DISPATCHED, koçan ilerledi, belge ve olay kaydı yazıldı
        assert job_status(engine, job["id"]) == "DISPATCHED"
        assert series_next(engine, series["id"]) == 2
        assert notes_in_db(engine, admin.tenant_id) == [(1, "A-000001", "ISSUED")]
        with engine.connect() as connection:
            events = connection.execute(
                text("SELECT event_type, user_id FROM transport_note_events WHERE note_id = :n"),
                {"n": note["id"]},
            ).all()
        assert [(e[0]) for e in events] == ["ISSUED"]

        refreshed = data_of(client.get(f"{JOBS}/{job['id']}", headers=op_h))
        assert refreshed["execution_status"] == "DISPATCHED"
        assert (
            refreshed["row_version"] != job["row_version"]
        )  # sefer değişti: bayat sürüm artık 409

    def test_numbers_are_consecutive_and_respect_width_and_code(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h, code="b", start=500, end=510, width=4)
        cards = make_cards(client, op_h)
        numbers = [
            data_of(issue(client, op_h, ready_job(client, op_h, cards)["id"]))["document_number"]
            for _ in range(3)
        ]
        assert numbers == ["B-0500", "B-0501", "B-0502"]

    def test_audit_records_the_issue_with_actor(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job = ready_job(client, op_h)
        note = data_of(issue(client, op_h, job["id"]))
        rows = audit_rows(engine, admin.tenant_id, "NOTE_ISSUED", note["id"])
        assert len(rows) == 1
        assert rows[0]["document_number"]["new"] == "A-000001"
        assert rows[0]["job_number"]["new"] == job["job_number"]

    def test_issuing_locks_the_printed_fields_of_the_job(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """BR-JOB-03 ile bütünlük: düzenlemeden sonra basılan alanlar kilitlidir."""
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job = ready_job(client, op_h)
        issue(client, op_h, job["id"])
        current = data_of(client.get(f"{JOBS}/{job['id']}", headers=op_h))
        response = patch_job(client, op_h, current, cargo_description="Sonradan değişti")
        assert response.status_code == 409
        assert error_of(response)["details"][0]["rule"] == "BR-JOB-03"


# ============================================================================== BR-NOTE-01


class TestRequiredFields:
    def test_all_missing_fields_are_reported_together_and_no_number_is_spent(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        empty = create_job(client, op_h)

        response = issue(client, op_h, empty["id"])
        assert response.status_code == 422
        error = error_of(response)
        assert error["code"] == "VALIDATION_ERROR"
        assert {d["field"] for d in error["details"]} == {
            "customer_id",
            "shipper_id",
            "receiver_id",
            "origin_address",
            "destination_address",
            "vehicle_id",
            "driver_id",
            "cargo_description",
            "actual_quantity",
            "unit",
        }
        assert {d["rule"] for d in error["details"]} == {"BR-NOTE-01"}
        assert series_next(engine, series["id"]) == 1  # numara HARCANMADI
        assert notes_in_db(engine, admin.tenant_id) == []
        assert job_status(engine, empty["id"]) == "DRAFT"

    def test_party_without_address_and_inactive_vehicle(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        cards = make_cards(client, op_h)
        job = ready_job(client, op_h, cards)
        client.patch(f"/api/v1/parties/{cards['shipper_id']}", json={"address": None}, headers=op_h)
        client.patch(
            f"/api/v1/vehicles/{cards['vehicle_id']}", json={"is_active": False}, headers=op_h
        )

        details = {
            d["field"]: d["rule"] for d in error_of(issue(client, op_h, job["id"]))["details"]
        }
        assert details == {
            "shipper_id": "BR-NOTE-01:address",
            "vehicle_id": "BR-NOTE-01:inactive",
        }

    def test_zero_quantity_is_rejected(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job = ready_job(client, op_h, actual_quantity="0")
        response = issue(client, op_h, job["id"])
        assert response.status_code == 422
        assert error_of(response)["details"] == [
            {"field": "actual_quantity", "rule": "BR-NOTE-01:positive"}
        ]


# ============================================================================== BR-NOTE-02


class TestJobState:
    def test_second_issue_on_the_same_job_is_note_already_issued(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        job = ready_job(client, op_h)
        assert issue(client, op_h, job["id"], key=new_key()).status_code == 201

        second = issue(client, op_h, job["id"], key=new_key())  # FARKLI anahtar
        assert second.status_code == 409
        assert error_of(second)["code"] == "NOTE_ALREADY_ISSUED"
        assert issue(client, op_h, job["id"]).status_code == 409  # anahtarsız da
        assert series_next(engine, series["id"]) == 2  # ikinci numara harcanmadı
        assert len(notes_in_db(engine, admin.tenant_id)) == 1

    @pytest.mark.parametrize("status", ["CANCELLED", "DELIVERED"])
    def test_only_draft_jobs_can_be_issued(
        self, client: TestClient, engine: Engine, create_account: AccountFactory, status: str
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        job = ready_job(client, op_h)
        force_job(engine, job["id"], execution_status=status)
        response = issue(client, op_h, job["id"])
        assert response.status_code == 409
        assert error_of(response)["code"] == "INVALID_STATE_TRANSITION"
        assert series_next(engine, series["id"]) == 1

    def test_unknown_job_is_404_and_foreign_job_is_indistinguishable(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, a_admin, a_op = workspace(client, create_account)
        _, b_admin, b_op = workspace(client, create_account)
        make_series(client, a_admin)
        make_series(client, b_admin)
        job = ready_job(client, a_op)
        foreign = issue(client, b_op, job["id"])
        missing = issue(client, b_op, 999999999)
        assert foreign.status_code == missing.status_code == 404
        assert error_of(foreign) == error_of(missing)


# ============================================================================== BR-NOTE-04


class TestSeriesSelection:
    def test_no_series_at_all(self, client: TestClient, create_account: AccountFactory) -> None:
        _, _, op_h = workspace(client, create_account)
        response = issue(client, op_h, ready_job(client, op_h)["id"])
        assert response.status_code == 409
        assert error_of(response)["code"] == "SERIES_EXHAUSTED"

    def test_several_active_series_require_a_choice(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        a = make_series(client, admin_h, code="A")
        b = make_series(client, admin_h, code="B")
        job = ready_job(client, op_h)

        ambiguous = issue(client, op_h, job["id"])
        assert ambiguous.status_code == 422
        assert error_of(ambiguous)["code"] == "SERIES_NOT_SELECTED"
        assert series_next(engine, a["id"]) == series_next(engine, b["id"]) == 1

        chosen = issue(client, op_h, job["id"], body={"series_id": b["id"]})
        assert chosen.status_code == 201
        assert data_of(chosen)["document_number"] == "B-000001"
        assert series_next(engine, a["id"]) == 1  # A'ya dokunulmadı

    def test_foreign_or_unknown_series_id_is_422_not_found(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, a_admin, a_op = workspace(client, create_account)
        _, b_admin, _ = workspace(client, create_account)
        make_series(client, a_admin)
        foreign = make_series(client, b_admin)
        job = ready_job(client, a_op)
        for series_id in (foreign["id"], 999999999):
            response = issue(client, a_op, job["id"], body={"series_id": series_id})
            assert response.status_code == 422, series_id
            assert error_of(response)["details"] == [{"field": "series_id", "rule": "not_found"}]

    def test_inactive_series_is_exhausted_error(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        client.post(f"/api/v1/note-series/{series['id']}/deactivate", headers=admin_h)
        job = ready_job(client, op_h)
        by_id = issue(client, op_h, job["id"], body={"series_id": series["id"]})
        assert (by_id.status_code, error_of(by_id)["code"]) == (409, "SERIES_EXHAUSTED")
        auto = issue(client, op_h, job["id"])
        assert (auto.status_code, error_of(auto)["code"]) == (409, "SERIES_EXHAUSTED")

    def test_at09_series_exhaustion(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """AT-09: son numara kullanıldıktan sonra düzenleme SERIES_EXHAUSTED verir."""
        admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h, start=1, end=2)
        cards = make_cards(client, op_h)
        for _ in range(2):
            assert issue(client, op_h, ready_job(client, op_h, cards)["id"]).status_code == 201

        third_job = ready_job(client, op_h, cards)
        response = issue(client, op_h, third_job["id"])
        assert response.status_code == 409
        assert error_of(response)["code"] == "SERIES_EXHAUSTED"
        assert job_status(engine, third_job["id"]) == "DRAFT"  # sefer taslak kaldı
        assert series_next(engine, series["id"]) == 3  # end + 1: taştı DEĞİL
        assert [n[0] for n in notes_in_db(engine, admin.tenant_id)] == [1, 2]

    def test_new_range_after_exhaustion_continues(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h, start=1, end=1)
        cards = make_cards(client, op_h)
        assert issue(client, op_h, ready_job(client, op_h, cards)["id"]).status_code == 201
        assert issue(client, op_h, ready_job(client, op_h, cards)["id"]).status_code == 409
        make_series(client, admin_h, start=2, end=50)  # D7: tükenmiş eski aralık pasifleşir
        again = issue(client, op_h, ready_job(client, op_h, cards)["id"])
        assert again.status_code == 201
        assert data_of(again)["document_number"] == "A-000002"


# ===================================== snapshot (BR-NOTE-05)


class TestSnapshot:
    def test_snapshot_copies_every_documented_source(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        cards = make_cards(client, op_h)
        client.patch(
            f"/api/v1/vehicles/{cards['vehicle_id']}",
            json={"owner_title": "Yıldız Nakliyat (taşeron)"},
            headers=op_h,
        )
        job = ready_job(
            client,
            op_h,
            cards,
            trailer_plate="34 drs 456",
            product_code="CMT-425",
            shipper_waybill_ref="MC-2026-1",
            planned_date="2026-12-01",
            notes="Şantiye 08:00-17:00",
        )
        shipper = data_of(client.get(f"/api/v1/parties/{cards['shipper_id']}", headers=op_h))
        receiver = data_of(client.get(f"/api/v1/parties/{cards['receiver_id']}", headers=op_h))
        carrier = data_of(client.get("/api/v1/tenant", headers=op_h))

        note = data_of(issue(client, op_h, job["id"]))
        snap = note["snapshot"]

        assert snap["carrier_title"] == carrier["title"]
        assert (snap["carrier_tax_office"], snap["carrier_tax_number"]) == (
            carrier["tax_office"],
            carrier["tax_number"],
        )
        assert snap["carrier_address"] == carrier["address"]
        for prefix, party in (("shipper", shipper), ("receiver", receiver)):
            assert snap[f"{prefix}_title"] == party["name"]
            # Adres: kartın sokak satırı + listeden seçilen ilçe / il (tek satır, donar).
            assert snap[f"{prefix}_address"] == (
                f"{party['address']}, {party['district_name']} / {party['province_name']}"
            )
            for field in ("tax_office", "tax_number", "email", "phone"):
                assert snap[f"{prefix}_{field}"] == party[field], f"{prefix}_{field}"
        assert snap["origin"] == "Dilovası OSB, Kocaeli"
        assert snap["destination"] == "Eryaman Şantiyesi, Ankara"
        assert snap["vehicle_plate"] == job["vehicle_plate"]
        assert snap["trailer_plate"] == "34DRS456"
        assert snap["vehicle_owner_title"] == "Yıldız Nakliyat (taşeron)"
        assert snap["driver_name"] == "Ali Yılmaz"
        assert snap["cargo_description"] == "Torbalı çimento CEM II 42,5 R"
        assert (snap["quantity"], snap["unit"]) == ("26.000", "TON")
        assert snap["product_code"] == "CMT-425"
        assert snap["shipper_waybill_ref"] == "MC-2026-1"
        assert snap["dispatch_date"] == "2026-12-01"  # planned_date
        assert snap["notes"] == (
            "Şantiye 08:00-17:00 · Yükleme: Dilovası OSB, Kocaeli · Dorse: 34DRS456 "
            "· Fabrika sevk irsaliye no: MC-2026-1"
        )
        assert "identity" not in " ".join(snap)  # kimlik no alanı yanıtta hiç yok

        # Veritabanındaki ss_* kolonları yanıtla aynı ve şoför kimlik no BOŞ
        with engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT ss_driver_identity_number, ss_receiver_title, ss_quantity "
                    "FROM transport_notes WHERE id = :i"
                ),
                {"i": note["id"]},
            ).one()
        assert row[0] is None
        assert (row[1], str(row[2])) == (receiver["name"], "26.000")

    def test_later_card_changes_do_not_alter_the_issued_note(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """AT-06 ruhu: düzenlemeden sonra kartlar değişse de belge eski değerleri taşır."""
        _admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        cards = make_cards(client, op_h)
        job = ready_job(client, op_h, cards)
        note = data_of(issue(client, op_h, job["id"]))
        before = note["snapshot"]

        client.patch(
            f"/api/v1/vehicles/{cards['vehicle_id']}",
            json={"plate_number": "06 YENI 1"},
            headers=op_h,
        )
        client.patch(
            f"/api/v1/parties/{cards['receiver_id']}",
            json={"name": "Yeni Unvan", "address": "Yeni adres"},
            headers=op_h,
        )
        client.patch(
            f"/api/v1/drivers/{cards['driver_id']}", json={"full_name": "Başka Şoför"}, headers=op_h
        )
        client.patch("/api/v1/tenant", json={"title": "Yeni Taşıyıcı A.Ş."}, headers=admin_h)

        with engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT ss_vehicle_plate, ss_receiver_title, ss_receiver_address, "
                    "ss_driver_name, ss_carrier_title FROM transport_notes WHERE id = :i"
                ),
                {"i": note["id"]},
            ).one()
        assert row[0] == before["vehicle_plate"]
        assert row[1] == before["receiver_title"] and row[2] == before["receiver_address"]
        assert row[3] == before["driver_name"]
        assert row[4] == before["carrier_title"] != "Yeni Taşıyıcı A.Ş."

    def test_dispatch_date_precedence_and_issue_date_is_istanbul_today(
        self,
        client: TestClient,
        create_account: AccountFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        cards = make_cards(client, op_h)
        monkeypatch.setattr("app.services.note_service.today_istanbul", lambda: date(2027, 3, 5))

        no_dates = data_of(issue(client, op_h, ready_job(client, op_h, cards)["id"]))
        assert no_dates["issue_date"] == "2027-03-05"
        assert no_dates["snapshot"]["dispatch_date"] == "2027-03-05"  # planned yok -> bugün

        planned = data_of(
            issue(client, op_h, ready_job(client, op_h, cards, planned_date="2027-04-01")["id"])
        )
        assert planned["snapshot"]["dispatch_date"] == "2027-04-01"

        requested = data_of(
            issue(
                client,
                op_h,
                ready_job(client, op_h, cards, planned_date="2027-04-01")["id"],
                body={"dispatch_date": "2027-03-20"},
            )
        )
        assert requested["snapshot"]["dispatch_date"] == "2027-03-20"  # istek en baskın


# ============================================================================== BR-NOTE-06 / AT-04


class TestIdempotency:
    def test_same_key_returns_the_same_document_with_200_and_spends_no_number(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        job = ready_job(client, op_h)
        key = new_key()

        first = issue(client, op_h, job["id"], key=key)
        again = issue(client, op_h, job["id"], key=key)
        third = issue(client, op_h, job["id"], key=key)
        assert (first.status_code, again.status_code, third.status_code) == (201, 200, 200)
        assert data_of(first) == data_of(again) == data_of(third)
        assert series_next(engine, series["id"]) == 2
        assert len(notes_in_db(engine, admin.tenant_id)) == 1

    def test_same_key_for_a_different_job_is_rejected_and_returns_nothing(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """D5 / OQ-19: ilk belge DÖNMEZ, çünkü istemci iki işi aynı anahtarla karıştırmıştır."""
        _admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        cards = make_cards(client, op_h)
        first_job, second_job = ready_job(client, op_h, cards), ready_job(client, op_h, cards)
        key = new_key()
        assert issue(client, op_h, first_job["id"], key=key).status_code == 201

        clash = issue(client, op_h, second_job["id"], key=key)
        assert clash.status_code == 409
        error = error_of(clash)
        assert error["code"] == "IDEMPOTENCY_KEY_REUSED"
        assert error["details"] == [{"field": "Idempotency-Key", "rule": "reused"}]
        assert clash.json()["data"] is None  # ilk belgenin içeriği sızmaz
        assert job_status(engine, second_job["id"]) == "DRAFT"
        assert series_next(engine, series["id"]) == 2

    def test_keys_are_independent_between_tenants(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, a_admin, a_op = workspace(client, create_account)
        _, b_admin, b_op = workspace(client, create_account)
        make_series(client, a_admin)
        make_series(client, b_admin)
        key = new_key()
        a = issue(client, a_op, ready_job(client, a_op)["id"], key=key)
        b = issue(
            client, b_op, ready_job(client, b_op)["id"], key=key
        )  # AYNI anahtar, başka şirket
        assert (a.status_code, b.status_code) == (201, 201)
        assert data_of(a)["id"] != data_of(b)["id"]

    @pytest.mark.parametrize("key", ["x" * 65, "boşluk var", "a/b", "=", "ç"])
    def test_malformed_key_is_422(
        self, client: TestClient, create_account: AccountFactory, key: str
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job = ready_job(client, op_h)
        try:
            response = issue(client, op_h, job["id"], key=key)
        except UnicodeEncodeError:  # başlıkta ASCII dışı karakter istemci tarafında reddedilir
            return
        assert response.status_code == 422, key

    def test_key_is_optional(self, client: TestClient, create_account: AccountFactory) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        assert issue(client, op_h, ready_job(client, op_h)["id"]).status_code == 201

    def test_at04_double_click_two_parallel_requests_same_key_yield_one_document(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """AT-04 (yerel/Rosetta): aynı anahtar, iki paralel istek -> tek belge, ikisi de aynı."""
        admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        cards = make_cards(client, op_h)

        for attempt in range(12):
            job = ready_job(client, op_h, cards)
            key = new_key()

            def click(_: int, job: dict[str, Any] = job, key: str = key) -> Any:
                return issue(client, op_h, job["id"], key=key)

            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = list(pool.map(click, range(2)))

            codes = sorted(r.status_code for r in responses)
            assert 500 not in codes, f"deneme {attempt}: {[r.text for r in responses]}"
            assert codes == [200, 201], f"deneme {attempt}: {codes}"
            assert data_of(responses[0])["id"] == data_of(responses[1])["id"]
            assert (
                data_of(responses[0])["document_number"] == data_of(responses[1])["document_number"]
            )

        numbers = notes_in_db(engine, admin.tenant_id)
        assert [n[0] for n in numbers] == list(range(1, 13))  # 12 iş, 12 belge, boşluk yok
        assert series_next(engine, series["id"]) == 13

    def test_double_click_without_keys_yields_exactly_one_document(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """Anahtarsız/farklı anahtarlı çift tık: biri 201, diğeri 409; tek numara harcanır."""
        admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        cards = make_cards(client, op_h)
        for attempt in range(10):
            job = ready_job(client, op_h, cards)

            def click(label: int, job: dict[str, Any] = job) -> Any:
                return issue(client, op_h, job["id"], key=new_key() if label else None)

            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = list(pool.map(click, range(2)))
            codes = sorted(r.status_code for r in responses)
            assert codes == [201, 409], f"deneme {attempt}: {codes}"
            loser = next(r for r in responses if r.status_code == 409)
            assert error_of(loser)["code"] == "NOTE_ALREADY_ISSUED"
        assert len(notes_in_db(engine, admin.tenant_id)) == 10
        assert series_next(engine, series["id"]) == 11


# ============================================================================== AT-03 / AT-05


class TestGaplessNumbering:
    def test_at03_twenty_parallel_issues_get_twenty_consecutive_unique_numbers(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """AT-03 (yerel/Rosetta): 20 FARKLI sefere 20 paralel düzenleme -> ardışık, boşluksuz."""
        admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h, start=1, end=100)
        cards = make_cards(client, op_h)
        jobs = [ready_job(client, op_h, cards) for _ in range(20)]

        def go(job: dict[str, Any]) -> Any:
            return issue(client, op_h, job["id"])

        with ThreadPoolExecutor(max_workers=20) as pool:
            responses = list(pool.map(go, jobs))

        assert [r.status_code for r in responses] == [201] * 20, [r.text for r in responses][:2]
        sequences = sorted(data_of(r)["sequence_number"] for r in responses)
        assert sequences == list(range(1, 21))  # benzersiz VE boşluksuz
        documents = {data_of(r)["document_number"] for r in responses}
        assert documents == {f"A-{n:06d}" for n in range(1, 21)}
        assert [n[0] for n in notes_in_db(engine, admin.tenant_id)] == list(range(1, 21))
        assert series_next(engine, series["id"]) == 21
        assert all(job_status(engine, j["id"]) == "DISPATCHED" for j in jobs)

    def test_gapless_even_when_some_requests_fail_after_the_number_was_taken(
        self,
        client: TestClient,
        engine: Engine,
        create_account: AccountFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Numara alındıktan SONRA hata veren işler geri alınır: başarılılar yine ardışıktır."""
        from app.services.note_service import NoteService

        admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        cards = make_cards(client, op_h)
        jobs = [
            ready_job(client, op_h, cards, notes="FAIL" if i % 4 == 0 else None) for i in range(20)
        ]
        failing = {j["id"] for j in jobs if j["notes"] == "FAIL"}

        original = NoteService._mark_dispatched

        def flaky(self: NoteService, job: Any) -> None:
            if job.notes == "FAIL":
                raise RuntimeError("numara alındı, belge yazıldı, sefer güncellenemedi")
            original(self, job)

        monkeypatch.setattr(NoteService, "_mark_dispatched", flaky)

        with ThreadPoolExecutor(max_workers=20) as pool:
            responses = list(pool.map(lambda j: (j["id"], issue(client, op_h, j["id"])), jobs))

        ok = [r for job_id, r in responses if job_id not in failing]
        bad = [r for job_id, r in responses if job_id in failing]
        assert all(r.status_code == 201 for r in ok), [r.text for r in ok][:2]
        assert all(r.status_code == 500 for r in bad)
        expected = len(ok)
        sequences = sorted(data_of(r)["sequence_number"] for r in ok)
        assert sequences == list(range(1, expected + 1))  # başarısızlar numara HARCAMADI
        assert series_next(engine, series["id"]) == expected + 1
        assert [n[0] for n in notes_in_db(engine, admin.tenant_id)] == sequences
        assert all(job_status(engine, job_id) == "DRAFT" for job_id in failing)

    def test_at05_failure_rolls_back_the_number_the_note_and_the_event(
        self,
        client: TestClient,
        engine: Engine,
        create_account: AccountFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """AT-05: numara alındıktan sonra hata -> next_number değişmez, belge ve olay yok."""
        from app.services.note_service import NoteEventRepository

        admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        job = ready_job(client, op_h)

        with monkeypatch.context() as patch:
            patch.setattr(
                NoteEventRepository,
                "add",
                lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
            )
            failed = issue(client, op_h, job["id"])
        assert failed.status_code == 500
        assert failed.json()["error"]["code"] == "INTERNAL_ERROR"
        assert "boom" not in failed.text  # ayrıntı istemciye sızmaz

        assert series_next(engine, series["id"]) == 1  # numara geri alındı
        assert notes_in_db(engine, admin.tenant_id) == []
        assert job_status(engine, job["id"]) == "DRAFT"
        with engine.connect() as connection:
            events = connection.execute(
                text("SELECT COUNT(*) FROM transport_note_events WHERE tenant_id = :t"),
                {"t": admin.tenant_id},
            ).scalar_one()
        assert events == 0

        retry = issue(client, op_h, job["id"])  # aynı sefer, kod düzeldi
        assert retry.status_code == 201
        assert data_of(retry)["document_number"] == "A-000001"  # AYNI numara yeniden verildi

    def test_numbers_are_per_series_and_per_tenant(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """AT-01: A ve B kendi 'A' serisinde 000001 basar."""
        _, a_admin, a_op = workspace(client, create_account)
        _, b_admin, b_op = workspace(client, create_account)
        make_series(client, a_admin)
        make_series(client, b_admin)
        a = issue(client, a_op, ready_job(client, a_op)["id"])
        b = issue(client, b_op, ready_job(client, b_op)["id"])
        assert data_of(a)["document_number"] == data_of(b)["document_number"] == "A-000001"


# ============================================================================== sefer kilidi


class TestJobRowLock:
    def test_issue_waits_while_another_transaction_holds_the_job_row(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """`with_hint(UPDLOCK, ROWLOCK)` GERÇEKTEN kilit üretiyor mu? (ADR-04 uyarısı)

        SQLAlchemy'nin `with_for_update()` ifadesi SQL Server'da kilit üretmez; bu test, ipucunun
        işe yaradığını kanıtlar: başka bir bağlantı satırı tutarken düzenleme BEKLEMELİ.
        """
        admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        job = ready_job(client, op_h)

        holder = engine.connect()
        transaction = holder.begin()
        try:
            holder.execute(
                text("SELECT id FROM transport_jobs WITH (UPDLOCK, ROWLOCK) WHERE id = :i"),
                {"i": job["id"]},
            )
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(issue, client, op_h, job["id"])
                time.sleep(2.0)
                assert not future.done(), "düzenleme kilitli satırı BEKLEMEDİ: kilit üretilmiyor"
                assert series_next(engine, series["id"]) == 1  # henüz numara alınmadı
                transaction.rollback()  # kilidi bırak
                response = future.result(timeout=30)
        finally:
            holder.close()

        assert response.status_code == 201
        assert data_of(response)["document_number"] == "A-000001"
        assert len(notes_in_db(engine, admin.tenant_id)) == 1


# ============================================================================== yetki


class TestPermissions:
    @pytest.mark.parametrize(
        ("role", "allowed"),
        [
            ("ADMIN", True),
            ("OPERATOR", True),
            ("DISPATCHER", True),  # irsaliye hazırlayıcı (ADR-09)
            ("FINANCE", False),
            ("VIEWER", False),
        ],
    )
    def test_matrix(
        self, client: TestClient, create_account: AccountFactory, role: str, allowed: bool
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job = ready_job(client, op_h)
        headers = login_headers(client, create_account(role=role, tenant_id=admin.tenant_id))
        response = issue(client, headers, job["id"])
        assert response.status_code == (201 if allowed else 403), role

    def test_unauthenticated_is_401(self, client: TestClient) -> None:
        assert client.post(f"{JOBS}/1/issue-note").status_code == 401

    def test_endpoint_layer_refuses_before_the_service_is_reached(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        from app.api.deps import get_note_service

        called: list[str] = []

        class Spy:
            def issue_note(self, *args: Any, **kwargs: Any) -> None:
                called.append("issue_note")
                raise AssertionError("servis çağrıldı")

        admin, _, op_h = workspace(client, create_account)
        job = ready_job(client, op_h)
        headers = login_headers(client, create_account(role="FINANCE", tenant_id=admin.tenant_id))
        client.app.dependency_overrides[get_note_service] = lambda: Spy()  # type: ignore[attr-defined]
        try:
            response = issue(client, headers, job["id"])
        finally:
            client.app.dependency_overrides.pop(get_note_service, None)  # type: ignore[attr-defined]
        assert response.status_code == 403
        assert called == []

    @pytest.mark.parametrize("role", [Role.FINANCE, Role.VIEWER])
    def test_service_layer_refuses_even_when_called_directly(
        self, engine: Engine, create_account: AccountFactory, role: Role
    ) -> None:
        from sqlalchemy.orm import Session

        from app.core.errors import AppError, ErrorCode
        from app.services.note_service import NoteService

        account = create_account(role=role.value)
        ctx = RequestContext(account.user_id, account.tenant_id, role, account.email, "T")
        with Session(engine, expire_on_commit=False) as session, pytest.raises(AppError) as caught:
            NoteService(session).issue_note(ctx, 1)
        assert caught.value.code is ErrorCode.FORBIDDEN

    def test_body_is_optional_and_unknown_fields_are_rejected(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job = ready_job(client, op_h)
        bad = client.post(f"{JOBS}/{job['id']}/issue-note", json={"tenant_id": 1}, headers=op_h)
        assert bad.status_code == 422
        assert client.post(f"{JOBS}/{job['id']}/issue-note", headers=op_h).status_code == 201


class TestIdempotencyRaces:
    def test_replay_does_not_wait_for_a_busy_job_row(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """Tekrar isteği, başkası sefer satırını tutarken BEKLEMEMELİ (kilit-öncesi kontrol).

        Kilit-içi kontrol de doğru sonuç verirdi ama önce kilidi bekler; bu, çift tıklayan
        kullanıcıyı gereksiz yere (başka birinin uzun düzenlemesi kadar) bekletir.
        """
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job = ready_job(client, op_h)
        key = new_key()
        assert issue(client, op_h, job["id"], key=key).status_code == 201

        holder = engine.connect()
        transaction = holder.begin()
        pool = ThreadPoolExecutor(max_workers=1)
        replay: Any = None
        try:
            holder.execute(
                text("SELECT id FROM transport_jobs WITH (UPDLOCK, ROWLOCK) WHERE id = :i"),
                {"i": job["id"]},
            )
            future = pool.submit(issue, client, op_h, job["id"], key)
            try:
                replay = future.result(timeout=8)
            except TimeoutError:
                replay = None  # kilidi bekledi: aşağıda net bir hata veririz (takılma değil)
        finally:
            transaction.rollback()  # HER DURUMDA önce kilidi bırak; sonra thread'i bekle
            holder.close()
            pool.shutdown(wait=True)
        assert replay is not None, (
            "tekrar isteği, kilitli sefer satırını BEKLEDİ (8 sn içinde dönmedi)"
        )
        assert replay.status_code == 200  # kilit tutulurken bile anında yanıt

    def test_same_key_for_two_different_jobs_in_parallel_one_wins_other_is_key_reused(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """Seferlerin kilitleri farklıdır: ikisi de ön kontrolü geçer, ikincisi anahtar
        kısıtına çarpar. Doğru yanıt 500 değil `IDEMPOTENCY_KEY_REUSED` (D5)."""
        admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        cards = make_cards(client, op_h)

        for attempt in range(8):
            first, second = ready_job(client, op_h, cards), ready_job(client, op_h, cards)
            key = new_key()

            def go(job: dict[str, Any], key: str = key) -> Any:
                return issue(client, op_h, job["id"], key=key)

            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = list(pool.map(go, [first, second]))

            assert sorted(r.status_code for r in responses) == [201, 409], (
                f"deneme {attempt}: {[(r.status_code, r.text[:120]) for r in responses]}"
            )
            loser = next(r for r in responses if r.status_code == 409)
            assert error_of(loser)["code"] == "IDEMPOTENCY_KEY_REUSED"

        assert len(notes_in_db(engine, admin.tenant_id)) == 8
        assert series_next(engine, series["id"]) == 9  # kaybedenlerin numarası geri alındı


class TestExhaustedMessage:
    def test_message_names_the_series(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """Koçan bitişinde kullanıcı HANGİ serinin bittiğini görmeli (servis ön kontrolü)."""
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h, code="K", start=1, end=1)
        cards = make_cards(client, op_h)
        assert issue(client, op_h, ready_job(client, op_h, cards)["id"]).status_code == 201
        response = issue(client, op_h, ready_job(client, op_h, cards)["id"])
        assert response.status_code == 409
        assert "K koçanı" in error_of(response)["message"]
