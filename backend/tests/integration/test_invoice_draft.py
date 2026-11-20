"""P4-2: taslak fatura oluşturma, okuma ve liste. Gerçek SQL Server + HTTP.

Kapsam: AT-10/11/14 sayıları (kalem ve toplam), AT-12 (aynı irsaliye iki taslakta, paralel dahil),
BR-INV-01/02/04/05, D14, oranların faturada saklanması, numaralama (yıl = fatura tarihi), atomiklik,
kilit sırası, yetki (endpoint ve servis katmanı AYRI AYRI) ve audit.

NOT (D3): paralellik testleri yerel/Rosetta SQL Server'da koşar.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.core.context import RequestContext, Role
from app.core.errors import AppError, ErrorCode
from tests.integration.api_helpers import login_headers
from tests.integration.sql_helpers import run_sql
from tests.integration.test_ready_items_bulk_pricing import (
    BULK,
    bulk_item,
    delivered,
    setup,
    without_customer,
)
from tests.integration.transport_helpers import (
    JOBS,
    AccountFactory,
    Headers,
    audit_rows,
    data_of,
    error_of,
    issue,
    make_cards,
    patch_job,
    ready_job,
)

INVOICES = "/api/v1/invoices"


# ------------------------------------------------------------------------------------ yardımcılar


def note_id_of(client: TestClient, headers: Headers, job: dict[str, Any]) -> int:
    notes = data_of(client.get(f"/api/v1/transport-notes?q={job['job_number']}", headers=headers))
    return int(notes[0]["id"])


def body(
    customer_id: int, note_ids: list[int], invoice_date: str = "2026-11-18", **extra: Any
) -> dict[str, Any]:
    return {"customer_id": customer_id, "note_ids": note_ids, "invoice_date": invoice_date, **extra}


def create(client: TestClient, headers: Headers, payload: dict[str, Any]) -> Any:
    return client.post(INVOICES, json=payload, headers=headers)


def priced(
    client: TestClient, op_h: Headers, cards: dict[str, int], **overrides: Any
) -> tuple[dict[str, Any], int]:
    """(teslim edilmiş fiyatlı sefer, irsaliye id)."""
    job = delivered(client, op_h, cards, **overrides)
    return job, note_id_of(client, op_h, job)


def invoice_rows(engine: Engine, tenant_id: int) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text("SELECT COUNT(*) FROM invoices WHERE tenant_id = :t"), {"t": tenant_id}
            ).scalar_one()
        )


def active_items(engine: Engine, note_id: int) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text(
                    "SELECT COUNT(*) FROM invoice_items "
                    "WHERE transport_note_id = :n AND is_active = 1"
                ),
                {"n": note_id},
            ).scalar_one()
        )


def job_state(engine: Engine, job_id: int) -> tuple[str, str]:
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT execution_status, invoicing_status FROM transport_jobs WHERE id = :i"),
            {"i": job_id},
        ).one()
    return str(row[0]), str(row[1])


# ============================================================================== oluşturma


class TestCreateDraft:
    def test_at14_totals_vat_and_withholding(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """AT-14: 100.000 + KDV %20 = 20.000; tevkifat 2/10 = 4.000; ödenecek 116.000."""
        admin, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        job, note_id = priced(client, op_h, cards, price_type="PER_TRIP", unit_price="100000")

        response = create(client, fin_h, body(cards["customer_id"], [note_id]))
        assert response.status_code == 201, response.text
        invoice = data_of(response)
        assert invoice["status"] == "DRAFT" and invoice["currency"] == "TRY"
        assert invoice["invoice_number"] == "F-2026-0001"
        assert (invoice["subtotal"], invoice["vat_amount"]) == ("100000.00", "20000.00")
        assert (invoice["withholding_amount"], invoice["grand_total"]) == ("4000.00", "120000.00")
        assert invoice["payable_total"] == "116000.00"
        assert (invoice["vat_rate"], invoice["withholding_rate"]) == ("0.2000", "0.2000")
        assert invoice["customer_name"] == "Müşteri A.Ş." and invoice["item_count"] == 1
        assert invoice["issued_at"] is None and invoice["external_invoice_number"] is None

        (item,) = invoice["items"]
        assert (item["quantity"], item["unit"], item["unit_price"]) == (
            "1.000",
            "TRIP",
            "100000.00",
        )
        assert item["line_total"] == "100000.00" and item["is_active"] is True
        assert item["transport_note_id"] == note_id and item["job_id"] == job["id"]
        assert item["document_number"] == "A-000001"
        assert item["description"] == (
            "A-000001 · Dilovası OSB, Kocaeli → Eryaman Şantiyesi, Ankara · "
            "Torbalı çimento CEM II 42,5 R"
        )
        # taslak seferi DEĞİŞTİRMEZ: INVOICED olması ISSUE'dadır (BR-INV-06)
        assert job_state(engine, job["id"]) == ("DELIVERED", "UNBILLED")
        assert active_items(engine, note_id) == 1
        assert invoice_rows(engine, admin.tenant_id) == 1

    def test_at10_billable_quantity_is_invoiced_not_the_actual(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """AT-10: irsaliye 18 TON, fatura kalemi 25 x 100 = 2.500."""
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, note_id = priced(
            client, op_h, cards, actual_quantity="18", billable_quantity="25", unit_price="100"
        )
        invoice = data_of(create(client, fin_h, body(cards["customer_id"], [note_id])))
        (item,) = invoice["items"]
        assert (item["quantity"], item["unit"], item["line_total"]) == ("25.000", "TON", "2500.00")
        note = data_of(client.get(f"/api/v1/transport-notes/{note_id}", headers=op_h))
        assert note["snapshot"]["quantity"] == "18.000"  # irsaliye fiiliyi basmaya devam eder

    def test_several_notes_sum_up_and_keep_the_request_order(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, n1 = priced(client, op_h, cards, unit_price="100")  # 26 x 100 = 2600
        _, n2 = priced(client, op_h, cards, price_type="PER_TRIP", unit_price="1500.50")
        _, n3 = priced(client, op_h, cards, unit_price="33.33")  # 26 x 33.33 = 866.58

        invoice = data_of(create(client, fin_h, body(cards["customer_id"], [n3, n1, n2])))
        assert [i["transport_note_id"] for i in invoice["items"]] == [n3, n1, n2]
        assert [i["line_total"] for i in invoice["items"]] == ["866.58", "2600.00", "1500.50"]
        assert invoice["subtotal"] == "4967.08" and invoice["item_count"] == 3
        listed = data_of(client.get(INVOICES, headers=fin_h))
        assert [(row["id"], row["item_count"]) for row in listed] == [(invoice["id"], 3)]
        assert invoice["vat_amount"] == "993.42"  # 4967.08 x 0.2 = 993.416
        assert invoice["withholding_amount"] == "198.68"  # 993.42 x 0.2 = 198.684
        assert invoice["payable_total"] == "5761.82"  # 4967.08 + 993.42 - 198.68

    def test_customer_without_withholding_pays_the_full_grand_total(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        assert (
            client.patch(
                f"/api/v1/parties/{cards['customer_id']}",
                json={"withholding_applies": False},
                headers=admin_h,
            ).status_code
            == 200
        )
        _, note_id = priced(client, op_h, cards, price_type="PER_TRIP", unit_price="1000")
        invoice = data_of(create(client, fin_h, body(cards["customer_id"], [note_id])))
        assert invoice["withholding_rate"] == "0.0000"
        assert (invoice["withholding_amount"], invoice["payable_total"]) == ("0.00", "1200.00")

    def test_rates_are_copied_from_the_tenant_and_stored_on_the_invoice(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, _, op_h, fin_h = setup(client, create_account)
        run_sql(
            engine,
            "UPDATE tenants SET default_vat_rate = 0.1000, default_withholding_rate = 0.5000 "
            "WHERE id = :t",
            t=admin.tenant_id,
        )
        cards = make_cards(client, op_h)
        _, note_id = priced(client, op_h, cards, price_type="PER_TRIP", unit_price="1000")
        invoice = data_of(create(client, fin_h, body(cards["customer_id"], [note_id])))
        assert (invoice["vat_rate"], invoice["withholding_rate"]) == ("0.1000", "0.5000")
        assert (invoice["vat_amount"], invoice["withholding_amount"]) == ("100.00", "50.00")

        run_sql(  # tenant oranı sonradan değişir: kayıtlı fatura DEĞİŞMEZ
            engine, "UPDATE tenants SET default_vat_rate = 0.2000 WHERE id = :t", t=admin.tenant_id
        )
        again = data_of(client.get(f"{INVOICES}/{invoice['id']}", headers=fin_h))
        assert again["vat_rate"] == "0.1000" and again["vat_amount"] == "100.00"

    def test_numbering_uses_the_invoice_date_year_and_is_sequential(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        notes = [priced(client, op_h, cards, unit_price="1")[1] for _ in range(4)]
        numbers = [
            data_of(create(client, fin_h, body(cards["customer_id"], [n], date)))["invoice_number"]
            for n, date in zip(
                notes, ["2025-12-31", "2026-01-02", "2026-01-03", "2025-12-30"], strict=True
            )
        ]
        assert numbers == ["F-2025-0001", "F-2026-0001", "F-2026-0002", "F-2025-0002"]

    def test_period_is_stored(self, client: TestClient, create_account: AccountFactory) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, note_id = priced(client, op_h, cards, unit_price="1")
        invoice = data_of(
            create(
                client,
                fin_h,
                body(
                    cards["customer_id"],
                    [note_id],
                    period_start="2026-11-01",
                    period_end="2026-11-30",
                ),
            )
        )
        assert (invoice["period_start"], invoice["period_end"]) == ("2026-11-01", "2026-11-30")

    def test_draft_holds_its_notes_out_of_the_ready_list(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        job, note_id = priced(client, op_h, cards, unit_price="1")
        free, _ = priced(client, op_h, cards, unit_price="1")
        assert create(client, fin_h, body(cards["customer_id"], [note_id])).status_code == 201
        ready = [
            r["job_id"] for r in data_of(client.get("/api/v1/invoices/ready-items", headers=fin_h))
        ]
        assert ready == [free["id"]] and job["id"] not in ready


# ============================================================================== AT-12


class TestDuplicateProtection:
    def test_at12_second_draft_with_the_same_note_is_refused_and_leaves_no_trace(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, note_id = priced(client, op_h, cards, unit_price="1")
        assert create(client, fin_h, body(cards["customer_id"], [note_id])).status_code == 201

        second = create(client, fin_h, body(cards["customer_id"], [note_id]))
        assert second.status_code == 409
        assert error_of(second)["code"] == "NOTE_ALREADY_INVOICED"
        assert error_of(second)["details"] == [{"field": "note_ids[0]", "rule": "BR-INV-05"}]
        assert invoice_rows(engine, admin.tenant_id) == 1 and active_items(engine, note_id) == 1

    def test_failed_draft_gives_its_number_back(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """Reddedilen istek numara HARCAMAZ (numara aynı transaction'da alınır)."""
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, held = priced(client, op_h, cards, unit_price="1")
        _, other = priced(client, op_h, cards, unit_price="1")
        assert create(client, fin_h, body(cards["customer_id"], [held])).status_code == 201
        assert create(client, fin_h, body(cards["customer_id"], [held])).status_code == 409
        third = data_of(create(client, fin_h, body(cards["customer_id"], [other])))
        assert third["invoice_number"] == "F-2026-0002"

    def test_a_partially_overlapping_request_fails_as_a_whole(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, held = priced(client, op_h, cards, unit_price="1")
        _, free = priced(client, op_h, cards, unit_price="1")
        create(client, fin_h, body(cards["customer_id"], [held]))
        response = create(client, fin_h, body(cards["customer_id"], [free, held]))
        assert response.status_code == 409
        assert [d["field"] for d in error_of(response)["details"]] == ["note_ids[1]"]
        assert active_items(engine, free) == 0  # serbest irsaliye de TUTULMADI
        assert create(client, fin_h, body(cards["customer_id"], [free])).status_code == 201

    def test_at12_parallel_drafts_for_the_same_note_yield_one_invoice(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, note_id = priced(client, op_h, cards, unit_price="1")
        with ThreadPoolExecutor(max_workers=6) as pool:
            responses = list(
                pool.map(
                    lambda _: create(client, fin_h, body(cards["customer_id"], [note_id])),
                    range(6),
                )
            )
        codes = sorted(r.status_code for r in responses)
        assert codes == [201] + [409] * 5, codes
        assert all(
            error_of(r)["code"] == "NOTE_ALREADY_INVOICED"
            for r in responses
            if r.status_code == 409
        )
        assert invoice_rows(engine, admin.tenant_id) == 1 and active_items(engine, note_id) == 1

    def test_opposite_order_overlapping_drafts_never_deadlock(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """Seferler artan id sırasıyla kilitlenir: [a, b] ve [b, a] istekleri deadlock'a girmez;
        biri kazanır, diğeri NOTE_ALREADY_INVOICED alır."""
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        for _ in range(4):
            _, a = priced(client, op_h, cards, unit_price="1")
            _, b = priced(client, op_h, cards, unit_price="1")
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(create, client, fin_h, body(cards["customer_id"], [a, b]))
                second = pool.submit(create, client, fin_h, body(cards["customer_id"], [b, a]))
                codes = sorted(
                    [first.result(timeout=60).status_code, second.result(timeout=60).status_code]
                )
            assert codes == [201, 409], codes

    def test_drafts_racing_with_bulk_pricing_never_deadlock(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """Toplu fiyat (artan sefer id) ile taslak (artan sefer id) aynı sırayla kilitler."""
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        for _ in range(4):
            ja, na = priced(client, op_h, cards, unit_price="1")
            jb, nb = priced(client, op_h, cards, unit_price="1")
            fresh = [data_of(client.get(f"{JOBS}/{j['id']}", headers=op_h)) for j in (ja, jb)]
            with ThreadPoolExecutor(max_workers=2) as pool:
                draft = pool.submit(create, client, fin_h, body(cards["customer_id"], [nb, na]))
                bulk = pool.submit(
                    client.post,
                    BULK,
                    json=[bulk_item(fresh[1], unit_price="2"), bulk_item(fresh[0], unit_price="2")],
                    headers=fin_h,
                )
                codes = (draft.result(timeout=60).status_code, bulk.result(timeout=60).status_code)
            assert codes == (201, 200), codes

    def test_draft_waits_for_the_job_row_lock(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """Sefer kilidi GERÇEKTEN alınıyor mu? Başka bağlantı satırı tutarken taslak BEKLER."""
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        job, note_id = priced(client, op_h, cards, unit_price="1")
        self._assert_waits(client, engine, fin_h, cards, note_id, "transport_jobs", job["id"])

    def test_draft_waits_for_the_note_row_lock(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, note_id = priced(client, op_h, cards, unit_price="1")
        self._assert_waits(client, engine, fin_h, cards, note_id, "transport_notes", note_id)

    @staticmethod
    def _assert_waits(
        client: TestClient,
        engine: Engine,
        fin_h: Headers,
        cards: dict[str, int],
        note_id: int,
        table: str,
        row_id: int,
    ) -> None:
        holder = engine.connect()
        transaction = holder.begin()
        try:
            holder.execute(
                text(f"SELECT id FROM {table} WITH (UPDLOCK, ROWLOCK) WHERE id = :i"),
                {"i": row_id},
            )
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(create, client, fin_h, body(cards["customer_id"], [note_id]))
                time.sleep(2.0)
                assert not future.done(), f"taslak {table} kilidini BEKLEMEDİ"
                transaction.rollback()
                assert future.result(timeout=30).status_code == 201
        finally:
            holder.close()


# ============================================================================== kurallar


class TestRules:
    def test_br_inv_02_mixed_customers_are_refused(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, _, op_h, fin_h = setup(client, create_account)
        cards_a, cards_b = make_cards(client, op_h), make_cards(client, op_h)
        _, na = priced(client, op_h, cards_a, unit_price="1")
        _, nb = priced(client, op_h, cards_b, unit_price="1")
        response = create(client, fin_h, body(cards_a["customer_id"], [na, nb]))
        assert response.status_code == 422
        assert error_of(response)["code"] == "CUSTOMER_MISMATCH"
        assert error_of(response)["details"] == [{"field": "note_ids[1]", "rule": "BR-INV-02"}]
        assert invoice_rows(engine, admin.tenant_id) == 0
        assert active_items(engine, na) == 0 and active_items(engine, nb) == 0

    def test_every_unsuitable_note_is_reported_at_once(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, good = priced(client, op_h, cards, unit_price="1")
        # sefer teslim edilmemiş (DISPATCHED)
        dispatched = ready_job(client, op_h, cards, unit_price="1")
        assert issue(client, op_h, dispatched["id"]).status_code == 201
        dispatched_note = note_id_of(client, op_h, dispatched)
        # fiyatsız
        _, unpriced = priced(client, op_h, cards)
        # müşterisi sonradan kaldırılmış
        gone = without_customer(client, op_h, delivered(client, op_h, cards, unit_price="1"))
        gone_note = note_id_of(client, op_h, gone)
        # iptal edilmiş irsaliye (tutarsız durum, ham SQL)
        _, cancelled = priced(client, op_h, cards, unit_price="1")
        run_sql(
            engine,
            "UPDATE transport_notes SET status='CANCELLED', cancel_reason_code='WRONG_DATA', "
            "cancelled_at=SYSUTCDATETIME(), cancelled_by=issued_by WHERE id=:n",
            n=cancelled,
        )

        response = create(
            client,
            fin_h,
            body(cards["customer_id"], [good, dispatched_note, unpriced, gone_note, cancelled]),
        )
        assert response.status_code == 422
        assert error_of(response)["code"] == "VALIDATION_ERROR"
        got = {(d["field"], d["rule"]) for d in error_of(response)["details"]}
        assert got == {
            ("note_ids[1]", "not_ready"),
            ("note_ids[2].unit_price", "BR-INV-01"),
            ("note_ids[3].customer_id", "BR-INV-01"),
            ("note_ids[4]", "not_active"),
        }
        assert invoice_rows(engine, admin.tenant_id) == 0 and active_items(engine, good) == 0

    def test_a_job_already_marked_invoiced_is_not_ready_even_without_an_active_item(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """Tutarsız durum (ham SQL): `INVOICED` sefer, aktif kalemi olmasa da taslağa GİRMEZ.
        (API'de INVOICED sefer hep aktif kalemlidir; bu kontrol ayrı bir savunma katmanıdır.)"""
        admin, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        job, note_id = priced(client, op_h, cards, unit_price="1")
        run_sql(
            engine, "UPDATE transport_jobs SET invoicing_status='INVOICED' WHERE id=:i", i=job["id"]
        )
        response = create(client, fin_h, body(cards["customer_id"], [note_id]))
        assert response.status_code == 422
        assert error_of(response)["details"] == [{"field": "note_ids[0]", "rule": "not_ready"}]
        assert invoice_rows(engine, admin.tenant_id) == 0

    def test_unknown_and_foreign_notes_are_indistinguishable(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, mine = priced(client, op_h, cards, unit_price="1")
        _, _, other_op, _ = setup(client, create_account)
        other_cards = make_cards(client, other_op)
        _, foreign = priced(client, other_op, other_cards, unit_price="1")

        response = create(client, fin_h, body(cards["customer_id"], [mine, foreign, 999_999_999]))
        assert response.status_code == 422
        assert {(d["field"], d["rule"]) for d in error_of(response)["details"]} == {
            ("note_ids[1]", "not_found"),
            ("note_ids[2]", "not_found"),
        }

    def test_customer_must_exist_be_active_and_have_the_customer_role(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, note_id = priced(client, op_h, cards, unit_price="1")
        assert create(client, fin_h, body(999_999_999, [note_id])).status_code == 422
        shipper_only = create(client, fin_h, body(cards["shipper_id"], [note_id]))
        assert shipper_only.status_code == 422
        assert error_of(shipper_only)["details"][0] == {
            "field": "customer_id",
            "rule": "party_role",
        }
        client.patch(
            f"/api/v1/parties/{cards['customer_id']}", json={"is_active": False}, headers=admin_h
        )
        inactive = create(client, fin_h, body(cards["customer_id"], [note_id]))
        assert error_of(inactive)["details"][0] == {"field": "customer_id", "rule": "inactive"}

    def test_d14_zero_total_is_refused_and_spends_no_number(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, free_note = priced(client, op_h, cards, price_type="PER_TRIP", unit_price="0")
        _, paid_note = priced(client, op_h, cards, unit_price="1")
        response = create(client, fin_h, body(cards["customer_id"], [free_note]))
        assert response.status_code == 422
        assert error_of(response)["details"] == [{"field": "note_ids", "rule": "D14"}]
        assert invoice_rows(engine, admin.tenant_id) == 0 and active_items(engine, free_note) == 0
        ok = data_of(create(client, fin_h, body(cards["customer_id"], [paid_note])))
        assert ok["invoice_number"] == "F-2026-0001"

    def test_zero_priced_line_is_fine_next_to_a_positive_one(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, free = priced(client, op_h, cards, price_type="PER_TRIP", unit_price="0")
        _, paid = priced(client, op_h, cards, price_type="PER_TRIP", unit_price="10")
        invoice = data_of(create(client, fin_h, body(cards["customer_id"], [free, paid])))
        assert invoice["subtotal"] == "10.00" and invoice["item_count"] == 2

    @pytest.mark.parametrize(
        "mutation",
        [
            lambda c, n: {"note_ids": []},
            lambda c, n: {"note_ids": [n, n]},  # yinelenen irsaliye
            lambda c, n: {"note_ids": [0]},
            lambda c, n: {"note_ids": list(range(n, n + 201))},
            lambda c, n: {"customer_id": 0},
            lambda c, n: {"invoice_date": "bozuk"},
            lambda c, n: {"period_start": "2026-11-30", "period_end": "2026-11-01"},
            lambda c, n: {"unexpected": 1},
            lambda c, n: {"customer_id": None},
        ],
        ids=[
            "empty",
            "duplicate",
            "zero-id",
            "over-200",
            "zero-customer",
            "bad-date",
            "period-order",
            "extra-field",
            "null-customer",
        ],
    )
    def test_malformed_bodies_are_422_and_create_nothing(
        self,
        client: TestClient,
        engine: Engine,
        create_account: AccountFactory,
        mutation: Any,
    ) -> None:
        """GERÇEK müşteri ve irsaliye kullanılır: başka bir nedenle de 422 olamaz, yani yalnızca
        şema doğrulaması reddedebilir (kalkarsa 201 döner)."""
        admin, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, note_id = priced(client, op_h, cards, unit_price="1")
        payload = {
            **body(cards["customer_id"], [note_id]),
            **mutation(cards["customer_id"], note_id),
        }
        assert create(client, fin_h, payload).status_code == 422
        assert invoice_rows(engine, admin.tenant_id) == 0 and active_items(engine, note_id) == 0

    def test_missing_date_is_422(self, client: TestClient, create_account: AccountFactory) -> None:
        _, _, _, fin_h = setup(client, create_account)
        assert create(client, fin_h, {"customer_id": 1, "note_ids": [1]}).status_code == 422

    def test_creation_is_atomic_when_a_later_step_fails(
        self,
        client: TestClient,
        engine: Engine,
        create_account: AccountFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """İkinci kalemde hata -> fatura, ilk kalem ve numara geri alınır."""
        from app.repositories.invoice_repository import InvoiceRepository

        admin, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, n1 = priced(client, op_h, cards, unit_price="1")
        _, n2 = priced(client, op_h, cards, unit_price="1")
        original = InvoiceRepository.add_item
        calls = {"n": 0}

        def flaky(self: InvoiceRepository, item: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("boom")
            return original(self, item)

        with monkeypatch.context() as patch:
            patch.setattr(InvoiceRepository, "add_item", flaky)
            failed = create(client, fin_h, body(cards["customer_id"], [n1, n2]))
        assert failed.status_code == 500 and "boom" not in failed.text
        assert invoice_rows(engine, admin.tenant_id) == 0
        assert active_items(engine, n1) == 0 and active_items(engine, n2) == 0
        retry = data_of(create(client, fin_h, body(cards["customer_id"], [n1, n2])))
        assert retry["invoice_number"] == "F-2026-0001"  # numara geri verildi

    def test_creation_is_audited_with_totals(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, note_id = priced(client, op_h, cards, price_type="PER_TRIP", unit_price="500")
        invoice = data_of(create(client, fin_h, body(cards["customer_id"], [note_id])))
        (row,) = audit_rows(engine, admin.tenant_id, "INVOICE_CREATED", invoice["id"])
        assert row["invoice_number"]["new"] == "F-2026-0001"
        assert row["payable_total"]["new"] == "580.00" and row["status"]["new"] == "DRAFT"
        assert row["document_numbers"]["new"] == "A-000001" and row["item_count"]["new"] == 1

    def test_snapshot_survives_a_later_price_change_on_the_job(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """Bilinen gerilim (plan §8): taslaktan sonra sefer fiyatı değişse de KALEM değişmez."""
        _, _, op_h, fin_h = setup(client, create_account)
        cards = make_cards(client, op_h)
        job, note_id = priced(client, op_h, cards, unit_price="100")
        invoice = data_of(create(client, fin_h, body(cards["customer_id"], [note_id])))
        fresh = data_of(client.get(f"{JOBS}/{job['id']}", headers=op_h))
        assert patch_job(client, op_h, fresh, unit_price="999").status_code == 200
        again = data_of(client.get(f"{INVOICES}/{invoice['id']}", headers=fin_h))
        assert again["items"][0]["unit_price"] == "100.00"
        assert again["subtotal"] == "2600.00"


# ============================================================================== okuma


class TestReads:
    def _three(self, client: TestClient, create_account: AccountFactory) -> tuple[Any, ...]:
        _, _, op_h, fin_h = setup(client, create_account)
        cards_a, cards_b = make_cards(client, op_h), make_cards(client, op_h)
        _, na = priced(client, op_h, cards_a, unit_price="1")
        _, nb = priced(client, op_h, cards_b, unit_price="1")
        _, nc = priced(client, op_h, cards_a, unit_price="1")
        first = data_of(create(client, fin_h, body(cards_a["customer_id"], [na], "2026-10-05")))
        second = data_of(create(client, fin_h, body(cards_b["customer_id"], [nb], "2026-11-05")))
        third = data_of(create(client, fin_h, body(cards_a["customer_id"], [nc], "2026-11-20")))
        return fin_h, cards_a, cards_b, first, second, third

    def test_detail_returns_items_rates_and_404s(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        fin_h, _, _, first, _, _ = self._three(client, create_account)
        detail = data_of(client.get(f"{INVOICES}/{first['id']}", headers=fin_h))
        assert detail == first  # oluşturma yanıtı ile okuma yanıtı aynı
        assert client.get(f"{INVOICES}/999999999", headers=fin_h).status_code == 404

    def test_list_order_filters_search_and_paging(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        fin_h, _, cards_b, first, second, third = self._three(client, create_account)
        listed = client.get(INVOICES, headers=fin_h)
        assert [i["id"] for i in data_of(listed)] == [third["id"], second["id"], first["id"]]
        assert listed.json()["meta"]["total"] == 3 and data_of(listed)[0]["item_count"] == 1
        assert "items" not in data_of(listed)[0]  # liste özet döner

        def ids(query: str) -> list[int]:
            return [i["id"] for i in data_of(client.get(f"{INVOICES}?{query}", headers=fin_h))]

        assert ids("status=DRAFT") == [third["id"], second["id"], first["id"]]
        assert ids("status=ISSUED") == [] and ids("status=CANCELLED") == []
        assert ids(f"customer_id={cards_b['customer_id']}") == [second["id"]]
        assert ids("from=2026-11-01") == [third["id"], second["id"]]
        assert ids("to=2026-11-05") == [second["id"], first["id"]]
        assert ids("from=2026-11-05") == [third["id"], second["id"]]  # sınır DAHİL
        assert ids("from=2026-11-06&to=2026-11-19") == []
        assert ids(f"q={first['invoice_number']}") == [first["id"]]
        assert ids("q=Müşteri") == [third["id"], second["id"], first["id"]]
        assert ids("q=%25") == [] and ids("q=_") == []
        page2 = client.get(f"{INVOICES}?page=2&page_size=2", headers=fin_h)
        assert [i["id"] for i in data_of(page2)] == [first["id"]]
        assert page2.json()["meta"]["total"] == 3

    @pytest.mark.parametrize(
        "query", ["status=BILINMEYEN", "from=bozuk", "page=0", "customer_id=0"]
    )
    def test_invalid_filters_are_422(
        self, client: TestClient, create_account: AccountFactory, query: str
    ) -> None:
        _, _, _, fin_h = setup(client, create_account)
        assert client.get(f"{INVOICES}?{query}", headers=fin_h).status_code == 422

    def test_tenant_isolation(self, client: TestClient, create_account: AccountFactory) -> None:
        _, _, _, first, _, _ = self._three(client, create_account)
        _, _, _, other_fin = setup(client, create_account)
        assert data_of(client.get(INVOICES, headers=other_fin)) == []
        assert client.get(f"{INVOICES}/{first['id']}", headers=other_fin).status_code == 404

    def test_ready_items_path_is_not_shadowed_by_the_id_route(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, _, _, fin_h = setup(client, create_account)
        assert client.get(f"{INVOICES}/ready-items", headers=fin_h).status_code == 200


# ============================================================================== yetki


class TestPermissions:
    @pytest.mark.parametrize(
        ("role", "expected"),
        [("ADMIN", 201), ("FINANCE", 201), ("VIEWER", 403), ("OPERATOR", 403), ("DISPATCHER", 403)],
    )
    def test_create_matrix(
        self,
        client: TestClient,
        engine: Engine,
        create_account: AccountFactory,
        role: str,
        expected: int,
    ) -> None:
        admin, _, op_h, _ = setup(client, create_account)
        cards = make_cards(client, op_h)
        _, note_id = priced(client, op_h, cards, unit_price="1")
        headers = login_headers(client, create_account(role=role, tenant_id=admin.tenant_id))
        assert (
            create(client, headers, body(cards["customer_id"], [note_id])).status_code == expected
        )
        if expected == 403:
            assert active_items(engine, note_id) == 0

    @pytest.mark.parametrize(
        ("role", "expected"),
        [("ADMIN", 200), ("FINANCE", 200), ("VIEWER", 200), ("OPERATOR", 403), ("DISPATCHER", 403)],
    )
    def test_read_matrix(
        self, client: TestClient, create_account: AccountFactory, role: str, expected: int
    ) -> None:
        admin, *_ = setup(client, create_account)
        headers = login_headers(client, create_account(role=role, tenant_id=admin.tenant_id))
        assert client.get(INVOICES, headers=headers).status_code == expected
        assert client.get(f"{INVOICES}/1", headers=headers).status_code in (expected, 404)

    def test_unauthenticated_is_401(self, client: TestClient) -> None:
        assert client.get(INVOICES).status_code == 401
        assert client.get(f"{INVOICES}/1").status_code == 401
        assert client.post(INVOICES, json=body(1, [1])).status_code == 401

    @pytest.mark.parametrize(
        ("method", "path", "payload", "role"),
        [
            ("post", INVOICES, body(1, [1]), "VIEWER"),
            ("post", INVOICES, body(1, [1]), "OPERATOR"),
            ("get", INVOICES, None, "OPERATOR"),
            ("get", f"{INVOICES}/1", None, "DISPATCHER"),
        ],
    )
    def test_endpoint_layer_refuses_before_the_service_is_reached(
        self,
        client: TestClient,
        create_account: AccountFactory,
        method: str,
        path: str,
        payload: Any,
        role: str,
    ) -> None:
        """Endpoint izni TEK BAŞINA: servis casusla değişir (ikinci savunma maskelemesin)."""
        from app.api.deps import get_invoice_service

        called: list[str] = []

        class Spy:
            def __getattr__(self, name: str) -> Any:
                called.append(name)
                raise AssertionError(f"servis çağrıldı: {name}")

        admin = create_account(role="ADMIN")
        headers = login_headers(client, create_account(role=role, tenant_id=admin.tenant_id))
        overrides = client.app.dependency_overrides  # type: ignore[attr-defined]
        overrides[get_invoice_service] = lambda: Spy()
        try:
            response = client.request(method, path, json=payload, headers=headers)
        finally:
            overrides.pop(get_invoice_service, None)
        assert response.status_code == 403
        assert called == []

    @pytest.mark.parametrize(
        ("role", "call"),
        [
            (role, call)
            for role in (Role.OPERATOR, Role.DISPATCHER, Role.VIEWER)
            for call in ("create", "search", "get")
            if not (role is Role.VIEWER and call != "create")  # VIEWER okuyabilir
        ],
    )
    def test_service_refuses_directly_second_layer(
        self, engine: Engine, create_account: AccountFactory, role: Role, call: str
    ) -> None:
        from app.repositories.invoice_repository import InvoiceFilter
        from app.schemas.invoice import InvoiceCreate
        from app.services.invoice_service import InvoiceService

        account = create_account(role=role.value)
        ctx = RequestContext(account.user_id, account.tenant_id, role, account.email, "T")
        with Session(engine, expire_on_commit=False) as session, pytest.raises(AppError) as caught:
            service = InvoiceService(session)
            if call == "create":
                service.create_draft(
                    ctx, InvoiceCreate(customer_id=1, note_ids=[1], invoice_date=date(2026, 11, 18))
                )
            elif call == "search":
                service.search(ctx, InvoiceFilter(), page=1, page_size=10)
            else:
                service.get(ctx, 1)
        assert caught.value.code is ErrorCode.FORBIDDEN
