"""P7: özet ekranı (dashboard). Gerçek SQL Server + HTTP.

Elle hesaplanmış bir "dükkân" kurulur ve panonun HER sayısı elle çıkarılan değerle karşılaştırılır.
Ayrıca: listelerle tutarlılık (pano, ready-items / bakiyeler / fatura / gider listeleriyle AYNI
sayıyı vermeli), rol görünürlüğü (izni olmayan kart `null`; verisi sorgulanmaz bile), dönem
sınırları, salt-okunurluk, sorgu sayısı, tenant izolasyonu ve boş şirket.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event
from sqlalchemy.orm import Session

from app.core.clock import today_istanbul
from app.core.context import RequestContext
from app.core.errors import AppError, ErrorCode
from app.services.dashboard_service import DashboardService, month_keys, period_of
from tests.integration.api_helpers import login_headers
from tests.integration.sql_helpers import run_sql, scalar
from tests.integration.test_expenses import add as add_expense
from tests.integration.test_expenses import cancel as cancel_expense
from tests.integration.test_invoice_lifecycle import Env, cancel_invoice
from tests.integration.test_ledger import opening, pay, reverse
from tests.integration.test_note_lifecycle import cancel_job
from tests.integration.test_ready_items_bulk_pricing import delivered, without_customer
from tests.integration.transport_helpers import (
    AccountFactory,
    Headers,
    data_of,
    issue,
    make_cards,
    ready_job,
)

SUMMARY = "/api/v1/dashboard/summary"
D = Decimal


# ------------------------------------------------------------------------------------ yardımcılar


def iso(day: date) -> str:
    return day.isoformat()


def first_of_previous_month(today: date) -> date:
    return (today.replace(day=1) - timedelta(days=1)).replace(day=1)


def get(client: TestClient, headers: Headers, **params: Any) -> Any:
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return client.get(f"{SUMMARY}?{query}" if query else SUMMARY, headers=headers)


@contextmanager
def captured_sql(engine: Engine) -> Iterator[list[str]]:
    statements: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


class World:
    """Elle hesaplanmış dükkân. Bu ay: B, geçen ay: P.

    İŞLER   3 taslak (1'i iptal -> 2 taslak, 1 iptal) · 1 yolda · 9 teslim edilmiş:
            hazır: A (sefer 1.000) + B (18 ton, faturalanacak 25 x 100 = 2.500) + C (sefer 500)
                   + X (700; faturası iptal edildi, havuza döndü)                  -> 4 iş, 4.700
            eksik: fiyatsız + müşterisiz                                           -> 2 iş
            faturada: 10.000 (düzenlendi) + 2.500 (düzenlendi, geçen ay)
            taslakta tutulan: Y (300; taslak faturada, hazır DEĞİL)
    FATURA  bu ay 10.000 (+KDV 2.000 -tev 400 = 11.600) · geçen ay 2.500 (2.900) · iptal/taslak yok
    CARİ    müşteri1: 11.600 + 2.900 - 1.600 tahsilat = 12.900 (iptal faturanın borcu: 0)
            müşteri2: açılış 3.000 · müşteri3: 500 avans (negatif, listede YOK)
    GİDER   araç1: bu ay 1.000 + 500, geçen ay 300 (iptal 9.999 ve 2 yıl önceki 7.777 sayılmaz)
            araç2: bu ay 2.000
    """

    def __init__(self, client: TestClient, engine: Engine, create_account: AccountFactory) -> None:
        self.client, self.engine, self.create_account = client, engine, create_account
        self.env = Env(client, engine, create_account)
        env = self.env
        self.today = today_istanbul()
        self.prev = first_of_previous_month(self.today)
        admin_h = login_headers(client, env.admin)
        cards = env.cards

        # --- işler
        drafts = [ready_job(client, env.op_h, cards) for _ in range(3)]
        assert cancel_job(client, env.op_h, drafts[0]["id"]).status_code == 200
        dispatched = ready_job(client, env.op_h, cards)
        assert issue(client, env.op_h, dispatched["id"]).status_code == 201
        delivered(client, env.op_h, cards, price_type="PER_TRIP", unit_price="1000")  # A
        delivered(  # B
            client, env.op_h, cards, actual_quantity="18", billable_quantity="25", unit_price="100"
        )
        delivered(client, env.op_h, cards, price_type="PER_TRIP", unit_price="500")  # C
        delivered(client, env.op_h, cards)  # fiyatsız
        without_customer(client, env.op_h, delivered(client, env.op_h, cards, unit_price="5"))

        # --- faturalar
        env.issued("10000", invoice_date=iso(self.today))
        env.issued("2500", invoice_date=iso(self.prev))
        cancelled, _, _ = env.issued("700", invoice_date=iso(self.today))  # X
        assert cancel_invoice(client, env.fin_h, cancelled["id"]).status_code == 200
        env.draft("300", invoice_date=iso(self.today))  # Y: taslakta tutulur

        # --- cari
        self.customer2 = make_cards(client, env.op_h)["customer_id"]
        self.customer3 = make_cards(client, env.op_h)["customer_id"]
        assert pay(client, env.fin_h, env.customer, "1600", day=iso(self.today)).status_code == 201
        assert (
            opening(client, admin_h, self.customer2, "3000", day=iso(self.prev)).status_code == 201
        )
        assert pay(client, env.fin_h, self.customer3, "500", day=iso(self.today)).status_code == 201
        # müşteri4: 100 tahsilat girilip ters çevrildi -> bakiye TAM SIFIR (borçlu listede YOK)
        self.customer4 = make_cards(client, env.op_h)["customer_id"]
        wrong = data_of(pay(client, env.fin_h, self.customer4, "100", day=iso(self.today)))
        assert reverse(client, env.fin_h, wrong["id"]).status_code == 201

        # --- giderler
        self.vehicle1 = cards["vehicle_id"]
        self.vehicle2 = make_cards(client, env.op_h)["vehicle_id"]
        op = env.op_h
        add_expense(client, op, self.vehicle1, amount="1000", expense_date=iso(self.today))
        add_expense(client, op, self.vehicle1, amount="500", expense_date=iso(self.today))
        add_expense(client, op, self.vehicle1, amount="300", expense_date=iso(self.prev))
        add_expense(client, op, self.vehicle2, amount="2000", expense_date=iso(self.today))
        wrong = data_of(
            add_expense(client, op, self.vehicle1, amount="9999", expense_date=iso(self.today))
        )
        assert cancel_expense(client, op, wrong["id"]).status_code == 200
        old = self.today.replace(year=self.today.year - 2)
        add_expense(client, op, self.vehicle1, amount="7777", expense_date=iso(old))

    def summary(self, headers: Headers | None = None, **params: Any) -> dict[str, Any]:
        response = get(self.client, headers or self.env.fin_h, **params)
        assert response.status_code == 200, response.text
        return dict(data_of(response))

    def admin(self) -> Headers:
        return login_headers(self.client, self.env.admin)

    def as_role(self, role: str) -> Headers:
        account = self.create_account(role=role, tenant_id=self.env.tenant_id)
        return login_headers(self.client, account)


@pytest.fixture
def world(client: TestClient, engine: Engine, create_account: AccountFactory) -> World:
    return World(client, engine, create_account)


# ============================================================================== elle hesap


class TestNumbers:
    def test_every_card_matches_the_hand_calculation(self, world: World) -> None:
        data = world.summary(world.admin())
        assert data["currency"] == "TRY" and data["months"] == 6

        # İŞLER: 2 taslak (3'ten 1'i iptal), 1 yolda, 9 teslim, 1 iptal
        assert data["jobs"] == {
            "draft": 2,
            "dispatched": 1,
            "open_total": 3,
            "delivered_in_period": 9,
            "cancelled_in_period": 1,
        }
        # FATURALANMAMIŞ: A 1.000 + B 2.500 + C 500 + X 700 = 4.700 (4 iş); eksik 2; Y taslakta
        assert data["unbilled"] == {
            "ready_count": 4,
            "ready_total": "4700.00",
            "incomplete_count": 2,
        }
        # EN BORÇLU: müşteri1 12.900, müşteri2 3.000; müşteri3 avans (negatif) YOK
        debtors = data["debtors"]
        assert [(d["party_id"], d["balance"]) for d in debtors["top"]] == [
            (world.env.customer, "12900.00"),
            (world.customer2, "3000.00"),
        ]
        assert debtors["debtor_count"] == 2 and debtors["total_receivable"] == "15900.00"
        assert all(d["party_name"] for d in debtors["top"])

        # AYLIK: fatura KDV HARİÇ (iptal/taslak yok), gider KDV DAHİL (iptal ve eski yok)
        months = data["monthly"]
        assert len(months) == 6
        this, last = months[-1], months[-2]
        assert this["month"] == world.today.strftime("%Y-%m")
        assert last["month"] == world.prev.strftime("%Y-%m")
        assert (this["invoiced"], this["invoice_count"]) == ("10000.00", 1)
        assert (last["invoiced"], last["invoice_count"]) == ("2500.00", 1)
        assert (this["expenses"], this["expense_count"]) == ("3500.00", 3)
        assert (last["expenses"], last["expense_count"]) == ("300.00", 1)
        for empty in months[:-2]:
            assert (empty["invoiced"], empty["expenses"]) == ("0.00", "0.00")
            assert (empty["invoice_count"], empty["expense_count"]) == (0, 0)
        assert "KDV" in data["monthly_note"] and "kâr" in data["monthly_note"]

        # ARAÇ MASRAFLARI: araç2 2.000 (1), araç1 1.800 (3): toplamı en yüksek önce
        assert [(v["vehicle_id"], v["total"], v["count"]) for v in data["vehicle_expenses"]] == [
            (world.vehicle2, "2000.00", 1),
            (world.vehicle1, "1800.00", 3),
        ]

    def test_the_period_follows_the_months_parameter(self, world: World) -> None:
        one = world.summary(world.admin(), months=1)
        assert one["months"] == 1 and [m["month"] for m in one["monthly"]] == [
            world.today.strftime("%Y-%m")
        ]
        assert one["monthly"][0]["invoiced"] == "10000.00"
        assert one["monthly"][0]["expenses"] == "3500.00"
        # yalnız bu ayın giderleri: geçen ayki 300 araç1'den çıkar
        assert [(v["vehicle_id"], v["total"]) for v in one["vehicle_expenses"]] == [
            (world.vehicle2, "2000.00"),
            (world.vehicle1, "1500.00"),
        ]
        assert one["date_from"] == iso(world.today.replace(day=1))
        # ŞU AN'ı gösteren kartlar dönemden bağımsızdır
        assert one["unbilled"]["ready_total"] == "4700.00" and one["debtors"]["debtor_count"] == 2

        twenty_four = world.summary(world.admin(), months=24)
        assert len(twenty_four["monthly"]) == 24 and twenty_four["months"] == 24
        # 24 ay = bu ay dahil 23 ay geriye; tam 2 yıl önceki 7.777 dönemin DIŞINDA kalır
        total_expenses = sum(D(m["expenses"]) for m in twenty_four["monthly"])
        assert total_expenses == D("3800.00")

    def test_default_period_is_six_months_in_ascending_order_with_zero_filled_gaps(
        self, world: World
    ) -> None:
        months = [m["month"] for m in world.summary(world.admin())["monthly"]]
        assert months == sorted(months) and len(set(months)) == 6
        first, _ = period_of(world.today, 6)
        assert months == [f"{y:04d}-{m:02d}" for y, m in month_keys(first, 6)]

    def test_the_monthly_figures_are_never_netted_into_a_profit(self, world: World) -> None:
        data = world.summary(world.admin())
        assert not any("profit" in key or "net" in key for key in data["monthly"][0])
        assert data["monthly_note"].startswith("Fatura tutarları KDV hariçtir")


class TestTimeWindowsAndGuards:
    """Kuralın TEK başına sınanması: başka koşul onu maskelemesin (ham SQL ile tutarsız durum)."""

    def test_delivered_and_cancelled_counts_follow_the_period(self, world: World) -> None:
        before = world.summary(world.admin())["jobs"]
        assert before["delivered_in_period"] == 9 and before["cancelled_in_period"] == 1
        long_ago = "DATEADD(year, -2, SYSUTCDATETIME())"
        run_sql(
            world.engine,
            f"UPDATE TOP (1) transport_jobs SET delivered_at = {long_ago} "
            "WHERE tenant_id = :t AND execution_status = 'DELIVERED'",
            t=world.env.tenant_id,
        )
        run_sql(
            world.engine,
            f"UPDATE transport_jobs SET updated_at = {long_ago} "
            "WHERE tenant_id = :t AND execution_status = 'CANCELLED'",
            t=world.env.tenant_id,
        )
        after = world.summary(world.admin())["jobs"]
        assert after["delivered_in_period"] == 8 and after["cancelled_in_period"] == 0
        assert (after["draft"], after["dispatched"]) == (2, 1)  # "şu an" kartları dönemden bağımsız

        # dönemden SONRA (gelecek): bir teslim ve iptal daha dönem dışında kalır (üst sınır)
        future = "DATEADD(month, 3, SYSUTCDATETIME())"
        run_sql(
            world.engine,
            f"UPDATE TOP (1) transport_jobs SET delivered_at = {future} "
            "WHERE tenant_id = :t AND execution_status = 'DELIVERED' "
            "AND delivered_at < DATEADD(day, 1, SYSUTCDATETIME()) "
            "AND delivered_at > DATEADD(year, -1, SYSUTCDATETIME())",
            t=world.env.tenant_id,
        )
        later = world.summary(world.admin())["jobs"]
        assert later["delivered_in_period"] == 7

    def test_a_cancellation_after_the_period_is_not_counted(self, world: World) -> None:
        assert world.summary(world.admin())["jobs"]["cancelled_in_period"] == 1
        run_sql(
            world.engine,
            "UPDATE transport_jobs SET updated_at = DATEADD(month, 3, SYSUTCDATETIME()) "
            "WHERE tenant_id = :t AND execution_status = 'CANCELLED'",
            t=world.env.tenant_id,
        )
        assert world.summary(world.admin())["jobs"]["cancelled_in_period"] == 0

    def test_an_invoiced_job_without_an_active_item_is_still_not_unbilled(
        self, world: World
    ) -> None:
        """`INVOICED` sefer, aktif kalemi olmasa da (tutarsız durum) faturalanmamış SAYILMAZ."""
        job = delivered(
            world.client, world.env.op_h, world.env.cards, price_type="PER_TRIP", unit_price="900"
        )
        assert world.summary()["unbilled"]["ready_count"] == 5
        run_sql(
            world.engine,
            "UPDATE transport_jobs SET invoicing_status = 'INVOICED' WHERE id = :i",
            i=job["id"],
        )
        card = world.summary()["unbilled"]
        assert (card["ready_count"], card["ready_total"]) == (4, "4700.00")

    def test_a_cancelled_note_never_counts_as_the_active_note(self, world: World) -> None:
        job = delivered(
            world.client, world.env.op_h, world.env.cards, price_type="PER_TRIP", unit_price="900"
        )
        run_sql(
            world.engine,
            "UPDATE transport_notes SET status = 'CANCELLED', cancel_reason_code = 'WRONG_DATA', "
            "cancelled_at = SYSUTCDATETIME(), cancelled_by = issued_by WHERE job_id = :j",
            j=job["id"],
        )
        card = world.summary()["unbilled"]
        assert (card["ready_count"], card["ready_total"]) == (4, "4700.00")

    def test_line_totals_are_rounded_per_line_like_the_invoice_and_bad_quantities_are_incomplete(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """3 kalem x (1,005 ton x 1,00) -> her satır 1,01'e yuvarlanır: 3,03 (satırları yuvarlamadan
        toplasaydık 3,02 çıkardı). Faturalanacak miktarı 0 olan iş EKSİK sayılır."""
        env = Env(client, engine, create_account)
        for _ in range(3):
            delivered(client, env.op_h, env.cards, actual_quantity="1.005", unit_price="1.00")
        delivered(client, env.op_h, env.cards, unit_price="10", billable_quantity="0")
        card = data_of(get(client, env.fin_h))["unbilled"]
        assert card == {"ready_count": 3, "ready_total": "3.03", "incomplete_count": 1}
        listed = data_of(
            client.get("/api/v1/invoices/ready-items?include_incomplete=true", headers=env.fin_h)
        )
        assert sum(D(r["preview_total"]) for r in listed if r["ready"]) == D("3.03")


# ============================================================================== tutarlılık


class TestConsistencyWithTheLists:
    """Pano, kendi listelerinin BİRBİRİNİ yalanlamamalı: aynı gerçek, iki ekran, aynı sayı."""

    def test_unbilled_matches_the_ready_to_invoice_list(self, world: World) -> None:
        listed = data_of(
            world.client.get(
                "/api/v1/invoices/ready-items?include_incomplete=true&page_size=100",
                headers=world.env.fin_h,
            )
        )
        ready = [r for r in listed if r["ready"]]
        incomplete = [r for r in listed if not r["ready"]]
        card = world.summary()["unbilled"]
        assert card["ready_count"] == len(ready) == 4
        assert D(card["ready_total"]) == sum(D(r["preview_total"]) for r in ready)
        assert card["incomplete_count"] == len(incomplete) == 2

    def test_dashboard_filters_match_the_target_lists(self, world: World) -> None:
        dashboard = world.summary(world.admin())
        delivered = world.client.get(
            "/api/v1/transport-jobs",
            headers=world.env.fin_h,
            params={
                "status": "DELIVERED",
                "delivered_from": dashboard["date_from"],
                "delivered_to": dashboard["date_to"],
            },
        )
        assert delivered.status_code == 200, delivered.text
        assert delivered.json()["meta"]["total"] == dashboard["jobs"]["delivered_in_period"]
        missing = world.client.get(
            "/api/v1/invoices/ready-items?only_incomplete=true&page_size=1",
            headers=world.env.fin_h,
        )
        assert missing.status_code == 200, missing.text
        assert missing.json()["meta"]["total"] == dashboard["unbilled"]["incomplete_count"]
        assert all(not row["ready"] for row in data_of(missing))

    def test_debtors_match_the_balances_list(self, world: World) -> None:
        balances = data_of(
            world.client.get("/api/v1/parties/balances?page_size=100", headers=world.env.fin_h)
        )
        positive = [b for b in balances if D(b["balance"]) > 0]
        card = world.summary()["debtors"]
        assert [(d["party_id"], d["balance"]) for d in card["top"]] == [
            (b["party_id"], b["balance"]) for b in positive[:5]
        ]
        assert card["debtor_count"] == len(positive)
        assert D(card["total_receivable"]) == sum(D(b["balance"]) for b in positive)

    def test_invoiced_matches_the_invoice_list(self, world: World) -> None:
        issued = data_of(
            world.client.get(
                "/api/v1/invoices?status=ISSUED&page_size=100", headers=world.env.fin_h
            )
        )
        by_month: dict[str, Decimal] = {}
        for invoice in issued:
            key = invoice["invoice_date"][:7]
            by_month[key] = by_month.get(key, D(0)) + D(invoice["subtotal"])
        for point in world.summary()["monthly"]:
            assert D(point["invoiced"]) == by_month.get(point["month"], D(0))

    def test_expenses_match_the_expense_list(self, world: World) -> None:
        listed = data_of(
            world.client.get("/api/v1/expenses?page_size=100", headers=world.env.op_h)
        )  # iptal edilenler listede varsayılan olarak YOK
        first, _ = period_of(world.today, 6)
        in_period = [e for e in listed if e["expense_date"] >= iso(first)]
        card = world.summary(world.admin())
        assert sum(D(p["expenses"]) for p in card["monthly"]) == sum(
            D(e["amount"]) for e in in_period
        )
        assert sum(D(v["total"]) for v in card["vehicle_expenses"]) == sum(
            D(e["amount"]) for e in in_period
        )


# ============================================================================== roller


class TestVisibility:
    def test_admin_and_viewer_see_everything(self, world: World) -> None:
        for headers in (world.admin(), world.as_role("VIEWER")):
            data = world.summary(headers)
            for card in ("jobs", "unbilled", "debtors", "monthly", "vehicle_expenses"):
                assert data[card] is not None, card
            assert data["monthly_note"]

    def test_finance_sees_invoices_and_the_ledger_but_not_expenses(self, world: World) -> None:
        data = world.summary(world.env.fin_h)
        assert data["jobs"] and data["unbilled"] and data["debtors"]
        assert data["vehicle_expenses"] is None
        point = data["monthly"][-1]
        assert point["invoiced"] == "10000.00" and point["invoice_count"] == 1
        assert point["expenses"] is None and point["expense_count"] is None

    def test_operator_sees_jobs_and_expenses_but_no_invoice_money(self, world: World) -> None:
        data = world.summary(world.env.op_h)
        assert data["jobs"]["open_total"] == 3
        assert data["unbilled"] is None and data["debtors"] is None
        point = data["monthly"][-1]
        assert point["invoiced"] is None and point["invoice_count"] is None
        assert point["expenses"] == "3500.00" and len(data["vehicle_expenses"]) == 2

    def test_dispatcher_sees_only_the_job_counts(self, world: World) -> None:
        headers = world.as_role("DISPATCHER")
        response = get(world.client, headers)
        data = data_of(response)
        assert data["jobs"]["open_total"] == 3
        assert all(
            data[card] is None
            for card in ("unbilled", "debtors", "monthly", "monthly_note", "vehicle_expenses")
        )
        # para tutarı HİÇBİR yerde geçmez (başka alanlardan da sızmaz)
        for amount in ("4700", "12900", "10000", "3500", "2000"):
            assert amount not in response.text

    def test_a_forbidden_card_is_not_even_queried(self, world: World) -> None:
        """Yetkisiz kart `null` gelmekle kalmaz, VERİSİ HİÇ SORGULANMAZ (sızıntı yok)."""
        headers = world.as_role("DISPATCHER")
        with captured_sql(world.engine) as statements:
            assert get(world.client, headers).status_code == 200
        joined = " ".join(statements).lower()
        for table in ("invoices", "invoice_items", "ledger_entries", "expenses"):
            assert table not in joined, table

    def test_each_role_gets_only_the_sections_its_permissions_allow(self, world: World) -> None:
        expected = {
            "ADMIN": (True, True, True, True, True),
            "VIEWER": (True, True, True, True, True),
            "FINANCE": (True, True, True, True, False),
            "OPERATOR": (True, False, False, True, True),
            "DISPATCHER": (True, False, False, False, False),
        }
        for role, (jobs, unbilled, debtors, monthly, vehicles) in expected.items():
            data = world.summary(world.admin() if role == "ADMIN" else world.as_role(role))
            got = (
                data["jobs"] is not None,
                data["unbilled"] is not None,
                data["debtors"] is not None,
                data["monthly"] is not None,
                data["vehicle_expenses"] is not None,
            )
            assert got == (jobs, unbilled, debtors, monthly, vehicles), role


# ============================================================================== sınırlar ve güvence


class TestBoundaries:
    def test_period_edges_for_invoices_and_expenses(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """months=2: geçen ayın ilk günü ... bu ayın SON günü. Sınırlar DAHİL, dışı HARİÇ."""
        env = Env(client, engine, create_account)
        today = today_istanbul()
        prev = first_of_previous_month(today)
        month_end = date(today.year + (today.month == 12), today.month % 12 + 1, 1) - timedelta(
            days=1
        )
        next_month = month_end + timedelta(days=1)
        before = prev - timedelta(days=1)
        # faturalar: ilk gün DAHİL, ay sonu (gelecek tarihli olabilir) DAHİL, öncesi/sonrası HARİÇ
        env.issued("100", invoice_date=iso(prev))
        env.issued("200", invoice_date=iso(month_end))
        env.issued("4000", invoice_date=iso(before))
        env.issued("8000", invoice_date=iso(next_month))
        vehicle = env.cards["vehicle_id"]
        add_expense(client, env.op_h, vehicle, amount="10", expense_date=iso(prev))
        add_expense(client, env.op_h, vehicle, amount="1000", expense_date=iso(before))
        data = data_of(get(client, login_headers(client, env.admin), months=2))
        assert data["date_from"] == iso(prev) and data["date_to"] == iso(month_end)
        assert sum(D(m["invoiced"]) for m in data["monthly"]) == D("300.00")
        assert sum(D(m["expenses"]) for m in data["monthly"]) == D("10.00")
        assert [v["total"] for v in data["vehicle_expenses"]] == ["10.00"]

    def test_period_helper_handles_year_boundaries(self) -> None:
        assert period_of(date(2026, 1, 15), 3) == (date(2025, 11, 1), date(2026, 1, 31))
        assert period_of(date(2026, 12, 31), 1) == (date(2026, 12, 1), date(2026, 12, 31))
        assert period_of(date(2024, 2, 10), 2) == (date(2024, 1, 1), date(2024, 2, 29))
        assert month_keys(date(2025, 11, 1), 3) == [(2025, 11), (2025, 12), (2026, 1)]
        assert period_of(date(2026, 3, 1), 24)[0] == date(2024, 4, 1)

    @pytest.mark.parametrize("months", ["0", "25", "-1", "abc", "1.5", ""])
    def test_invalid_months_are_422(self, world: World, months: str) -> None:
        response = world.client.get(f"{SUMMARY}?months={months}", headers=world.env.fin_h)
        assert response.status_code == 422

    def test_it_only_reads_and_uses_a_handful_of_queries(self, world: World) -> None:
        headers = world.admin()  # giriş (yazma + audit içerir) ölçümlerin DIŞINDA
        audit_before = scalar(
            world.engine,
            "SELECT COUNT(*) FROM audit_log WHERE tenant_id = :t",
            t=world.env.tenant_id,
        )
        with captured_sql(world.engine) as statements:
            assert get(world.client, headers).status_code == 200
        writes = [
            s
            for s in statements
            if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "MERGE"))
        ]
        assert writes == []  # salt-okunur
        assert len(statements) <= 14  # N+1 yok: sorgu sayısı veriyle büyümez
        assert (
            scalar(
                world.engine,
                "SELECT COUNT(*) FROM audit_log WHERE tenant_id = :t",
                t=world.env.tenant_id,
            )
            == audit_before
        )

    def test_an_empty_company_gets_zeros_not_errors(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        env = Env(client, engine, create_account)
        data = data_of(get(client, login_headers(client, env.admin)))
        assert data["jobs"] == {
            "draft": 0,
            "dispatched": 0,
            "open_total": 0,
            "delivered_in_period": 0,
            "cancelled_in_period": 0,
        }
        assert data["unbilled"] == {"ready_count": 0, "ready_total": "0.00", "incomplete_count": 0}
        assert data["debtors"] == {"top": [], "debtor_count": 0, "total_receivable": "0.00"}
        assert len(data["monthly"]) == 6 and data["vehicle_expenses"] == []
        assert all(m["invoiced"] == "0.00" and m["expenses"] == "0.00" for m in data["monthly"])

    def test_another_companys_data_never_leaks(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        busy = Env(client, engine, create_account)
        busy.issued("5000", invoice_date=iso(today_istanbul()))
        add_expense(
            client,
            busy.op_h,
            busy.cards["vehicle_id"],
            amount="123",
            expense_date=iso(today_istanbul()),
        )
        delivered(client, busy.op_h, busy.cards, price_type="PER_TRIP", unit_price="777")
        quiet = Env(client, engine, create_account)
        mine = data_of(get(client, login_headers(client, quiet.admin)))
        assert mine["jobs"]["delivered_in_period"] == 0 and mine["jobs"]["open_total"] == 0
        assert mine["unbilled"]["ready_total"] == "0.00" and mine["debtors"]["top"] == []
        assert mine["vehicle_expenses"] == []
        assert mine["debtors"] == {"top": [], "debtor_count": 0, "total_receivable": "0.00"}
        assert all(m["invoiced"] == "0.00" and m["expenses"] == "0.00" for m in mine["monthly"])
        theirs = data_of(get(client, login_headers(client, busy.admin)))
        assert theirs["debtors"]["debtor_count"] == 1
        assert (
            theirs["unbilled"]["ready_total"] == "777.00"
            and theirs["jobs"]["delivered_in_period"] == 2
        )
        assert theirs["monthly"][-1]["invoiced"] == "5000.00"


# ============================================================================== yetki


class TestPermissions:
    def test_unauthenticated_is_401(self, client: TestClient) -> None:
        assert client.get(SUMMARY).status_code == 401

    def test_every_real_role_may_open_the_dashboard(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        admin = create_account(role="ADMIN")
        for role in ("ADMIN", "OPERATOR", "FINANCE", "DISPATCHER", "VIEWER"):
            account = create_account(role=role, tenant_id=admin.tenant_id)
            response = get(client, login_headers(client, account))
            assert response.status_code == 200, role

    def test_the_service_refuses_an_unknown_role_second_layer(
        self, engine: Engine, create_account: AccountFactory
    ) -> None:
        """Bilinmeyen rol HİÇBİR izin almaz (güvenli varsayılan): servis de 403 verir."""
        account = create_account(role="VIEWER")
        ctx = RequestContext(account.user_id, account.tenant_id, "GHOST", account.email, "T")  # type: ignore[arg-type]
        with Session(engine, expire_on_commit=False) as session, pytest.raises(AppError) as caught:
            DashboardService(session).summary(ctx, 6)
        assert caught.value.code is ErrorCode.FORBIDDEN
