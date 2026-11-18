"""P4-3: faturayı düzenleme (issue), iptal ve resmî numara; cari etkisi. Gerçek SQL Server + HTTP.

Kapsam: AT-13 (iptal -> ters kayıt -> yeniden faturalama), AT-14 (tutar = cari borç), AT-17
(faturalı irsaliye iptal edilemez), BR-INV-06/07/08/09, D14, D-6 (ters kaydın tarihi), çift tık,
atomiklik, kilit sırası, yetki (endpoint ve servis katmanı AYRI AYRI) ve audit.

NOT (D3): paralellik testleri yerel/Rosetta SQL Server'da koşar.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.core.clock import today_istanbul
from app.core.context import RequestContext, Role
from app.core.errors import AppError, ErrorCode
from tests.integration.api_helpers import login_headers
from tests.integration.sql_helpers import run_sql, scalar
from tests.integration.test_invoice_draft import (
    INVOICES,
    active_items,
    body,
    create,
    job_state,
    priced,
)
from tests.integration.test_note_lifecycle import cancel_job, cancel_note
from tests.integration.test_ready_items_bulk_pricing import BULK, bulk_item, setup
from tests.integration.transport_helpers import (
    JOBS,
    AccountFactory,
    Headers,
    audit_rows,
    data_of,
    error_of,
    make_cards,
    patch_job,
)

D = Decimal
READY = f"{INVOICES}/ready-items"


# ------------------------------------------------------------------------------------ yardımcılar


def issue_invoice(client: TestClient, headers: Headers, invoice_id: int) -> Any:
    return client.post(f"{INVOICES}/{invoice_id}/issue", headers=headers)


def cancel_invoice(
    client: TestClient, headers: Headers, invoice_id: int, reason: str = "Müşteri talebi"
) -> Any:
    return client.post(f"{INVOICES}/{invoice_id}/cancel", json={"reason": reason}, headers=headers)


def set_external(client: TestClient, headers: Headers, invoice_id: int, number: Any) -> Any:
    return client.patch(
        f"{INVOICES}/{invoice_id}/external-number",
        json={"external_invoice_number": number},
        headers=headers,
    )


def ledger(engine: Engine, tenant_id: int) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT id, entry_type, debit, credit, reversal_of_id, entry_date, invoice_id, "
                "party_id FROM ledger_entries WHERE tenant_id = :t ORDER BY id"
            ),
            {"t": tenant_id},
        ).all()
    return [dict(r._mapping) for r in rows]


def balance(engine: Engine, party_id: int) -> Decimal:
    value = scalar(
        engine,
        "SELECT ISNULL(SUM(debit - credit), 0) FROM ledger_entries WHERE party_id = :p",
        p=party_id,
    )
    return D(str(value))


def item_flags(engine: Engine, invoice_id: int) -> list[bool]:
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT is_active FROM invoice_items WHERE invoice_id = :i ORDER BY id"),
            {"i": invoice_id},
        ).scalars()
        return [bool(r) for r in rows]


def status_of(engine: Engine, invoice_id: int) -> str:
    return str(scalar(engine, "SELECT status FROM invoices WHERE id = :i", i=invoice_id))


def make_invoice(
    client: TestClient,
    op_h: Headers,
    fin_h: Headers,
    cards: dict[str, int],
    *prices: str,
    invoice_date: str = "2026-11-18",
) -> tuple[dict[str, Any], list[dict[str, Any]], list[int]]:
    """TASLAK fatura (her fiyat için bir PER_TRIP sefer). Döner: (fatura, seferler, irsaliyeler)."""
    jobs: list[dict[str, Any]] = []
    notes: list[int] = []
    for price in prices:
        job, note_id = priced(client, op_h, cards, price_type="PER_TRIP", unit_price=price)
        jobs.append(job)
        notes.append(note_id)
    response = create(client, fin_h, body(cards["customer_id"], notes, invoice_date))
    assert response.status_code == 201, response.text
    return data_of(response), jobs, notes


class Env:
    """Bir şirket + müşteri kartları + FINANCE/OPERATOR oturumları."""

    def __init__(self, client: TestClient, engine: Engine, create_account: AccountFactory) -> None:
        self.client, self.engine = client, engine
        admin, _, self.op_h, self.fin_h = setup(client, create_account)
        self.tenant_id = admin.tenant_id
        self.admin = admin
        self.cards = make_cards(client, self.op_h)
        self.customer = self.cards["customer_id"]

    def draft(
        self, *prices: str, invoice_date: str = "2026-11-18"
    ) -> tuple[dict[str, Any], list[dict[str, Any]], list[int]]:
        return make_invoice(
            self.client, self.op_h, self.fin_h, self.cards, *prices, invoice_date=invoice_date
        )

    def issued(
        self, *prices: str, invoice_date: str = "2026-11-18"
    ) -> tuple[dict[str, Any], list[dict[str, Any]], list[int]]:
        invoice, jobs, notes = self.draft(*prices, invoice_date=invoice_date)
        response = issue_invoice(self.client, self.fin_h, invoice["id"])
        assert response.status_code == 200, response.text
        return data_of(response), jobs, notes

    def ledger(self) -> list[dict[str, Any]]:
        return ledger(self.engine, self.tenant_id)


@pytest.fixture
def env(client: TestClient, engine: Engine, create_account: AccountFactory) -> Env:
    return Env(client, engine, create_account)


def holding(engine: Engine, table: str, row_id: int) -> tuple[Any, Any]:
    holder = engine.connect()
    transaction = holder.begin()
    holder.execute(
        text(f"SELECT id FROM {table} WITH (UPDLOCK, ROWLOCK) WHERE id = :i"), {"i": row_id}
    )
    return holder, transaction


# ============================================================================== düzenleme


class TestIssue:
    def test_at14_issue_marks_the_jobs_and_writes_the_debit(self, env: Env) -> None:
        """AT-14: 100.000 + KDV 20.000 - tevkifat 4.000 = 116.000 = cari BORÇ."""
        invoice, jobs, _ = env.issued("100000")
        assert invoice["status"] == "ISSUED" and invoice["issued_at"] is not None
        assert invoice["payable_total"] == "116000.00"
        assert job_state(env.engine, jobs[0]["id"]) == ("DELIVERED", "INVOICED")

        (entry,) = env.ledger()
        assert entry["entry_type"] == "INVOICE" and entry["party_id"] == env.customer
        assert (entry["debit"], entry["credit"]) == (D("116000.00"), D("0.00"))
        assert entry["invoice_id"] == invoice["id"] and entry["reversal_of_id"] is None
        assert entry["entry_date"] == date(2026, 11, 18)  # fatura tarihi
        assert balance(env.engine, env.customer) == D("116000.00")

    def test_issued_jobs_leave_the_ready_list_and_all_jobs_of_the_invoice_are_marked(
        self, env: Env
    ) -> None:
        invoice, jobs, _ = env.issued("10", "20", "30")
        for job in jobs:
            assert job_state(env.engine, job["id"]) == ("DELIVERED", "INVOICED")
        assert data_of(env.client.get(READY, headers=env.fin_h)) == []
        assert invoice["item_count"] == 3
        (entry,) = env.ledger()
        assert entry["debit"] == D(invoice["payable_total"])  # tek kayıt, fatura toplamı

    def test_issue_recomputes_the_totals_from_the_items(self, env: Env) -> None:
        """BR-INV-06: toplamlar düzenleme anında kalemlerden YENİDEN hesaplanır (idempotent)."""
        invoice, _, _ = env.draft("100", "200")
        run_sql(  # taslakta kısıt yok: bozuk bir toplam kurulur
            env.engine,
            "UPDATE invoices SET subtotal = 1, vat_amount = 1, withholding_amount = 1, "
            "grand_total = 1, payable_total = 1 WHERE id = :i",
            i=invoice["id"],
        )
        issued = data_of(issue_invoice(env.client, env.fin_h, invoice["id"]))
        assert issued["subtotal"] == "300.00" and issued["vat_amount"] == "60.00"
        assert issued["withholding_amount"] == "12.00" and issued["payable_total"] == "348.00"
        (entry,) = env.ledger()
        assert entry["debit"] == D("348.00")  # cari borç = yeniden hesaplanan tutar

    @pytest.mark.parametrize("terminal", ["issued", "cancelled"])
    def test_only_a_draft_can_be_issued(self, env: Env, terminal: str) -> None:
        invoice, _, _ = env.issued("100")
        if terminal == "cancelled":
            assert cancel_invoice(env.client, env.fin_h, invoice["id"]).status_code == 200
        before = env.ledger()
        response = issue_invoice(env.client, env.fin_h, invoice["id"])
        assert response.status_code == 409
        assert error_of(response)["code"] == "INVALID_STATE_TRANSITION"
        assert env.ledger() == before  # ikinci borç YAZILMADI

    def test_unknown_and_foreign_invoices_are_404(
        self, env: Env, client: TestClient, create_account: AccountFactory
    ) -> None:
        invoice, _, _ = env.draft("100")
        _, _, _, other_fin = setup(client, create_account)
        assert issue_invoice(client, other_fin, invoice["id"]).status_code == 404
        assert issue_invoice(client, env.fin_h, 999_999_999).status_code == 404
        assert status_of(env.engine, invoice["id"]) == "DRAFT"

    def test_double_click_writes_exactly_one_debit(self, env: Env) -> None:
        invoice, _, _ = env.draft("100")
        with ThreadPoolExecutor(max_workers=6) as pool:
            responses = list(
                pool.map(lambda _: issue_invoice(env.client, env.fin_h, invoice["id"]), range(6))
            )
        codes = sorted(r.status_code for r in responses)
        assert codes == [200] + [409] * 5, codes
        assert len(env.ledger()) == 1 and balance(env.engine, env.customer) == D("120.00") - D(
            "4.00"
        )

    def test_issue_is_atomic_when_the_ledger_write_fails(
        self, env: Env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.services.ledger_service import LedgerService

        invoice, jobs, _ = env.draft("100")

        def boom(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("boom")

        with monkeypatch.context() as patch:
            patch.setattr(LedgerService, "post_invoice_debit", boom)
            failed = issue_invoice(env.client, env.fin_h, invoice["id"])
        assert failed.status_code == 500 and "boom" not in failed.text
        assert status_of(env.engine, invoice["id"]) == "DRAFT"
        assert job_state(env.engine, jobs[0]["id"]) == ("DELIVERED", "UNBILLED")
        assert env.ledger() == []
        assert (
            scalar(env.engine, "SELECT issued_at FROM invoices WHERE id = :i", i=invoice["id"])
            is None
        )
        assert (
            issue_invoice(env.client, env.fin_h, invoice["id"]).status_code == 200
        )  # düzelince çalışır

    def test_an_invoice_without_active_items_cannot_be_issued(self, env: Env) -> None:
        """API kalemsiz taslak üretmez; ham SQL ile kurulan (tüm kalemler serbest) taslak da
        düzenlenemez. Aksi hâlde toplamı 0 olan boş fatura düzenlenirdi."""
        invoice, _, _ = env.draft("100")
        run_sql(
            env.engine,
            "UPDATE invoice_items SET is_active = 0 WHERE invoice_id = :i",
            i=invoice["id"],
        )
        response = issue_invoice(env.client, env.fin_h, invoice["id"])
        assert response.status_code == 422
        assert error_of(response)["details"] == [{"field": "items", "rule": "required"}]
        assert status_of(env.engine, invoice["id"]) == "DRAFT" and env.ledger() == []

    def test_issue_refuses_when_a_job_is_no_longer_billable(self, env: Env) -> None:
        invoice, jobs, _ = env.draft("100", "200")
        run_sql(
            env.engine,
            "UPDATE transport_jobs SET invoicing_status = 'INVOICED' WHERE id = :i",
            i=jobs[1]["id"],
        )
        response = issue_invoice(env.client, env.fin_h, invoice["id"])
        assert response.status_code == 409
        assert error_of(response)["code"] == "INVALID_STATE_TRANSITION"
        assert error_of(response)["details"] == [
            {"field": f"job_ids[{jobs[1]['id']}]", "rule": "not_ready"}
        ]
        assert status_of(env.engine, invoice["id"]) == "DRAFT" and env.ledger() == []
        assert job_state(env.engine, jobs[0]["id"]) == ("DELIVERED", "UNBILLED")

    def test_d14_zero_payable_is_refused_at_issue_too(self, env: Env) -> None:
        invoice, _, _ = env.draft("100")
        with env.engine.begin() as connection:  # kalem donuk: test için trigger geçici kapatılır
            connection.execute(
                text("DISABLE TRIGGER dbo.TR_invoice_items_immutable ON dbo.invoice_items")
            )
            try:
                connection.execute(
                    text("UPDATE invoice_items SET line_total = 0 WHERE invoice_id = :i"),
                    {"i": invoice["id"]},
                )
            finally:
                connection.execute(
                    text("ENABLE TRIGGER dbo.TR_invoice_items_immutable ON dbo.invoice_items")
                )
        response = issue_invoice(env.client, env.fin_h, invoice["id"])
        assert response.status_code == 422
        assert error_of(response)["details"] == [{"field": "payable_total", "rule": "D14"}]
        assert status_of(env.engine, invoice["id"]) == "DRAFT" and env.ledger() == []

    def test_issue_waits_for_the_job_row_lock(self, env: Env) -> None:
        """Sefer kilidi GERÇEKTEN alınıyor mu? Başka bağlantı seferi tutarken düzenleme BEKLER."""
        invoice, jobs, _ = env.draft("100")
        holder, transaction = holding(env.engine, "transport_jobs", jobs[0]["id"])
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(issue_invoice, env.client, env.fin_h, invoice["id"])
                time.sleep(2.0)
                assert not future.done(), "düzenleme sefer kilidini BEKLEMEDİ"
                transaction.rollback()
                assert future.result(timeout=30).status_code == 200
        finally:
            holder.close()

    def test_issue_is_audited(self, env: Env) -> None:
        invoice, jobs, _ = env.issued("500")
        (row,) = audit_rows(env.engine, env.tenant_id, "INVOICE_ISSUED", invoice["id"])
        assert row["status"] == {"old": "DRAFT", "new": "ISSUED"}
        assert row["payable_total"]["new"] == "580.00"
        assert row["job_numbers"]["new"] == jobs[0]["job_number"]
        assert row["ledger_entry_id"]["new"] == env.ledger()[0]["id"]


# ============================================================================== iptal


class TestCancel:
    def test_at13_cancel_issued_reverses_the_debit_and_frees_the_jobs(self, env: Env) -> None:
        """AT-13: ISSUED iptal -> ters CARİ kaydı, seferler UNBILLED, eski kalemler pasif DURUR,
        aynı irsaliye yeni faturaya girebilir."""
        invoice, jobs, notes = env.issued("1000")
        response = cancel_invoice(env.client, env.fin_h, invoice["id"], "Hatalı tutar")
        assert response.status_code == 200, response.text
        cancelled = data_of(response)
        assert cancelled["status"] == "CANCELLED" and cancelled["cancelled_at"] is not None
        assert cancelled["issued_at"] is not None  # düzenlenmişti: bilgi KORUNUR
        assert [i["is_active"] for i in cancelled["items"]] == [False]  # silinmez, görünür kalır

        debit, reversal = env.ledger()
        assert reversal["entry_type"] == "REVERSAL" and reversal["reversal_of_id"] == debit["id"]
        assert (reversal["debit"], reversal["credit"]) == (D("0.00"), debit["debit"])
        assert reversal["party_id"] == env.customer and reversal["invoice_id"] == invoice["id"]
        assert balance(env.engine, env.customer) == D("0.00")
        assert job_state(env.engine, jobs[0]["id"]) == (
            "DELIVERED",
            "UNBILLED",
        )  # BR-INV-08: sefer iptal DEĞİL
        assert item_flags(env.engine, invoice["id"]) == [False]

        # aynı irsaliye yeniden faturalanabilir; eski kalem pasif kalır, yenisi aktif
        again = create(env.client, env.fin_h, body(env.customer, notes))
        assert again.status_code == 201, again.text
        assert item_flags(env.engine, invoice["id"]) == [False]
        assert active_items(env.engine, notes[0]) == 1
        assert [
            r["job_id"] for r in data_of(env.client.get(READY, headers=env.fin_h))
        ] == []  # yeni taslak tutuyor

    def test_cancelled_jobs_return_to_the_ready_list(self, env: Env) -> None:
        invoice, jobs, _ = env.issued("10", "20")
        assert data_of(env.client.get(READY, headers=env.fin_h)) == []
        cancel_invoice(env.client, env.fin_h, invoice["id"])
        ready = [r["job_id"] for r in data_of(env.client.get(READY, headers=env.fin_h))]
        assert sorted(ready) == sorted(j["id"] for j in jobs)

    def test_reissue_after_cancel_nets_the_balance_to_the_new_invoice_only(self, env: Env) -> None:
        invoice, _, notes = env.issued("1000")
        cancel_invoice(env.client, env.fin_h, invoice["id"])
        new = data_of(create(env.client, env.fin_h, body(env.customer, notes)))
        assert issue_invoice(env.client, env.fin_h, new["id"]).status_code == 200
        assert balance(env.engine, env.customer) == D(new["payable_total"])
        assert [e["entry_type"] for e in env.ledger()] == ["INVOICE", "REVERSAL", "INVOICE"]

    def test_reversal_is_dated_on_the_day_of_cancellation_not_the_invoice_date(
        self, env: Env
    ) -> None:
        """D-6: geçmiş dönem ekstresi değişmez; düzeltme iptal günü görünür."""
        invoice, _, _ = env.issued("100", invoice_date="2026-01-15")
        cancel_invoice(env.client, env.fin_h, invoice["id"])
        debit, reversal = env.ledger()
        assert debit["entry_date"] == date(2026, 1, 15)
        assert reversal["entry_date"] == today_istanbul()

    def test_cancel_draft_has_no_ledger_effect_and_frees_the_notes(self, env: Env) -> None:
        invoice, jobs, notes = env.draft("100")
        response = cancel_invoice(env.client, env.fin_h, invoice["id"])
        assert response.status_code == 200
        assert data_of(response)["status"] == "CANCELLED" and data_of(response)["issued_at"] is None
        assert env.ledger() == [] and item_flags(env.engine, invoice["id"]) == [False]
        assert job_state(env.engine, jobs[0]["id"]) == ("DELIVERED", "UNBILLED")
        assert create(env.client, env.fin_h, body(env.customer, notes)).status_code == 201

    def test_cancel_does_not_cancel_the_note_or_the_job(self, env: Env) -> None:
        """BR-INV-08."""
        invoice, jobs, notes = env.issued("100")
        cancel_invoice(env.client, env.fin_h, invoice["id"])
        assert job_state(env.engine, jobs[0]["id"])[0] == "DELIVERED"
        assert (
            scalar(env.engine, "SELECT status FROM transport_notes WHERE id = :n", n=notes[0])
            == "ISSUED"
        )

    @pytest.mark.parametrize(
        "payload", [{}, {"reason": ""}, {"unexpected": 1}, {"reason": "x" * 501}]
    )
    def test_reason_is_required_by_the_schema(self, env: Env, payload: dict[str, Any]) -> None:
        invoice, _, _ = env.issued("100")
        response = env.client.post(
            f"{INVOICES}/{invoice['id']}/cancel", json=payload, headers=env.fin_h
        )
        assert response.status_code == 422
        assert status_of(env.engine, invoice["id"]) == "ISSUED" and len(env.ledger()) == 1

    def test_blank_reason_is_refused_by_the_service(self, env: Env) -> None:
        invoice, _, _ = env.issued("100")
        response = cancel_invoice(env.client, env.fin_h, invoice["id"], "   ")
        assert response.status_code == 422
        assert error_of(response)["details"] == [{"field": "reason", "rule": "required"}]
        assert status_of(env.engine, invoice["id"]) == "ISSUED" and len(env.ledger()) == 1

    def test_second_cancel_is_a_conflict_and_keeps_the_first_reason(self, env: Env) -> None:
        invoice, _, _ = env.issued("100")
        assert (
            cancel_invoice(env.client, env.fin_h, invoice["id"], "ilk gerekçe").status_code == 200
        )
        second = cancel_invoice(env.client, env.fin_h, invoice["id"], "ikinci")
        assert second.status_code == 409 and error_of(second)["code"] == "INVALID_STATE_TRANSITION"
        assert (
            scalar(env.engine, "SELECT cancel_reason FROM invoices WHERE id = :i", i=invoice["id"])
            == "ilk gerekçe"
        )
        assert len(env.ledger()) == 2  # ikinci ters kayıt YAZILMADI

    def test_unknown_and_foreign_invoices_are_404(
        self, env: Env, client: TestClient, create_account: AccountFactory
    ) -> None:
        invoice, _, _ = env.draft("100")
        _, _, _, other_fin = setup(client, create_account)
        assert cancel_invoice(client, other_fin, invoice["id"]).status_code == 404
        assert cancel_invoice(client, env.fin_h, 999_999_999).status_code == 404
        assert status_of(env.engine, invoice["id"]) == "DRAFT"

    def test_cancel_is_atomic_when_the_reversal_fails(
        self, env: Env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.services.ledger_service import LedgerService

        invoice, jobs, _ = env.issued("100")

        def boom(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("boom")

        with monkeypatch.context() as patch:
            patch.setattr(LedgerService, "post_invoice_reversal", boom)
            failed = cancel_invoice(env.client, env.fin_h, invoice["id"])
        assert failed.status_code == 500 and "boom" not in failed.text
        assert status_of(env.engine, invoice["id"]) == "ISSUED"
        assert item_flags(env.engine, invoice["id"]) == [True]
        assert job_state(env.engine, jobs[0]["id"]) == ("DELIVERED", "INVOICED")
        assert len(env.ledger()) == 1
        assert cancel_invoice(env.client, env.fin_h, invoice["id"]).status_code == 200

    def test_issue_racing_cancel_ends_consistent(self, env: Env) -> None:
        """Düzenleme ile iptal aynı anda: ya (düzenle, sonra iptal) ya (iptal, düzenleme 409).
        Her iki sonuçta fatura CANCELLED ve cari bakiye SIFIR; deadlock (500) YOK."""
        for _ in range(4):
            invoice, jobs, _ = env.draft("100")
            with ThreadPoolExecutor(max_workers=2) as pool:
                issued = pool.submit(issue_invoice, env.client, env.fin_h, invoice["id"])
                cancelled = pool.submit(cancel_invoice, env.client, env.fin_h, invoice["id"])
                codes = (
                    issued.result(timeout=60).status_code,
                    cancelled.result(timeout=60).status_code,
                )
            assert codes in ((200, 200), (409, 200)), codes
            assert status_of(env.engine, invoice["id"]) == "CANCELLED"
            assert job_state(env.engine, jobs[0]["id"]) == ("DELIVERED", "UNBILLED")
            assert balance(env.engine, env.customer) == D("0.00")

    def test_cancel_waits_for_the_invoice_row_lock(self, env: Env) -> None:
        invoice, _, _ = env.issued("100")
        holder, transaction = holding(env.engine, "invoices", invoice["id"])
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(cancel_invoice, env.client, env.fin_h, invoice["id"])
                time.sleep(2.0)
                assert not future.done(), "iptal fatura kilidini BEKLEMEDİ"
                transaction.rollback()
                assert future.result(timeout=30).status_code == 200
        finally:
            holder.close()

    def test_cancel_issued_waits_for_the_job_row_lock(self, env: Env) -> None:
        invoice, jobs, _ = env.issued("100")
        holder, transaction = holding(env.engine, "transport_jobs", jobs[0]["id"])
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(cancel_invoice, env.client, env.fin_h, invoice["id"])
                time.sleep(2.0)
                assert not future.done(), "iptal sefer kilidini BEKLEMEDİ"
                transaction.rollback()
                assert future.result(timeout=30).status_code == 200
        finally:
            holder.close()

    def test_cancel_is_audited_with_reason_and_reversal(self, env: Env) -> None:
        invoice, _, _ = env.issued("100")
        cancel_invoice(env.client, env.fin_h, invoice["id"], "Yanlış müşteri")
        (row,) = audit_rows(env.engine, env.tenant_id, "INVOICE_CANCELLED", invoice["id"])
        assert row["status"] == {"old": "ISSUED", "new": "CANCELLED"}
        assert row["reason"]["new"] == "Yanlış müşteri"
        assert row["reversal_entry_id"]["new"] == env.ledger()[1]["id"]

    def test_draft_cancel_audit_has_no_reversal(self, env: Env) -> None:
        invoice, _, _ = env.draft("100")
        cancel_invoice(env.client, env.fin_h, invoice["id"])
        (row,) = audit_rows(env.engine, env.tenant_id, "INVOICE_CANCELLED", invoice["id"])
        assert (
            row["status"] == {"old": "DRAFT", "new": "CANCELLED"} and "reversal_entry_id" not in row
        )


# ============================================================================== resmî numara


class TestExternalNumber:
    def test_can_be_set_replaced_and_is_searchable(self, env: Env) -> None:
        invoice, _, _ = env.issued("100")
        response = set_external(env.client, env.fin_h, invoice["id"], "  GIB2026000123  ")
        assert response.status_code == 200
        assert data_of(response)["external_invoice_number"] == "GIB2026000123"  # kırpılır
        assert (
            data_of(set_external(env.client, env.fin_h, invoice["id"], "GIB2026000999"))[
                "external_invoice_number"
            ]
            == "GIB2026000999"
        )
        found = data_of(env.client.get(f"{INVOICES}?q=GIB2026000999", headers=env.fin_h))
        assert [i["id"] for i in found] == [invoice["id"]]
        # tutarlara dokunmaz
        assert (
            data_of(env.client.get(f"{INVOICES}/{invoice['id']}", headers=env.fin_h))[
                "payable_total"
            ]
            == invoice["payable_total"]
        )

    def test_only_an_issued_invoice_accepts_it(self, env: Env) -> None:
        draft, _, _ = env.draft("100")
        issued, _, _ = env.issued("100")
        cancel_invoice(env.client, env.fin_h, issued["id"])
        for invoice_id in (draft["id"], issued["id"]):
            response = set_external(env.client, env.fin_h, invoice_id, "X1")
            assert response.status_code == 409
            assert error_of(response)["details"] == [{"field": "status", "rule": "BR-INV-09"}]
            assert (
                scalar(
                    env.engine,
                    "SELECT external_invoice_number FROM invoices WHERE id = :i",
                    i=invoice_id,
                )
                is None
            )

    @pytest.mark.parametrize("value", ["", "   ", "x" * 31, None, 5])
    def test_invalid_values_are_422(self, env: Env, value: Any) -> None:
        invoice, _, _ = env.issued("100")
        assert set_external(env.client, env.fin_h, invoice["id"], value).status_code == 422
        assert (
            scalar(
                env.engine,
                "SELECT external_invoice_number FROM invoices WHERE id = :i",
                i=invoice["id"],
            )
            is None
        )

    def test_missing_and_extra_fields_are_422(self, env: Env) -> None:
        invoice, _, _ = env.issued("100")
        url = f"{INVOICES}/{invoice['id']}/external-number"
        assert env.client.patch(url, json={}, headers=env.fin_h).status_code == 422
        extra = env.client.patch(
            url, json={"external_invoice_number": "A", "x": 1}, headers=env.fin_h
        )
        assert extra.status_code == 422

    def test_same_value_writes_no_audit_and_unknown_invoice_is_404(self, env: Env) -> None:
        invoice, _, _ = env.issued("100")
        set_external(env.client, env.fin_h, invoice["id"], "A1")
        set_external(env.client, env.fin_h, invoice["id"], "A1")
        assert (
            len(audit_rows(env.engine, env.tenant_id, "INVOICE_EXTERNAL_NUMBER_SET", invoice["id"]))
            == 1
        )
        assert set_external(env.client, env.fin_h, 999_999_999, "A1").status_code == 404

    def test_service_trims_and_refuses_blank_on_its_own(
        self, env: Env, create_account: AccountFactory
    ) -> None:
        """Şema (`str_strip_whitespace`) ile servis AYRI savunmadır: servis doğrudan çağrılırsa da
        kırpar ve boşu reddeder."""
        from app.services.invoice_service import InvoiceService

        invoice, _, _ = env.issued("100")
        account = create_account(role="FINANCE", tenant_id=env.tenant_id)
        ctx = RequestContext(account.user_id, account.tenant_id, Role.FINANCE, account.email, "T")
        with Session(env.engine, expire_on_commit=False) as session:
            service = InvoiceService(session)
            with pytest.raises(AppError) as blank:
                service.set_external_number(ctx, invoice["id"], "   ")
            assert blank.value.code is ErrorCode.VALIDATION_ERROR
            result = service.set_external_number(ctx, invoice["id"], "  GIB-1  ")
        assert result.external_invoice_number == "GIB-1"

    def test_audit_has_old_and_new(self, env: Env) -> None:
        invoice, _, _ = env.issued("100")
        set_external(env.client, env.fin_h, invoice["id"], "A1")
        set_external(env.client, env.fin_h, invoice["id"], "A2")
        rows = audit_rows(env.engine, env.tenant_id, "INVOICE_EXTERNAL_NUMBER_SET", invoice["id"])
        assert [r["external_invoice_number"] for r in rows] == [
            {"old": None, "new": "A1"},
            {"old": "A1", "new": "A2"},
        ]

    def test_unchanged_value_also_waits_for_the_invoice_row_lock(self, env: Env) -> None:
        """Kilit ipucunun (UPDLOCK) KENDİ başına etkisi: aynı değerde UPDATE yoktur, yani yalnız
        okuma kilidi bekletir. İpucu kalkarsa diğer kilit testleri yine geçer, bu kırılır."""
        invoice, _, _ = env.issued("100")
        set_external(env.client, env.fin_h, invoice["id"], "A1")
        holder, transaction = holding(env.engine, "invoices", invoice["id"])
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(set_external, env.client, env.fin_h, invoice["id"], "A1")
                time.sleep(2.0)
                assert not future.done(), "okuma kilidini BEKLEMEDİ"
                transaction.rollback()
                assert future.result(timeout=30).status_code == 200
        finally:
            holder.close()


# ============================================================================== bağlı kurallar


class TestLinkedRules:
    def test_at17_note_of_an_active_invoice_cannot_be_cancelled(self, env: Env) -> None:
        invoice, _, notes = env.issued("100")
        response = cancel_note(env.client, env.op_h, notes[0])
        assert (
            response.status_code == 409
        )  # teslim edilmiş sefer (D6) ve faturalı: iki sebep de engeller
        assert (
            scalar(env.engine, "SELECT status FROM transport_notes WHERE id = :n", n=notes[0])
            == "ISSUED"
        )
        # fatura iptalinden sonra da D6 engeli sürer (sefer DELIVERED)
        cancel_invoice(env.client, env.fin_h, invoice["id"])
        assert cancel_note(env.client, env.op_h, notes[0]).status_code == 409

    def test_note_of_a_draft_invoice_cannot_be_cancelled_either(self, env: Env) -> None:
        _, _, notes = env.draft("100")
        assert cancel_note(env.client, env.op_h, notes[0]).status_code == 409

    def test_job_of_an_issued_invoice_cannot_be_cancelled(self, env: Env) -> None:
        _, jobs, _ = env.issued("100")
        response = cancel_job(env.client, env.op_h, jobs[0]["id"])
        assert (
            response.status_code == 409 and error_of(response)["code"] == "INVALID_STATE_TRANSITION"
        )
        assert job_state(env.engine, jobs[0]["id"]) == ("DELIVERED", "INVOICED")

    def test_invoiced_job_price_is_locked_until_the_invoice_is_cancelled(self, env: Env) -> None:
        """BR-JOB-03 + P4: INVOICED sefer fiyatı (PATCH ve toplu giriş) kilitli; iptalle açılır."""
        invoice, jobs, _ = env.issued("100")
        job = data_of(env.client.get(f"{JOBS}/{jobs[0]['id']}", headers=env.op_h))
        assert patch_job(env.client, env.op_h, job, unit_price="999").status_code == 409
        blocked = env.client.post(BULK, json=[bulk_item(job, unit_price="999")], headers=env.fin_h)
        assert blocked.status_code == 409
        assert error_of(blocked)["code"] == "INVALID_STATE_TRANSITION"

        cancel_invoice(env.client, env.fin_h, invoice["id"])
        job = data_of(env.client.get(f"{JOBS}/{jobs[0]['id']}", headers=env.op_h))
        assert patch_job(env.client, env.op_h, job, unit_price="999").status_code == 200

    def test_a_draft_does_not_lock_the_job_price_but_the_invoice_keeps_its_snapshot(
        self, env: Env
    ) -> None:
        invoice, jobs, _ = env.draft("100")
        job = data_of(env.client.get(f"{JOBS}/{jobs[0]['id']}", headers=env.op_h))
        assert patch_job(env.client, env.op_h, job, unit_price="999").status_code == 200
        issued = data_of(issue_invoice(env.client, env.fin_h, invoice["id"]))
        assert issued["items"][0]["unit_price"] == "100.00" and issued["subtotal"] == "100.00"


# ============================================================================== yetki


MATRIX = [
    ("ADMIN", True),
    ("FINANCE", True),
    ("VIEWER", False),
    ("OPERATOR", False),
    ("DISPATCHER", False),
]


class TestPermissions:
    @pytest.mark.parametrize(("role", "allowed"), MATRIX)
    def test_issue_matrix(
        self, env: Env, create_account: AccountFactory, role: str, allowed: bool
    ) -> None:
        invoice, _, _ = env.draft("100")
        headers = login_headers(env.client, create_account(role=role, tenant_id=env.tenant_id))
        response = issue_invoice(env.client, headers, invoice["id"])
        assert response.status_code == (200 if allowed else 403)
        if not allowed:
            assert status_of(env.engine, invoice["id"]) == "DRAFT" and env.ledger() == []

    @pytest.mark.parametrize(("role", "allowed"), MATRIX)
    def test_cancel_matrix(
        self, env: Env, create_account: AccountFactory, role: str, allowed: bool
    ) -> None:
        invoice, _, _ = env.issued("100")
        headers = login_headers(env.client, create_account(role=role, tenant_id=env.tenant_id))
        response = cancel_invoice(env.client, headers, invoice["id"])
        assert response.status_code == (200 if allowed else 403)
        if not allowed:
            assert status_of(env.engine, invoice["id"]) == "ISSUED" and len(env.ledger()) == 1

    @pytest.mark.parametrize(("role", "allowed"), MATRIX)
    def test_external_number_matrix(
        self, env: Env, create_account: AccountFactory, role: str, allowed: bool
    ) -> None:
        invoice, _, _ = env.issued("100")
        headers = login_headers(env.client, create_account(role=role, tenant_id=env.tenant_id))
        response = set_external(env.client, headers, invoice["id"], "A1")
        assert response.status_code == (200 if allowed else 403)

    def test_unauthenticated_is_401(self, client: TestClient) -> None:
        assert client.post(f"{INVOICES}/1/issue").status_code == 401
        assert client.post(f"{INVOICES}/1/cancel", json={"reason": "x"}).status_code == 401
        assert (
            client.patch(
                f"{INVOICES}/1/external-number", json={"external_invoice_number": "A"}
            ).status_code
            == 401
        )

    @pytest.mark.parametrize(
        ("method", "suffix", "payload", "role"),
        [
            ("post", "issue", None, "VIEWER"),
            ("post", "issue", None, "OPERATOR"),
            ("post", "cancel", {"reason": "x"}, "VIEWER"),
            ("post", "cancel", {"reason": "x"}, "DISPATCHER"),
            ("patch", "external-number", {"external_invoice_number": "A"}, "VIEWER"),
            ("patch", "external-number", {"external_invoice_number": "A"}, "OPERATOR"),
        ],
    )
    def test_endpoint_layer_refuses_before_the_service_is_reached(
        self,
        client: TestClient,
        create_account: AccountFactory,
        method: str,
        suffix: str,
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
            response = client.request(
                method, f"{INVOICES}/1/{suffix}", json=payload, headers=headers
            )
        finally:
            overrides.pop(get_invoice_service, None)
        assert response.status_code == 403 and called == []

    @pytest.mark.parametrize("role", [Role.OPERATOR, Role.DISPATCHER, Role.VIEWER])
    @pytest.mark.parametrize("call", ["issue", "cancel", "external"])
    def test_service_refuses_directly_second_layer(
        self, engine: Engine, create_account: AccountFactory, role: Role, call: str
    ) -> None:
        from app.services.invoice_service import InvoiceService

        account = create_account(role=role.value)
        ctx = RequestContext(account.user_id, account.tenant_id, role, account.email, "T")
        with Session(engine, expire_on_commit=False) as session, pytest.raises(AppError) as caught:
            service = InvoiceService(session)
            if call == "issue":
                service.issue(ctx, 1)
            elif call == "cancel":
                service.cancel(ctx, 1, "neden")
            else:
                service.set_external_number(ctx, 1, "A1")
        assert caught.value.code is ErrorCode.FORBIDDEN
