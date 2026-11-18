"""P4-4: cari hesap. Tahsilat, ters kayıt (D8), açılış (D9, yalnız ADMIN), ekstre ve bakiyeler.
Gerçek SQL Server + HTTP.

Kapsam: AT-15 (kısmi tahsilat), BR-LED-01..05, D8, D9, ekstre sınırları, sayfalama, bakiye işareti,
yarışlar (aynı kaydı iki kez ters çevirme, aynı müşteriye iki açılış), yetki (endpoint ve servis
katmanı AYRI AYRI) ve audit.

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
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.core.clock import today_istanbul
from app.core.context import RequestContext, Role
from app.core.errors import AppError, ErrorCode
from tests.integration.api_helpers import login_headers
from tests.integration.sql_helpers import run_sql
from tests.integration.test_invoice_lifecycle import (
    INVOICES,
    Env,
    balance,
    cancel_invoice,
    holding,
    ledger,
)
from tests.integration.transport_helpers import (
    AccountFactory,
    Headers,
    audit_rows,
    data_of,
    error_of,
    make_cards,
)

LEDGER = "/api/v1/ledger"
PARTIES = "/api/v1/parties"
D = Decimal


# ------------------------------------------------------------------------------------ yardımcılar


def pay(
    client: TestClient,
    headers: Headers,
    party_id: int,
    amount: Any,
    day: str = "2026-03-05",
    method: str = "BANK_TRANSFER",
    **extra: Any,
) -> Any:
    payload = {
        "party_id": party_id,
        "amount": amount,
        "payment_date": day,
        "payment_method": method,
        **extra,
    }
    return client.post(f"{LEDGER}/payments", json=payload, headers=headers)


def reverse(
    client: TestClient, headers: Headers, entry_id: int, reason: str = "Hatalı giriş"
) -> Any:
    return client.post(
        f"{LEDGER}/entries/{entry_id}/reverse", json={"reason": reason}, headers=headers
    )


def opening(
    client: TestClient,
    headers: Headers,
    party_id: int,
    amount: Any,
    direction: str = "DEBIT",
    day: str = "2026-01-01",
    **extra: Any,
) -> Any:
    payload = {
        "party_id": party_id,
        "amount": amount,
        "direction": direction,
        "entry_date": day,
        **extra,
    }
    return client.post(f"{LEDGER}/opening", json=payload, headers=headers)


def statement(client: TestClient, headers: Headers, party_id: int, **params: Any) -> Any:
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return client.get(f"{PARTIES}/{party_id}/statement?{query}", headers=headers)


class Books:
    """Bir şirket: müşteri kartı, FINANCE/ADMIN oturumları ve cari yardımcıları."""

    def __init__(self, env: Env) -> None:
        self.env = env
        self.client = env.client
        self.engine = env.engine
        self.fin_h = env.fin_h
        self.admin_h = login_headers(env.client, env.admin)
        self.customer = env.customer
        self.tenant_id = env.tenant_id

    def entries(self) -> list[dict[str, Any]]:
        return ledger(self.engine, self.tenant_id)

    def balance(self, party_id: int | None = None) -> Decimal:
        return balance(self.engine, party_id or self.customer)

    def other_customer(self) -> int:
        return make_cards(self.client, self.env.op_h)["customer_id"]


@pytest.fixture
def books(client: TestClient, engine: Engine, create_account: AccountFactory) -> Books:
    return Books(Env(client, engine, create_account))


# ============================================================================== tahsilat


class TestPayments:
    def test_at15_partial_payment_leaves_the_rest_and_the_statement_runs(
        self, books: Books
    ) -> None:
        """AT-15: borç 116.000, tahsilat 50.000 -> bakiye 66.000; ekstrede yürüyen bakiye doğru."""
        invoice, _, _ = books.env.issued("100000", invoice_date="2026-03-01")
        response = pay(
            books.client,
            books.fin_h,
            books.customer,
            "50000",
            method="BANK_TRANSFER",
            document_reference="DEKONT-77",
            invoice_id=invoice["id"],
        )
        assert response.status_code == 201, response.text
        entry = data_of(response)
        assert entry["entry_type"] == "PAYMENT" and entry["party_id"] == books.customer
        assert (entry["debit"], entry["credit"]) == ("0.00", "50000.00")
        assert (
            entry["payment_method"] == "BANK_TRANSFER"
            and entry["document_reference"] == "DEKONT-77"
        )
        assert (
            entry["invoice_id"] == invoice["id"]
            and entry["invoice_number"] == invoice["invoice_number"]
        )
        assert entry["reversed"] is False and entry["reversal_of_id"] is None
        assert books.balance() == D("66000.00")

        result = data_of(statement(books.client, books.fin_h, books.customer))
        assert result["opening_balance"] == "0.00" and result["closing_balance"] == "66000.00"
        assert (result["total_debit"], result["total_credit"]) == ("116000.00", "50000.00")
        assert [(e["entry_type"], e["balance"]) for e in result["entries"]] == [
            ("INVOICE", "116000.00"),
            ("PAYMENT", "66000.00"),
        ]
        rows = data_of(books.client.get(f"{PARTIES}/balances", headers=books.fin_h))
        assert [(r["party_id"], r["balance"]) for r in rows] == [(books.customer, "66000.00")]

    def test_payment_does_not_touch_the_invoice(self, books: Books) -> None:
        """`invoice_id` bilgi amaçlıdır: fatura durumu ve tutarları değişmez (BR-LED-03)."""
        invoice, _, _ = books.env.issued("100")
        pay(books.client, books.fin_h, books.customer, "120.00", invoice_id=invoice["id"])
        after = data_of(books.client.get(f"{INVOICES}/{invoice['id']}", headers=books.fin_h))
        assert after["status"] == "ISSUED" and after["payable_total"] == invoice["payable_total"]
        assert books.balance() == D("-4.00")  # borç 116 (100 + 20 KDV - 4 tevkifat), ödenen 120

    def test_overpayment_makes_the_balance_negative(self, books: Books) -> None:
        books.env.issued("1000")  # 1.160
        pay(books.client, books.fin_h, books.customer, "2000")
        assert books.balance() == D("-840.00")
        rows = data_of(books.client.get(f"{PARTIES}/balances", headers=books.fin_h))
        assert rows[0]["balance"] == "-840.00"  # negatif: müşteri avansı

    def test_inactive_customer_may_still_pay(self, books: Books) -> None:
        run_sql(books.engine, "UPDATE parties SET is_active = 0 WHERE id = :p", p=books.customer)
        assert pay(books.client, books.fin_h, books.customer, "10").status_code == 201

    @pytest.mark.parametrize(
        "mutation",
        [
            {"amount": "0"},
            {"amount": "-5"},
            {"amount": "10.005"},
            {"amount": None},
            {"payment_date": "bozuk"},
            {"payment_method": "BITCOIN"},
            {"unexpected": 1},
            {"party_id": 0},
            {"document_reference": "x" * 101},
        ],
    )
    def test_malformed_bodies_are_422_and_write_nothing(
        self, books: Books, mutation: dict[str, Any]
    ) -> None:
        payload = {
            "party_id": books.customer,
            "amount": "10",
            "payment_date": "2026-03-05",
            "payment_method": "CASH",
            **mutation,
        }
        response = books.client.post(f"{LEDGER}/payments", json=payload, headers=books.fin_h)
        assert response.status_code == 422
        assert books.entries() == []

    def test_a_future_date_is_refused(self, books: Books) -> None:
        tomorrow = date.fromordinal(today_istanbul().toordinal() + 1).isoformat()
        response = pay(books.client, books.fin_h, books.customer, "10", day=tomorrow)
        assert response.status_code == 422
        assert error_of(response)["details"] == [{"field": "payment_date", "rule": "future"}]
        assert (
            pay(
                books.client, books.fin_h, books.customer, "10", day=today_istanbul().isoformat()
            ).status_code
            == 201
        )

    def test_party_must_exist_in_this_tenant_and_be_a_customer(
        self, books: Books, client: TestClient, create_account: AccountFactory
    ) -> None:
        foreign = Env(client, books.engine, create_account)
        shipper_only = make_cards(client, books.env.op_h)["shipper_id"]
        for party_id, rule in (
            (999_999_999, "not_found"),
            (foreign.customer, "not_found"),
            (shipper_only, "party_role"),
        ):
            response = pay(client, books.fin_h, party_id, "10")
            assert response.status_code == 422, party_id
            assert error_of(response)["details"] == [{"field": "party_id", "rule": rule}]
        assert books.entries() == []

    def test_invoice_link_must_be_an_issued_invoice_of_the_same_customer(
        self, books: Books
    ) -> None:
        issued, _, _ = books.env.issued("100")
        draft, _, _ = books.env.draft("100")
        cancelled, _, _ = books.env.issued("100")
        cancel_invoice(books.client, books.fin_h, cancelled["id"])
        other_cards = make_cards(books.client, books.env.op_h)
        other_customer = other_cards["customer_id"]
        before = len(books.entries())
        cases = [
            (999_999_999, books.customer, "not_found"),
            (draft["id"], books.customer, "not_issued"),
            (cancelled["id"], books.customer, "not_issued"),
            (issued["id"], other_customer, "customer_mismatch"),
        ]
        for invoice_id, party_id, rule in cases:
            response = pay(books.client, books.fin_h, party_id, "10", invoice_id=invoice_id)
            assert response.status_code == 422, (invoice_id, rule)
            assert error_of(response)["details"] == [{"field": "invoice_id", "rule": rule}]
        assert len(books.entries()) == before

    def test_payment_is_audited(self, books: Books) -> None:
        entry = data_of(pay(books.client, books.fin_h, books.customer, "250.50", method="CHEQUE"))
        (row,) = audit_rows(books.engine, books.tenant_id, "LEDGER_PAYMENT_RECORDED", entry["id"])
        assert row["amount"]["new"] == "250.50" and row["payment_method"]["new"] == "CHEQUE"
        assert row["party_id"]["new"] == books.customer


# ============================================================================== ters kayıt


class TestReverse:
    def test_reversing_a_payment_restores_the_balance(self, books: Books) -> None:
        books.env.issued("100000")
        payment = data_of(pay(books.client, books.fin_h, books.customer, "50000"))
        response = reverse(books.client, books.fin_h, payment["id"], "Yanlış müşteri")
        assert response.status_code == 201, response.text
        reversal = data_of(response)
        assert reversal["entry_type"] == "REVERSAL" and reversal["reversal_of_id"] == payment["id"]
        assert (reversal["debit"], reversal["credit"]) == ("50000.00", "0.00")
        assert reversal["party_id"] == books.customer
        assert reversal["description"] == "Ters kayıt: Yanlış müşteri"
        assert reversal["entry_date"] == today_istanbul().isoformat()  # düzeltme günü
        assert books.balance() == D("116000.00")

        lines = data_of(statement(books.client, books.fin_h, books.customer))["entries"]
        by_id = {line["id"]: line for line in lines}
        assert (
            by_id[payment["id"]]["reversed"] is True and by_id[reversal["id"]]["reversed"] is False
        )

    def test_reversing_a_payment_keeps_the_original_row_untouched(self, books: Books) -> None:
        payment = data_of(pay(books.client, books.fin_h, books.customer, "75"))
        reverse(books.client, books.fin_h, payment["id"])
        rows = {e["id"]: e for e in books.entries()}
        assert rows[payment["id"]]["credit"] == D("75.00") and rows[payment["id"]]["debit"] == D(
            "0.00"
        )
        assert len(rows) == 2  # silinmez, değişmez: yalnız eklenir

    def test_d8_invoice_and_reversal_entries_cannot_be_reversed_by_hand(self, books: Books) -> None:
        invoice, _, _ = books.env.issued("100")
        debit_id = books.entries()[0]["id"]
        response = reverse(books.client, books.fin_h, debit_id)
        assert (
            response.status_code == 409 and error_of(response)["code"] == "INVALID_STATE_TRANSITION"
        )
        assert error_of(response)["details"] == [{"field": "entry", "rule": "D8"}]
        assert len(books.entries()) == 1 and books.balance() == D("116.00")

        cancel_invoice(
            books.client, books.fin_h, invoice["id"]
        )  # fatura iptali: borcu ters çevirir
        reversal_id = books.entries()[1]["id"]
        second = reverse(books.client, books.fin_h, reversal_id)
        assert second.status_code == 409 and error_of(second)["details"][0]["rule"] == "D8"
        assert len(books.entries()) == 2 and books.balance() == D("0.00")

    def test_a_record_is_reversed_at_most_once(self, books: Books) -> None:
        payment = data_of(pay(books.client, books.fin_h, books.customer, "10"))
        assert reverse(books.client, books.fin_h, payment["id"]).status_code == 201
        again = reverse(books.client, books.fin_h, payment["id"], "ikinci")
        assert again.status_code == 409
        assert error_of(again)["details"] == [{"field": "entry", "rule": "already_reversed"}]
        assert len(books.entries()) == 2

    def test_parallel_reversals_of_the_same_payment_yield_exactly_one(self, books: Books) -> None:
        payment = data_of(pay(books.client, books.fin_h, books.customer, "10"))
        with ThreadPoolExecutor(max_workers=6) as pool:
            responses = list(
                pool.map(lambda _: reverse(books.client, books.fin_h, payment["id"]), range(6))
            )
        assert sorted(r.status_code for r in responses) == [201] + [409] * 5
        assert books.balance() == D("0.00") and len(books.entries()) == 2

    def test_reversal_waits_for_the_entry_row_lock(self, books: Books) -> None:
        """Kayıt kilidi GERÇEKTEN alınıyor mu? Başka bağlantı satırı tutarken ters kayıt BEKLER."""
        payment = data_of(pay(books.client, books.fin_h, books.customer, "10"))
        holder, transaction = holding(books.engine, "ledger_entries", payment["id"])
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(reverse, books.client, books.fin_h, payment["id"])
                time.sleep(2.0)
                assert not future.done(), "ters kayıt satır kilidini BEKLEMEDİ"
                transaction.rollback()
                assert future.result(timeout=30).status_code == 201
        finally:
            holder.close()

    def test_opening_balance_can_be_reversed_and_then_entered_again(self, books: Books) -> None:
        first = data_of(opening(books.client, books.admin_h, books.customer, "500"))
        assert reverse(books.client, books.fin_h, first["id"], "Yanlış tutar").status_code == 201
        assert books.balance() == D("0.00")
        second = opening(books.client, books.admin_h, books.customer, "700")
        assert second.status_code == 201
        assert books.balance() == D("700.00")

    @pytest.mark.parametrize(
        "payload", [{}, {"reason": ""}, {"reason": "x" * 481}, {"reason": "a", "x": 1}]
    )
    def test_reason_is_required_by_the_schema(self, books: Books, payload: dict[str, Any]) -> None:
        payment = data_of(pay(books.client, books.fin_h, books.customer, "10"))
        response = books.client.post(
            f"{LEDGER}/entries/{payment['id']}/reverse", json=payload, headers=books.fin_h
        )
        assert response.status_code == 422 and len(books.entries()) == 1

    def test_blank_reason_is_refused_by_the_service(self, books: Books) -> None:
        payment = data_of(pay(books.client, books.fin_h, books.customer, "10"))
        response = reverse(books.client, books.fin_h, payment["id"], "   ")
        assert response.status_code == 422
        assert error_of(response)["details"] == [{"field": "reason", "rule": "required"}]
        assert len(books.entries()) == 1

    def test_unknown_and_foreign_entries_are_404(
        self, books: Books, client: TestClient, create_account: AccountFactory
    ) -> None:
        payment = data_of(pay(books.client, books.fin_h, books.customer, "10"))
        foreign = Env(client, books.engine, create_account)
        assert reverse(client, foreign.fin_h, payment["id"]).status_code == 404
        assert reverse(client, books.fin_h, 999_999_999).status_code == 404
        assert len(books.entries()) == 1

    def test_reversal_is_audited(self, books: Books) -> None:
        payment = data_of(pay(books.client, books.fin_h, books.customer, "10"))
        reversal = data_of(reverse(books.client, books.fin_h, payment["id"], "neden"))
        (row,) = audit_rows(books.engine, books.tenant_id, "LEDGER_ENTRY_REVERSED", reversal["id"])
        assert row["original_entry_id"]["new"] == payment["id"] and row["reason"]["new"] == "neden"
        assert row["original_type"]["new"] == "PAYMENT"


# ============================================================================== açılış


class TestOpening:
    def test_admin_enters_a_debit_opening_balance(self, books: Books) -> None:
        response = opening(books.client, books.admin_h, books.customer, "1000", day="2026-01-01")
        assert response.status_code == 201, response.text
        entry = data_of(response)
        assert entry["entry_type"] == "OPENING" and entry["entry_date"] == "2026-01-01"
        assert (entry["debit"], entry["credit"]) == ("1000.00", "0.00")
        assert entry["description"] == "Açılış bakiyesi"
        assert books.balance() == D("1000.00")

    def test_a_credit_opening_is_an_advance(self, books: Books) -> None:
        entry = data_of(opening(books.client, books.admin_h, books.customer, "300", "CREDIT"))
        assert (entry["debit"], entry["credit"]) == ("0.00", "300.00")
        assert books.balance() == D("-300.00")

    def test_br_led_05_only_the_admin_may_enter_it(self, books: Books) -> None:
        response = opening(books.client, books.fin_h, books.customer, "1000")
        assert response.status_code == 403 and books.entries() == []

    def test_d9_one_active_opening_per_customer(self, books: Books) -> None:
        assert opening(books.client, books.admin_h, books.customer, "1").status_code == 201
        second = opening(books.client, books.admin_h, books.customer, "2")
        assert second.status_code == 409 and error_of(second)["code"] == "INVALID_STATE_TRANSITION"
        assert error_of(second)["details"] == [{"field": "entry", "rule": "D9"}]
        assert len(books.entries()) == 1
        # başka müşteri etkilenmez
        assert opening(books.client, books.admin_h, books.other_customer(), "2").status_code == 201

    def test_other_entry_types_do_not_count_as_an_opening_balance(self, books: Books) -> None:
        """D9 yalnız ters çevrilmemiş OPENING'e bakar: önceki tahsilat/fatura açılışı engellemez."""
        books.env.issued("100")
        pay(books.client, books.fin_h, books.customer, "10")
        assert opening(books.client, books.admin_h, books.customer, "500").status_code == 201

    def test_parallel_openings_for_one_customer_yield_exactly_one(self, books: Books) -> None:
        with ThreadPoolExecutor(max_workers=5) as pool:
            responses = list(
                pool.map(
                    lambda _: opening(books.client, books.admin_h, books.customer, "10"), range(5)
                )
            )
        assert sorted(r.status_code for r in responses) == [201] + [409] * 4
        assert len(books.entries()) == 1

    def test_opening_waits_for_the_customer_row_lock(self, books: Books) -> None:
        """D9 yarışını kapatan kilit GERÇEKTEN alınıyor mu? Başka bağlantı müşteri satırını tutarken
        açılış girişi BEKLER (aksi hâlde iki paralel istek ikisi de ters çevrilmemiş tek OPENING
        kontrolünü geçerdi)."""
        holder, transaction = holding(books.engine, "parties", books.customer)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(opening, books.client, books.admin_h, books.customer, "10")
                time.sleep(2.0)
                assert not future.done(), "açılış müşteri kilidini BEKLEMEDİ"
                transaction.rollback()
                assert future.result(timeout=30).status_code == 201
        finally:
            holder.close()

    def test_customer_rules_and_validation(
        self, books: Books, client: TestClient, create_account: AccountFactory
    ) -> None:
        foreign = Env(client, books.engine, create_account)
        shipper_only = make_cards(client, books.env.op_h)["shipper_id"]
        for party_id, rule in (
            (999_999_999, "not_found"),
            (foreign.customer, "not_found"),
            (shipper_only, "party_role"),
        ):
            response = opening(client, books.admin_h, party_id, "10")
            assert response.status_code == 422
            assert error_of(response)["details"] == [{"field": "party_id", "rule": rule}]
        tomorrow = date.fromordinal(today_istanbul().toordinal() + 1).isoformat()
        future = opening(client, books.admin_h, books.customer, "10", day=tomorrow)
        assert error_of(future)["details"] == [{"field": "entry_date", "rule": "future"}]
        for bad in (
            {"amount": "0"},
            {"amount": "-1"},
            {"direction": "SIDEWAYS"},
            {"x": 1},
            {"entry_date": "bozuk"},
        ):
            payload = {
                "party_id": books.customer,
                "amount": "10",
                "direction": "DEBIT",
                "entry_date": "2026-01-01",
                **bad,
            }
            assert (
                client.post(f"{LEDGER}/opening", json=payload, headers=books.admin_h).status_code
                == 422
            )
        assert books.entries() == []

    def test_opening_is_audited(self, books: Books) -> None:
        entry = data_of(opening(books.client, books.admin_h, books.customer, "40", "CREDIT"))
        (row,) = audit_rows(books.engine, books.tenant_id, "LEDGER_OPENING_RECORDED", entry["id"])
        assert row["direction"]["new"] == "CREDIT" and row["amount"]["new"] == "40.00"


# ============================================================================== ekstre


class TestStatement:
    def _book(self, books: Books) -> dict[str, Any]:
        """OPENING +1.000 (1 Oca), INVOICE +116.000 (10 Şub), PAYMENT -50.000 (5 Mar)."""
        opening(books.client, books.admin_h, books.customer, "1000", day="2026-01-01")
        invoice, _, _ = books.env.issued("100000", invoice_date="2026-02-10")
        pay(books.client, books.fin_h, books.customer, "50000", day="2026-03-05")
        return invoice

    def test_full_statement_has_running_balance_and_totals(self, books: Books) -> None:
        invoice = self._book(books)
        result = data_of(statement(books.client, books.fin_h, books.customer))
        assert result["party_name"] == "Müşteri A.Ş." and result["currency"] == "TRY"
        assert result["opening_balance"] == "0.00" and result["closing_balance"] == "67000.00"
        assert (result["total_debit"], result["total_credit"]) == ("117000.00", "50000.00")
        assert [(e["entry_type"], e["entry_date"], e["balance"]) for e in result["entries"]] == [
            ("OPENING", "2026-01-01", "1000.00"),
            ("INVOICE", "2026-02-10", "117000.00"),
            ("PAYMENT", "2026-03-05", "67000.00"),
        ]
        assert result["entries"][1]["invoice_number"] == invoice["invoice_number"]

    def test_the_period_start_turns_earlier_entries_into_the_carried_balance(
        self, books: Books
    ) -> None:
        self._book(books)
        result = data_of(
            statement(books.client, books.fin_h, books.customer, **{"from": "2026-02-01"})
        )
        assert result["opening_balance"] == "1000.00" and result["closing_balance"] == "67000.00"
        assert (result["total_debit"], result["total_credit"]) == ("116000.00", "50000.00")
        assert [(e["entry_type"], e["balance"]) for e in result["entries"]] == [
            ("INVOICE", "117000.00"),
            ("PAYMENT", "67000.00"),
        ]

    def test_period_bounds_are_inclusive_on_both_ends(self, books: Books) -> None:
        self._book(books)

        def kinds(**params: str) -> list[str]:
            return [
                e["entry_type"]
                for e in data_of(statement(books.client, books.fin_h, books.customer, **params))[
                    "entries"
                ]
            ]

        assert kinds(**{"from": "2026-02-10", "to": "2026-02-10"}) == ["INVOICE"]
        on_the_day = data_of(
            statement(books.client, books.fin_h, books.customer, **{"from": "2026-02-10"})
        )
        assert on_the_day["opening_balance"] == "1000.00"  # fatura günü devire DAHİL DEĞİL
        # sınır günündeki hareket DÖNEM TOPLAMINA girer (satırlarla tutarlı)
        assert (on_the_day["total_debit"], on_the_day["total_credit"]) == ("116000.00", "50000.00")
        assert on_the_day["closing_balance"] == "67000.00"
        assert kinds(**{"from": "2026-02-11"}) == ["PAYMENT"]
        assert kinds(**{"to": "2026-02-09"}) == ["OPENING"]
        assert kinds(**{"from": "2026-03-06"}) == []

    def test_empty_period_still_reports_the_carried_and_closing_balance(self, books: Books) -> None:
        self._book(books)
        result = data_of(
            statement(books.client, books.fin_h, books.customer, **{"from": "2026-03-06"})
        )
        assert result["entries"] == [] and result["opening_balance"] == "67000.00"
        assert result["closing_balance"] == "67000.00"
        assert (result["total_debit"], result["total_credit"]) == ("0.00", "0.00")

    def test_paging_keeps_the_running_balance_and_the_period_figures(self, books: Books) -> None:
        self._book(books)
        page1 = statement(books.client, books.fin_h, books.customer, page=1, page_size=2)
        page2 = statement(books.client, books.fin_h, books.customer, page=2, page_size=2)
        meta = page1.json()["meta"]
        assert (meta["page"], meta["page_size"], meta["total"]) == (1, 2, 3)
        first, second = data_of(page1), data_of(page2)
        assert [e["balance"] for e in first["entries"]] == ["1000.00", "117000.00"]
        assert [e["balance"] for e in second["entries"]] == ["67000.00"]  # 1. sayfayı da kapsar
        for page in (first, second):
            assert page["opening_balance"] == "0.00" and page["closing_balance"] == "67000.00"
            assert page["total_debit"] == "117000.00"

    def test_entries_are_ordered_by_date_not_by_insertion_order(self, books: Books) -> None:
        """Geç girilen ama eski tarihli tahsilat, ekstrede TARİHİNE göre yer alır; yürüyen bakiye de
        tarih sırasını izler (id sırasını değil)."""
        invoice, _, _ = books.env.issued("1000", invoice_date="2026-06-01")  # 1.160, önce EKLENDİ
        pay(
            books.client, books.fin_h, books.customer, "200", day="2026-05-01"
        )  # sonra eklendi, daha ESKİ
        entries = data_of(statement(books.client, books.fin_h, books.customer))["entries"]
        assert [(e["entry_type"], e["entry_date"], e["balance"]) for e in entries] == [
            ("PAYMENT", "2026-05-01", "-200.00"),
            ("INVOICE", "2026-06-01", "960.00"),
        ]
        assert invoice["payable_total"] == "1160.00"

    def test_same_day_entries_follow_insertion_order(self, books: Books) -> None:
        first = data_of(pay(books.client, books.fin_h, books.customer, "10", day="2026-04-01"))
        second = data_of(pay(books.client, books.fin_h, books.customer, "20", day="2026-04-01"))
        entries = data_of(statement(books.client, books.fin_h, books.customer))["entries"]
        assert [e["id"] for e in entries] == [first["id"], second["id"]]
        assert [e["balance"] for e in entries] == ["-10.00", "-30.00"]

    def test_reversals_show_up_with_their_invoice_and_the_original_is_flagged(
        self, books: Books
    ) -> None:
        invoice, _, _ = books.env.issued("100", invoice_date="2026-02-10")
        cancel_invoice(books.client, books.fin_h, invoice["id"])
        entries = data_of(statement(books.client, books.fin_h, books.customer))["entries"]
        assert [e["entry_type"] for e in entries] == ["INVOICE", "REVERSAL"]  # iptal günü sonradır
        by_type = {e["entry_type"]: e for e in entries}
        assert by_type["INVOICE"]["reversed"] is True and by_type["REVERSAL"]["reversed"] is False
        assert by_type["REVERSAL"]["invoice_number"] == invoice["invoice_number"]
        assert (
            data_of(statement(books.client, books.fin_h, books.customer))["closing_balance"]
            == "0.00"
        )

    def test_entries_of_other_customers_are_never_mixed_in(self, books: Books) -> None:
        other = books.other_customer()
        pay(books.client, books.fin_h, other, "999")
        pay(books.client, books.fin_h, books.customer, "1")
        mine = data_of(statement(books.client, books.fin_h, books.customer))
        assert [e["credit"] for e in mine["entries"]] == ["1.00"] and mine[
            "closing_balance"
        ] == "-1.00"

    def test_party_without_entries_and_unknown_or_foreign_party(
        self, books: Books, client: TestClient, create_account: AccountFactory
    ) -> None:
        empty = data_of(statement(client, books.fin_h, books.customer))
        assert empty["entries"] == [] and empty["closing_balance"] == "0.00"
        foreign = Env(client, books.engine, create_account)
        assert statement(client, books.fin_h, foreign.customer).status_code == 404
        assert statement(client, books.fin_h, 999_999_999).status_code == 404

    @pytest.mark.parametrize(
        "params",
        ["from=bozuk", "to=bozuk", "from=2026-05-01&to=2026-04-01", "page=0", "page_size=101"],
    )
    def test_invalid_parameters_are_422(self, books: Books, params: str) -> None:
        response = books.client.get(
            f"{PARTIES}/{books.customer}/statement?{params}", headers=books.fin_h
        )
        assert response.status_code == 422


# ============================================================================== bakiyeler


class TestBalances:
    def test_sorted_by_balance_with_totals_and_dates(self, books: Books) -> None:
        a, b, c = books.customer, books.other_customer(), books.other_customer()
        pay(books.client, books.fin_h, b, "30", day="2026-02-01")
        opening(books.client, books.admin_h, a, "500", day="2026-01-01")
        opening(books.client, books.admin_h, c, "80", "CREDIT", day="2026-01-01")
        pay(books.client, books.fin_h, a, "100", day="2026-03-01")
        rows = data_of(books.client.get(f"{PARTIES}/balances", headers=books.fin_h))
        assert [(r["party_id"], r["balance"]) for r in rows] == [
            (a, "400.00"),
            (b, "-30.00"),
            (c, "-80.00"),
        ]
        first = rows[0]
        assert (first["total_debit"], first["total_credit"], first["entry_count"]) == (
            "500.00",
            "100.00",
            2,
        )
        assert first["last_entry_date"] == "2026-03-01" and first["party_name"] == "Müşteri A.Ş."

    def test_zero_balances_are_hidden_unless_asked_for(self, books: Books) -> None:
        invoice, _, _ = books.env.issued("100")
        cancel_invoice(books.client, books.fin_h, invoice["id"])  # bakiye 0
        other = books.other_customer()
        pay(books.client, books.fin_h, other, "5")
        default = data_of(books.client.get(f"{PARTIES}/balances", headers=books.fin_h))
        assert [r["party_id"] for r in default] == [other]
        everything = data_of(
            books.client.get(f"{PARTIES}/balances?include_zero=true", headers=books.fin_h)
        )
        assert {r["party_id"] for r in everything} == {other, books.customer}
        zero = next(r for r in everything if r["party_id"] == books.customer)
        assert zero["balance"] == "0.00" and zero["entry_count"] == 2

    def test_search_paging_and_total(self, books: Books) -> None:
        others = [books.other_customer() for _ in range(2)]
        for party in (books.customer, *others):
            pay(books.client, books.fin_h, party, "10")
        listed = books.client.get(f"{PARTIES}/balances?page=1&page_size=2", headers=books.fin_h)
        assert len(data_of(listed)) == 2 and listed.json()["meta"]["total"] == 3
        assert (
            len(
                data_of(
                    books.client.get(f"{PARTIES}/balances?page=2&page_size=2", headers=books.fin_h)
                )
            )
            == 1
        )
        assert (
            len(data_of(books.client.get(f"{PARTIES}/balances?q=Müşteri", headers=books.fin_h)))
            == 3
        )
        assert (
            data_of(books.client.get(f"{PARTIES}/balances?q=Yokböyleşirket", headers=books.fin_h))
            == []
        )
        assert data_of(books.client.get(f"{PARTIES}/balances?q=%25", headers=books.fin_h)) == []

    def test_tenant_isolation(
        self, books: Books, client: TestClient, create_account: AccountFactory
    ) -> None:
        pay(books.client, books.fin_h, books.customer, "10")
        foreign = Env(client, books.engine, create_account)
        assert data_of(client.get(f"{PARTIES}/balances", headers=foreign.fin_h)) == []

    def test_fixed_path_is_not_shadowed_and_the_id_route_still_works(self, books: Books) -> None:
        """`/parties/balances` bir `{party_id}` olarak okunsaydı 422 verirdi; `/parties/{id}` (kart)
        ve `/parties/{id}/statement` yine çalışmalı."""
        assert books.client.get(f"{PARTIES}/balances", headers=books.fin_h).status_code == 200
        card = books.client.get(f"{PARTIES}/{books.customer}", headers=books.admin_h)
        assert card.status_code == 200 and data_of(card)["id"] == books.customer

    @pytest.mark.parametrize("query", ["page=0", "page_size=101", "include_zero=belki"])
    def test_invalid_parameters_are_422(self, books: Books, query: str) -> None:
        assert (
            books.client.get(f"{PARTIES}/balances?{query}", headers=books.fin_h).status_code == 422
        )


# ============================================================================== yetki


READ_MATRIX = [
    ("ADMIN", 200),
    ("FINANCE", 200),
    ("VIEWER", 200),
    ("OPERATOR", 403),
    ("DISPATCHER", 403),
]
WRITE_MATRIX = [
    ("ADMIN", 201),
    ("FINANCE", 201),
    ("VIEWER", 403),
    ("OPERATOR", 403),
    ("DISPATCHER", 403),
]
OPENING_MATRIX = [
    ("ADMIN", 201),
    ("FINANCE", 403),
    ("VIEWER", 403),
    ("OPERATOR", 403),
    ("DISPATCHER", 403),
]


class TestPermissions:
    def _as(self, books: Books, create_account: AccountFactory, role: str) -> Headers:
        return login_headers(books.client, create_account(role=role, tenant_id=books.tenant_id))

    @pytest.mark.parametrize(("role", "expected"), READ_MATRIX)
    def test_read_matrix(
        self, books: Books, create_account: AccountFactory, role: str, expected: int
    ) -> None:
        headers = self._as(books, create_account, role)
        assert statement(books.client, headers, books.customer).status_code == expected
        assert books.client.get(f"{PARTIES}/balances", headers=headers).status_code == expected

    @pytest.mark.parametrize(("role", "expected"), WRITE_MATRIX)
    def test_payment_and_reverse_matrix(
        self, books: Books, create_account: AccountFactory, role: str, expected: int
    ) -> None:
        headers = self._as(books, create_account, role)
        target = data_of(pay(books.client, books.fin_h, books.customer, "10"))
        assert pay(books.client, headers, books.customer, "5").status_code == expected
        assert reverse(books.client, headers, target["id"]).status_code == expected
        if expected == 403:
            assert len(books.entries()) == 1  # reddedilen çağrılar hiçbir şey yazmadı

    @pytest.mark.parametrize(("role", "expected"), OPENING_MATRIX)
    def test_opening_matrix(
        self, books: Books, create_account: AccountFactory, role: str, expected: int
    ) -> None:
        headers = self._as(books, create_account, role)
        assert opening(books.client, headers, books.customer, "5").status_code == expected

    def test_unauthenticated_is_401(self, client: TestClient) -> None:
        assert client.get(f"{PARTIES}/balances").status_code == 401
        assert client.get(f"{PARTIES}/1/statement").status_code == 401
        assert client.post(f"{LEDGER}/payments", json={}).status_code == 401
        assert client.post(f"{LEDGER}/entries/1/reverse", json={"reason": "x"}).status_code == 401
        assert client.post(f"{LEDGER}/opening", json={}).status_code == 401

    @pytest.mark.parametrize(
        ("method", "path", "payload", "role"),
        [
            ("get", f"{PARTIES}/balances", None, "OPERATOR"),
            ("get", f"{PARTIES}/1/statement", None, "DISPATCHER"),
            ("post", f"{LEDGER}/payments", {}, "VIEWER"),
            ("post", f"{LEDGER}/payments", {}, "OPERATOR"),
            ("post", f"{LEDGER}/entries/1/reverse", {"reason": "x"}, "VIEWER"),
            ("post", f"{LEDGER}/opening", {}, "FINANCE"),
            ("post", f"{LEDGER}/opening", {}, "OPERATOR"),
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
        from app.api.deps import get_ledger_service

        called: list[str] = []

        class Spy:
            def __getattr__(self, name: str) -> Any:
                called.append(name)
                raise AssertionError(f"servis çağrıldı: {name}")

        admin = create_account(role="ADMIN")
        headers = login_headers(client, create_account(role=role, tenant_id=admin.tenant_id))
        overrides = client.app.dependency_overrides  # type: ignore[attr-defined]
        overrides[get_ledger_service] = lambda: Spy()
        try:
            response = client.request(method, path, json=payload, headers=headers)
        finally:
            overrides.pop(get_ledger_service, None)
        assert response.status_code == 403 and called == []

    @pytest.mark.parametrize(
        ("role", "call"),
        [
            (role, call)
            for role in (Role.OPERATOR, Role.DISPATCHER, Role.VIEWER, Role.FINANCE)
            for call in ("payment", "reverse", "opening", "statement", "balances")
            if not (
                (role is Role.FINANCE and call != "opening")  # FINANCE yazar ve okur
                or (role is Role.VIEWER and call in ("statement", "balances"))  # VIEWER okur
            )
        ],
    )
    def test_service_refuses_directly_second_layer(
        self, engine: Engine, create_account: AccountFactory, role: Role, call: str
    ) -> None:
        from app.schemas.ledger import OpeningCreate, PaymentCreate
        from app.services.ledger_service import LedgerService

        account = create_account(role=role.value)
        ctx = RequestContext(account.user_id, account.tenant_id, role, account.email, "T")
        with Session(engine, expire_on_commit=False) as session, pytest.raises(AppError) as caught:
            service = LedgerService(session)
            if call == "payment":
                service.record_payment(
                    ctx,
                    PaymentCreate(
                        party_id=1,
                        amount=D("1"),
                        payment_date=date(2026, 1, 1),
                        payment_method="CASH",
                    ),
                )
            elif call == "reverse":
                service.reverse_entry(ctx, 1, "neden")
            elif call == "opening":
                service.record_opening(
                    ctx,
                    OpeningCreate(
                        party_id=1, amount=D("1"), direction="DEBIT", entry_date=date(2026, 1, 1)
                    ),
                )
            elif call == "statement":
                service.statement(ctx, 1, date_from=None, date_to=None, page=1, page_size=10)
            else:
                service.balances(ctx, q=None, include_zero=False, page=1, page_size=10)
        assert caught.value.code is ErrorCode.FORBIDDEN
