"""P4-1: faturaya hazır seferler (BR-INV-01) ve toplu fiyat girişi. Gerçek SQL Server + HTTP.

Kapsam: hazır olma koşulları, `to` filtresinin İstanbul gün sınırı, `include_incomplete`,
fatura kalemi önizlemesi (AT-10/11 sayıları), toplu fiyatın hepsi-ya-da-hiçbiri davranışı (D-3),
`row_version`, kilit sırası, yetki (endpoint ve servis katmanı AYRI AYRI) ve audit.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.core.context import RequestContext, Role
from app.core.errors import AppError, ErrorCode
from tests.integration.api_helpers import login_headers
from tests.integration.sql_helpers import run_sql
from tests.integration.test_note_lifecycle import (
    attach_invoice_item,
    cancel_job,
    cancel_note,
    deliver,
)
from tests.integration.transport_helpers import (
    JOBS,
    AccountFactory,
    Headers,
    audit_rows,
    create_job,
    data_of,
    error_of,
    issue,
    make_cards,
    make_series,
    patch_job,
    ready_job,
    workspace,
)

READY = "/api/v1/invoices/ready-items"
BULK = f"{JOBS}/bulk-pricing"
D = Decimal


# ------------------------------------------------------------------------------------ yardımcılar


def finance(client: TestClient, create_account: AccountFactory, tenant_id: int) -> Headers:
    return login_headers(client, create_account(role="FINANCE", tenant_id=tenant_id))


def delivered(
    client: TestClient, op_h: Headers, cards: dict[str, int] | None = None, **overrides: Any
) -> dict[str, Any]:
    """Düzenlenmiş irsaliyeli ve TESLİM EDİLMİŞ sefer (güncel hâliyle)."""
    job = ready_job(client, op_h, cards, **overrides)
    assert issue(client, op_h, job["id"]).status_code == 201
    assert deliver(client, op_h, job["id"]).status_code == 200
    return data_of(client.get(f"{JOBS}/{job['id']}", headers=op_h))


def without_customer(client: TestClient, op_h: Headers, job: dict[str, Any]) -> dict[str, Any]:
    """Müşteri irsaliye sonrası sefer kaydından kaldırılır (BR-JOB-03 bunu kilitlemez)."""
    assert patch_job(client, op_h, job, customer_id=None).status_code == 200
    return data_of(client.get(f"{JOBS}/{job['id']}", headers=op_h))


def ready_ids(response: Any) -> list[int]:
    assert response.status_code == 200, response.text
    return [item["job_id"] for item in data_of(response)]


def bulk_item(job: dict[str, Any], **changes: Any) -> dict[str, Any]:
    body = {
        "job_id": job["id"],
        "row_version": job["row_version"],
        "price_type": "PER_UNIT",
        "unit_price": "100.00",
        **changes,
    }
    return body


def job_prices(engine: Engine, job_id: int) -> tuple[Any, ...]:
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT price_type, unit_price, billable_quantity FROM transport_jobs WHERE id=:i"
            ),
            {"i": job_id},
        ).one()
    return tuple(row)


def setup(
    client: TestClient, create_account: AccountFactory
) -> tuple[Any, Headers, Headers, Headers]:
    admin, admin_h, op_h = workspace(client, create_account)
    make_series(client, admin_h, end=500)
    return admin, admin_h, op_h, finance(client, create_account, admin.tenant_id)


# ============================================================================== hazır liste


class TestReadyItems:
    def test_only_delivered_priced_unbilled_jobs_with_an_active_note_are_ready(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        price = {"unit_price": "100", "price_type": "PER_UNIT"}

        good = delivered(client, op_h, cards, **price)
        # --- her biri BR-INV-01'in bir koşulunu bozar ---
        draft = ready_job(client, op_h, cards, **price)
        dispatched = ready_job(client, op_h, cards, **price)
        assert issue(client, op_h, dispatched["id"]).status_code == 201
        cancelled = ready_job(client, op_h, cards, **price)
        assert cancel_job(client, op_h, cancelled["id"]).status_code == 200
        unpriced = delivered(client, op_h, cards)
        no_customer = without_customer(client, op_h, delivered(client, op_h, cards, **price))
        invoiced = delivered(client, op_h, cards, **price)
        run_sql(
            engine,
            "UPDATE transport_jobs SET invoicing_status='INVOICED' WHERE id=:i",
            i=invoiced["id"],
        )
        on_draft = delivered(client, op_h, cards, **price)
        note_id = data_of(
            client.get("/api/v1/transport-notes?q=" + on_draft["job_number"], headers=op_h)
        )[0]["id"]
        attach_invoice_item(engine, admin.tenant_id, on_draft, note_id)

        found = ready_ids(client.get(READY, headers=fin_h))
        assert found == [good["id"]]
        for excluded in (draft, dispatched, cancelled, unpriced, no_customer, invoiced, on_draft):
            assert excluded["id"] not in found

    def test_released_note_comes_back_when_its_invoice_item_is_inactive(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """BR-INV-07/08: iptal edilen faturanın kalemi (is_active=0) irsaliyeyi havuza döndürür."""
        admin, _, op_h, fin_h = setup(client, create_account)
        job = delivered(client, op_h, unit_price="100")
        note_id = data_of(
            client.get(f"/api/v1/transport-notes?q={job['job_number']}", headers=op_h)
        )[0]["id"]
        attach_invoice_item(engine, admin.tenant_id, job, note_id)
        assert ready_ids(client.get(READY, headers=fin_h)) == []
        run_sql(
            engine, "UPDATE invoice_items SET is_active = 0 WHERE transport_note_id = :n", n=note_id
        )
        assert ready_ids(client.get(READY, headers=fin_h)) == [job["id"]]

    def test_a_cancelled_note_is_never_the_active_note(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """API bunu üretemez (DELIVERED seferde iptal engelli, D6); ham SQL ile tutarsız durum
        kurulur: aktif irsaliyesi OLMAYAN sefer listede görünmemeli."""
        _, _, op_h, fin_h = setup(client, create_account)
        job = delivered(client, op_h, unit_price="1")
        note = data_of(client.get(f"/api/v1/transport-notes?q={job['job_number']}", headers=op_h))[
            0
        ]
        run_sql(
            engine,
            "UPDATE transport_notes SET status = 'CANCELLED', cancel_reason_code = 'WRONG_DATA', "
            "cancelled_at = SYSUTCDATETIME(), cancelled_by = issued_by WHERE id = :n",
            n=note["id"],
        )
        assert ready_ids(client.get(READY, headers=fin_h)) == []
        assert ready_ids(client.get(f"{READY}?include_incomplete=true", headers=fin_h)) == []

    def test_row_carries_note_snapshot_and_the_line_preview_at10_at11(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """AT-10: fiili 18 / faturalanacak 25 x 100 -> önizleme 25 x 100 = 2500 (irsaliye 18 kalır).
        AT-11: PER_TRIP 15.000 -> 1 TRIP x 15.000."""
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        per_unit = delivered(
            client, op_h, cards, actual_quantity="18", billable_quantity="25", unit_price="100"
        )
        per_trip = delivered(client, op_h, cards, price_type="PER_TRIP", unit_price="15000")
        rows = {r["job_id"]: r for r in data_of(client.get(READY, headers=fin_h))}

        unit_row = rows[per_unit["id"]]
        assert (unit_row["preview_quantity"], unit_row["preview_unit"]) == ("25.000", "TON")
        assert unit_row["preview_total"] == "2500.00" and unit_row["ready"] is True
        assert unit_row["actual_quantity"] == "18.000" and unit_row["missing_fields"] == []
        assert unit_row["document_number"].startswith("A-") and unit_row["origin"]
        assert unit_row["customer_name"] == "Müşteri A.Ş."
        assert unit_row["row_version"] == per_unit["row_version"]

        trip_row = rows[per_trip["id"]]
        assert (trip_row["preview_quantity"], trip_row["preview_unit"]) == ("1.000", "TRIP")
        assert trip_row["preview_total"] == "15000.00"

    def test_include_incomplete_lists_unpriced_deliveries_marked_not_ready(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        unpriced = delivered(client, op_h, cards)
        no_customer = without_customer(client, op_h, delivered(client, op_h, cards, unit_price="5"))
        priced = delivered(client, op_h, cards, unit_price="100")

        assert ready_ids(client.get(READY, headers=fin_h)) == [priced["id"]]
        rows = {
            r["job_id"]: r
            for r in data_of(client.get(f"{READY}?include_incomplete=true", headers=fin_h))
        }
        assert set(rows) == {unpriced["id"], no_customer["id"], priced["id"]}
        assert rows[unpriced["id"]]["ready"] is False
        assert rows[unpriced["id"]]["missing_fields"] == ["unit_price"]
        assert rows[unpriced["id"]]["preview_total"] is None
        assert rows[no_customer["id"]]["missing_fields"] == ["customer_id"]
        assert rows[priced["id"]]["ready"] is True

    def test_customer_filter_and_tenant_isolation(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards_a, cards_b = make_cards(client, op_h), make_cards(client, op_h)
        job_a = delivered(client, op_h, cards_a, unit_price="1")
        job_b = delivered(client, op_h, cards_b, unit_price="1")
        assert set(ready_ids(client.get(READY, headers=fin_h))) == {job_a["id"], job_b["id"]}
        only_a = client.get(f"{READY}?customer_id={cards_a['customer_id']}", headers=fin_h)
        assert ready_ids(only_a) == [job_a["id"]]

        _, _, _, other_fin = setup(client, create_account)
        assert ready_ids(client.get(READY, headers=other_fin)) == []
        foreign = client.get(f"{READY}?customer_id={cards_a['customer_id']}", headers=other_fin)
        assert ready_ids(foreign) == []

    def test_to_filter_uses_the_istanbul_day_boundary(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """`delivered_at` UTC saklanır; `to` İstanbul günüdür. 10 Kas 20:59:59 UTC = 10 Kas 23:59:59
        İstanbul (DAHİL); 21:00:00 UTC = 11 Kas 00:00:00 İstanbul (10'a dahil DEĞİL)."""
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        last_second = delivered(client, op_h, cards, unit_price="1")
        next_day = delivered(client, op_h, cards, unit_price="1")
        for job, stamp in ((last_second, "2026-11-10 20:59:59"), (next_day, "2026-11-10 21:00:00")):
            run_sql(
                engine,
                "UPDATE transport_jobs SET delivered_at=:d WHERE id=:i",
                d=stamp,
                i=job["id"],
            )

        on_10 = ready_ids(client.get(f"{READY}?to=2026-11-10", headers=fin_h))
        assert on_10 == [last_second["id"]]
        on_11 = ready_ids(client.get(f"{READY}?to=2026-11-11", headers=fin_h))
        assert on_11 == [last_second["id"], next_day["id"]]  # eski teslim önce
        assert ready_ids(client.get(f"{READY}?to=2026-11-09", headers=fin_h)) == []

    def test_paging_total_and_ordering(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        jobs = [delivered(client, op_h, cards, unit_price="1") for _ in range(3)]
        first = client.get(f"{READY}?page=1&page_size=2", headers=fin_h)
        second = client.get(f"{READY}?page=2&page_size=2", headers=fin_h)
        assert first.json()["meta"]["total"] == 3 and first.json()["meta"]["page_size"] == 2
        assert ready_ids(first) + ready_ids(second) == [j["id"] for j in jobs]

    @pytest.mark.parametrize("query", ["page=0", "page_size=101", "to=bozuk", "customer_id=0"])
    def test_invalid_query_is_422(
        self, client: TestClient, create_account: AccountFactory, query: str
    ) -> None:
        _, _, _, fin_h = setup(client, create_account)
        assert client.get(f"{READY}?{query}", headers=fin_h).status_code == 422

    def test_fixed_path_is_not_shadowed_by_an_id_route(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """`/invoices/ready-items` bir `{invoice_id}` olarak okunsaydı 422 verirdi."""
        _, _, _, fin_h = setup(client, create_account)
        assert client.get(READY, headers=fin_h).status_code == 200

    def test_cancelling_the_note_removes_the_job_from_the_list(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """İrsaliye iptali DELIVERED seferde engelli (D6): sefer listede KALIR."""
        _, _, op_h, fin_h = setup(client, create_account)
        job = delivered(client, op_h, unit_price="1")
        note = data_of(client.get(f"/api/v1/transport-notes?q={job['job_number']}", headers=op_h))[
            0
        ]
        assert cancel_note(client, op_h, note["id"]).status_code == 409
        assert ready_ids(client.get(READY, headers=fin_h)) == [job["id"]]


# ============================================================================== toplu fiyat


class TestBulkPricing:
    def test_prices_many_jobs_and_they_become_ready(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        j1, j2, j3 = (delivered(client, op_h, cards) for _ in range(3))
        assert ready_ids(client.get(READY, headers=fin_h)) == []

        response = client.post(
            BULK,
            json=[
                bulk_item(j1, unit_price="120.50"),
                bulk_item(j2, price_type="PER_TRIP", unit_price="15000"),
                bulk_item(j3, unit_price="99", billable_quantity="30"),
            ],
            headers=fin_h,
        )
        assert response.status_code == 200, response.text
        results = data_of(response)
        assert [r["job_id"] for r in results] == [j1["id"], j2["id"], j3["id"]]  # istek sırası
        assert all(r["changed"] for r in results)
        assert all(
            r["row_version"] != j["row_version"] for r, j in zip(results, (j1, j2, j3), strict=True)
        )
        assert job_prices(engine, j1["id"]) == ("PER_UNIT", D("120.50"), None)
        assert job_prices(engine, j2["id"]) == ("PER_TRIP", D("15000.00"), None)
        assert job_prices(engine, j3["id"]) == ("PER_UNIT", D("99.00"), D("30.000"))
        assert set(ready_ids(client.get(READY, headers=fin_h))) == {j1["id"], j2["id"], j3["id"]}

    def test_null_billable_quantity_clears_it(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        job = delivered(client, op_h, unit_price="100", billable_quantity="25")
        response = client.post(BULK, json=[bulk_item(job, billable_quantity=None)], headers=fin_h)
        assert response.status_code == 200 and data_of(response)[0]["changed"] is True
        assert job_prices(engine, job["id"])[2] is None

    def test_unchanged_row_writes_nothing_and_keeps_the_version(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, _, op_h, fin_h = setup(client, create_account)
        job = delivered(client, op_h, unit_price="100")
        response = client.post(BULK, json=[bulk_item(job, unit_price="100.00")], headers=fin_h)
        (result,) = data_of(response)
        assert result["changed"] is False and result["row_version"] == job["row_version"]
        assert audit_rows(engine, admin.tenant_id, "JOB_PRICING_UPDATED", job["id"]) == []

    def test_row_version_is_bumped_so_an_old_edit_conflicts(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        job = delivered(client, op_h)
        assert client.post(BULK, json=[bulk_item(job)], headers=fin_h).status_code == 200
        stale_edit = patch_job(client, op_h, job, notes="eski sürümle")
        assert stale_edit.status_code == 409
        assert error_of(stale_edit)["code"] == "CONCURRENT_MODIFICATION"

    def test_all_or_nothing_when_one_row_is_stale_d3(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        ok_job, stale_job = delivered(client, op_h, cards), delivered(client, op_h, cards)
        # başkası araya girdi: stale_job'un sürümü değişti
        assert patch_job(client, op_h, stale_job, notes="araya girdi").status_code == 200

        response = client.post(BULK, json=[bulk_item(ok_job), bulk_item(stale_job)], headers=fin_h)
        assert response.status_code == 409
        assert error_of(response)["code"] == "CONCURRENT_MODIFICATION"
        assert [d["field"] for d in error_of(response)["details"]] == ["items[1].row_version"]
        assert job_prices(engine, ok_job["id"])[1] is None  # SAĞLAM satır da kaydedilmedi
        assert job_prices(engine, stale_job["id"])[1] is None

    @pytest.mark.parametrize(
        "forced", [{"invoicing_status": "INVOICED"}, {"execution_status": "CANCELLED"}]
    )
    def test_invoiced_or_cancelled_jobs_cannot_be_priced(
        self,
        client: TestClient,
        engine: Engine,
        create_account: AccountFactory,
        forced: dict[str, str],
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        fine, locked = delivered(client, op_h, cards), delivered(client, op_h, cards)
        column, value = next(iter(forced.items()))
        run_sql(
            engine,
            f"UPDATE transport_jobs SET {column} = :v WHERE id = :i",
            v=value,
            i=locked["id"],
        )
        locked = data_of(client.get(f"{JOBS}/{locked['id']}", headers=op_h))

        response = client.post(BULK, json=[bulk_item(fine), bulk_item(locked)], headers=fin_h)
        assert response.status_code == 409
        assert error_of(response)["code"] == "INVALID_STATE_TRANSITION"
        err = error_of(response)["details"]
        assert [(d["field"], d["rule"]) for d in err] == [("items[1].job_id", "BR-JOB-03")]
        assert job_prices(engine, fine["id"])[1] is None  # hiçbiri kaydedilmedi

    def test_unknown_and_foreign_jobs_are_422_and_nothing_changes(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        mine = delivered(client, op_h)
        _, _, other_op, _ = setup(client, create_account)
        foreign = delivered(client, other_op)
        response = client.post(
            BULK,
            json=[bulk_item(mine), bulk_item(foreign), bulk_item(mine, job_id=999_999_999)],
            headers=fin_h,
        )
        assert response.status_code == 422
        details = error_of(response)["details"]
        assert {(d["field"], d["rule"]) for d in details} == {
            ("items[1].job_id", "not_found"),
            ("items[2].job_id", "not_found"),
        }
        assert job_prices(engine, mine["id"])[1] is None
        assert job_prices(engine, foreign["id"])[1] is None

    def test_error_priority_missing_before_state_before_stale(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        stale, invoiced = delivered(client, op_h, cards), delivered(client, op_h, cards)
        patch_job(client, op_h, stale, notes="x")
        run_sql(
            engine,
            "UPDATE transport_jobs SET invoicing_status='INVOICED' WHERE id=:i",
            i=invoiced["id"],
        )
        invoiced = data_of(client.get(f"{JOBS}/{invoiced['id']}", headers=op_h))

        mixed = [bulk_item(stale), bulk_item(invoiced)]
        assert (
            error_of(client.post(BULK, json=mixed, headers=fin_h))["code"]
            == "INVALID_STATE_TRANSITION"
        )
        mixed.append(bulk_item(stale, job_id=999_999_999))
        assert error_of(client.post(BULK, json=mixed, headers=fin_h))["code"] == "VALIDATION_ERROR"

    def test_duplicate_job_ids_are_rejected(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        job = delivered(client, op_h)
        response = client.post(
            BULK, json=[bulk_item(job), bulk_item(job, unit_price="5")], headers=fin_h
        )
        assert response.status_code == 422
        assert error_of(response)["details"][0] == {"field": "items[1].job_id", "rule": "duplicate"}
        assert job_prices(engine, job["id"])[1] is None

    @pytest.mark.parametrize(
        "body",
        [
            [],  # boş
            [{"job_id": 1}],  # eksik alanlar
            [{"job_id": 1, "row_version": "0" * 16, "price_type": "PER_UNIT"}],  # fiyat yok
            [{"job_id": 1, "row_version": "0" * 16, "price_type": "PER_UNIT", "unit_price": "-1"}],
            [
                {
                    "job_id": 1,
                    "row_version": "0" * 16,
                    "price_type": "PER_UNIT",
                    "unit_price": "1.005",
                }
            ],
            [{"job_id": 1, "row_version": "bozuk", "price_type": "PER_UNIT", "unit_price": "1"}],
            [{"job_id": 1, "row_version": "0" * 16, "price_type": "PER_HOUR", "unit_price": "1"}],
            [{"job_id": 0, "row_version": "0" * 16, "price_type": "PER_UNIT", "unit_price": "1"}],
            [
                {
                    "job_id": 1,
                    "row_version": "0" * 16,
                    "price_type": "PER_UNIT",
                    "unit_price": "1",
                    "x": 1,
                }
            ],
            [
                {
                    "job_id": 1,
                    "row_version": "0" * 16,
                    "price_type": "PER_UNIT",
                    "unit_price": "1",
                    "billable_quantity": "-2",
                }
            ],
        ],
    )
    def test_malformed_bodies_are_422(
        self, client: TestClient, create_account: AccountFactory, body: Any
    ) -> None:
        _, _, _, fin_h = setup(client, create_account)
        assert client.post(BULK, json=body, headers=fin_h).status_code == 422

    def test_more_than_two_hundred_rows_is_422(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, _, _, fin_h = setup(client, create_account)
        rows = [
            {"job_id": i + 1, "row_version": "0" * 16, "price_type": "PER_UNIT", "unit_price": "1"}
            for i in range(201)
        ]
        assert client.post(BULK, json=rows, headers=fin_h).status_code == 422

    def test_pricing_does_not_touch_any_other_column(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        job = delivered(client, op_h, notes="kalsın")
        client.post(BULK, json=[bulk_item(job)], headers=fin_h)
        after = data_of(client.get(f"{JOBS}/{job['id']}", headers=op_h))
        for field in (
            "execution_status",
            "invoicing_status",
            "customer_id",
            "notes",
            "actual_quantity",
            "delivered_at",
        ):
            assert after[field] == job[field], field

    def test_audit_has_one_row_per_changed_job_with_the_diff(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        j1, j2 = delivered(client, op_h, cards), delivered(client, op_h, cards, unit_price="7")
        client.post(
            BULK,
            json=[
                bulk_item(j1, unit_price="100"),
                bulk_item(j2, unit_price="7.00"),
            ],  # j2 değişmedi
            headers=fin_h,
        )
        (row,) = audit_rows(engine, admin.tenant_id, "JOB_PRICING_UPDATED", j1["id"])
        assert row["unit_price"] == {"old": None, "new": "100.00"}
        assert audit_rows(engine, admin.tenant_id, "JOB_PRICING_UPDATED", j2["id"]) == []

    def test_opposite_order_parallel_requests_never_deadlock(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """Artan id sırasıyla kilitleme: ters sıralı iki istek deadlock'a girmez; biri kazanır,
        diğeri bayat sürüm (409) alır."""
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        for _ in range(5):
            a, b = delivered(client, op_h, cards), delivered(client, op_h, cards)
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(
                    client.post, BULK, json=[bulk_item(a), bulk_item(b)], headers=fin_h
                )
                second = pool.submit(
                    client.post, BULK, json=[bulk_item(b), bulk_item(a)], headers=fin_h
                )
                codes = sorted(
                    [first.result(timeout=60).status_code, second.result(timeout=60).status_code]
                )
            assert codes == [200, 409], codes

    def test_waits_while_another_transaction_holds_the_job_row(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """`get_for_update` GERÇEKTEN kilitliyor mu? Başka bağlantı satırı tutarken istek BEKLER."""
        _, _, op_h, fin_h = setup(client, create_account)
        job = delivered(client, op_h)
        holder = engine.connect()
        transaction = holder.begin()
        try:
            holder.execute(
                text("SELECT id FROM transport_jobs WITH (UPDLOCK, ROWLOCK) WHERE id = :i"),
                {"i": job["id"]},
            )
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(client.post, BULK, json=[bulk_item(job)], headers=fin_h)
                time.sleep(2.0)
                assert not future.done(), "toplu fiyat kilitli satırı BEKLEMEDİ"
                transaction.rollback()
                assert future.result(timeout=30).status_code == 200
        finally:
            holder.close()

    def test_unchanged_row_also_waits_for_the_row_lock(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """Kilit ipucunun (UPDLOCK) KENDİ başına etkisi: değişmeyen satırda UPDATE yoktur, yani
        yazma kilidi beklemesi de yoktur; yalnız okuma kilidi bekletir. İpucu kalkarsa (mutasyon
        N27) önceki test yine geçer, bu test kırılır."""
        _, _, op_h, fin_h = setup(client, create_account)
        job = delivered(client, op_h, unit_price="100")
        holder = engine.connect()
        transaction = holder.begin()
        try:
            holder.execute(
                text("SELECT id FROM transport_jobs WITH (UPDLOCK, ROWLOCK) WHERE id = :i"),
                {"i": job["id"]},
            )
            with ThreadPoolExecutor(max_workers=1) as pool:
                same = bulk_item(job, unit_price="100.00")
                future = pool.submit(client.post, BULK, json=[same], headers=fin_h)
                time.sleep(2.0)
                assert not future.done(), "değişmeyen satır okuma kilidini BEKLEMEDİ"
                transaction.rollback()
                (result,) = data_of(future.result(timeout=30))
                assert result["changed"] is False
        finally:
            holder.close()


# ============================================================================== yetki


ROLES_READ = [
    ("ADMIN", 200),
    ("FINANCE", 200),
    ("VIEWER", 200),
    ("OPERATOR", 403),
    ("DISPATCHER", 403),
]
ROLES_WRITE = [
    ("ADMIN", 200),
    ("FINANCE", 200),
    ("VIEWER", 403),
    ("OPERATOR", 403),
    ("DISPATCHER", 403),
]


class TestPermissions:
    @pytest.mark.parametrize(("role", "expected"), ROLES_READ)
    def test_ready_items_matrix(
        self, client: TestClient, create_account: AccountFactory, role: str, expected: int
    ) -> None:
        admin, *_ = setup(client, create_account)
        headers = login_headers(client, create_account(role=role, tenant_id=admin.tenant_id))
        assert client.get(READY, headers=headers).status_code == expected

    @pytest.mark.parametrize(("role", "expected"), ROLES_WRITE)
    def test_bulk_pricing_matrix(
        self,
        client: TestClient,
        engine: Engine,
        create_account: AccountFactory,
        role: str,
        expected: int,
    ) -> None:
        admin, _, op_h, _ = setup(client, create_account)
        job = delivered(client, op_h)
        headers = login_headers(client, create_account(role=role, tenant_id=admin.tenant_id))
        assert client.post(BULK, json=[bulk_item(job)], headers=headers).status_code == expected
        if expected == 403:
            assert job_prices(engine, job["id"])[1] is None

    def test_unauthenticated_is_401(self, client: TestClient) -> None:
        assert client.get(READY).status_code == 401
        assert client.post(BULK, json=[]).status_code == 401

    @pytest.mark.parametrize(
        ("method", "path", "body", "role"),
        [
            ("get", READY, None, "OPERATOR"),
            ("get", READY, None, "DISPATCHER"),
            ("post", BULK, [], "VIEWER"),
            ("post", BULK, [], "OPERATOR"),
        ],
    )
    def test_endpoint_layer_refuses_before_any_service_is_reached(
        self,
        client: TestClient,
        create_account: AccountFactory,
        method: str,
        path: str,
        body: Any,
        role: str,
    ) -> None:
        """Endpoint izni TEK BAŞINA: servisler casusla değişir (servisteki ikinci savunma,
        endpoint gevşekliğini maskelemesin)."""
        from app.api.deps import get_invoice_service, get_transport_service

        called: list[str] = []

        class Spy:
            def __getattr__(self, name: str) -> Any:
                called.append(name)
                raise AssertionError(f"servis çağrıldı: {name}")

        admin = create_account(role="ADMIN")
        headers = login_headers(client, create_account(role=role, tenant_id=admin.tenant_id))
        overrides = client.app.dependency_overrides  # type: ignore[attr-defined]
        overrides[get_invoice_service] = lambda: Spy()
        overrides[get_transport_service] = lambda: Spy()
        try:
            response = client.request(method, path, json=body, headers=headers)
        finally:
            overrides.pop(get_invoice_service, None)
            overrides.pop(get_transport_service, None)
        assert response.status_code == 403
        assert called == []

    @pytest.mark.parametrize("role", [Role.OPERATOR, Role.DISPATCHER])
    def test_invoice_service_refuses_directly_second_layer(
        self, engine: Engine, create_account: AccountFactory, role: Role
    ) -> None:
        from app.services.invoice_service import InvoiceService

        account = create_account(role=role.value)
        ctx = RequestContext(account.user_id, account.tenant_id, role, account.email, "T")
        with Session(engine, expire_on_commit=False) as session, pytest.raises(AppError) as caught:
            InvoiceService(session).ready_items(
                ctx, customer_id=None, to_date=None, include_incomplete=False, page=1, page_size=10
            )
        assert caught.value.code is ErrorCode.FORBIDDEN

    @pytest.mark.parametrize("role", [Role.OPERATOR, Role.DISPATCHER, Role.VIEWER])
    def test_transport_service_bulk_refuses_directly_second_layer(
        self, engine: Engine, create_account: AccountFactory, role: Role
    ) -> None:
        from app.services.transport_service import TransportService

        account = create_account(role=role.value)
        ctx = RequestContext(account.user_id, account.tenant_id, role, account.email, "T")
        with Session(engine, expire_on_commit=False) as session, pytest.raises(AppError) as caught:
            TransportService(session).bulk_pricing(ctx, [])
        assert caught.value.code is ErrorCode.FORBIDDEN


def test_create_job_helper_is_still_usable_for_unpriced_drafts(
    client: TestClient, create_account: AccountFactory
) -> None:
    """Güvenlik ağı: `create_job` (fiyatsız taslak) bu dosyanın varsayımlarını bozmaz."""
    _, _, op_h, _ = setup(client, create_account)
    assert create_job(client, op_h)["unit_price"] is None
