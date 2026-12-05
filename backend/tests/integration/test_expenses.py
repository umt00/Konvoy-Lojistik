"""P5: araç giderleri. Gerçek SQL Server + HTTP.

Kapsam: BR-EXP-01 (sefer farklı araçtaysa UYARI, engel değil), BR-EXP-02 / AT-16 (gider fatura ve
cariye HİÇ karışmaz; hem sonuç hem SQL düzeyinde kanıtlanır), BR-EXP-03 (silme yok, iptal var),
yarışlar, yetki (endpoint ve servis katmanı AYRI AYRI) ve audit.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, text
from sqlalchemy.orm import Session

from app.core.clock import today_istanbul
from app.core.context import RequestContext, Role
from app.core.db import get_engine
from app.core.errors import AppError, ErrorCode
from tests.integration.api_helpers import login_headers
from tests.integration.sql_helpers import run_sql, scalar
from tests.integration.test_invoice_lifecycle import Env, balance, ledger
from tests.integration.test_invoice_lifecycle import holding as hold_row
from tests.integration.transport_helpers import (
    AccountFactory,
    Headers,
    audit_rows,
    data_of,
    error_of,
    make_cards,
    ready_job,
    workspace,
)

EXPENSES = "/api/v1/expenses"
D = Decimal
TYPES = ["FUEL", "TOLL", "MAINTENANCE", "REPAIR", "TIRE", "DRIVER_ADVANCE", "OTHER"]


# ------------------------------------------------------------------------------------ yardımcılar


def add(client: TestClient, headers: Headers, vehicle_id: int, **extra: Any) -> Any:
    payload = {
        "vehicle_id": vehicle_id,
        "expense_type": "FUEL",
        "amount": "1500.00",
        "expense_date": "2026-03-05",
        **extra,
    }
    return client.post(EXPENSES, json=payload, headers=headers)


def cancel(
    client: TestClient, headers: Headers, expense_id: int, reason: str = "Hatalı giriş"
) -> Any:
    return client.post(f"{EXPENSES}/{expense_id}/cancel", json={"reason": reason}, headers=headers)


def expense_rows(engine: Engine, tenant_id: int) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT id, vehicle_id, job_id, expense_type, amount, is_cancelled "
                "FROM expenses WHERE tenant_id = :t ORDER BY id"
            ),
            {"t": tenant_id},
        ).all()
    return [dict(r._mapping) for r in rows]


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


class Shop:
    """Bir şirket: ADMIN, OPERATOR, iki araç ve bir sefer."""

    def __init__(self, client: TestClient, engine: Engine, create_account: AccountFactory) -> None:
        self.client, self.engine, self.create_account = client, engine, create_account
        admin, self.admin_h, self.op_h = workspace(client, create_account)
        self.tenant_id = admin.tenant_id
        self.cards = make_cards(client, self.op_h)
        self.vehicle = self.cards["vehicle_id"]
        self.other_vehicle = make_cards(client, self.op_h)["vehicle_id"]

    def job(self, **overrides: Any) -> dict[str, Any]:
        return ready_job(self.client, self.op_h, self.cards, **overrides)

    def as_role(self, role: str) -> Headers:
        return login_headers(self.client, self.create_account(role=role, tenant_id=self.tenant_id))

    def rows(self) -> list[dict[str, Any]]:
        return expense_rows(self.engine, self.tenant_id)


@pytest.fixture
def shop(client: TestClient, engine: Engine, create_account: AccountFactory) -> Shop:
    return Shop(client, engine, create_account)


# ============================================================================== kaydetme


class TestCreate:
    def test_records_an_expense_for_a_vehicle_and_a_job(self, shop: Shop) -> None:
        job = shop.job()
        response = add(
            shop.client,
            shop.op_h,
            shop.vehicle,
            job_id=job["id"],
            expense_type="TOLL",
            amount="87.5",
            document_reference="HGS-123",
            description="Gebze çıkışı",
        )
        assert response.status_code == 201, response.text
        expense = data_of(response)
        assert expense["vehicle_id"] == shop.vehicle and expense["job_id"] == job["id"]
        assert expense["job_number"] == job["job_number"]
        assert expense["vehicle_plate"].startswith("34J")
        assert (expense["expense_type"], expense["amount"], expense["currency"]) == (
            "TOLL",
            "87.50",
            "TRY",
        )
        assert expense["document_reference"] == "HGS-123" and expense["is_cancelled"] is False
        assert expense["warnings"] == []
        (row,) = shop.rows()
        assert row["amount"] == D("87.50") and row["job_id"] == job["id"]

    def test_the_job_is_optional(self, shop: Shop) -> None:
        expense = data_of(add(shop.client, shop.op_h, shop.vehicle))
        assert expense["job_id"] is None and expense["job_number"] is None
        assert expense["amount"] == "1500.00" and expense["warnings"] == []

    @pytest.mark.parametrize("kind", TYPES)
    def test_every_expense_type_is_accepted(self, shop: Shop, kind: str) -> None:
        assert add(shop.client, shop.op_h, shop.vehicle, expense_type=kind).status_code == 201

    def test_br_exp_01_a_job_of_another_vehicle_warns_but_is_saved(self, shop: Shop) -> None:
        job = shop.job()  # sefer shop.vehicle ile yapılıyor
        response = add(shop.client, shop.op_h, shop.other_vehicle, job_id=job["id"])
        assert response.status_code == 201, response.text
        expense = data_of(response)
        assert [(w["code"], w["field"]) for w in expense["warnings"]] == [
            ("VEHICLE_MISMATCH", "job_id")
        ]
        assert job["job_number"] in expense["warnings"][0]["message"]
        assert len(shop.rows()) == 1  # engel DEĞİL: kaydedildi

        # uyarı okuma yollarında da görünür
        again = data_of(shop.client.get(f"{EXPENSES}/{expense['id']}", headers=shop.op_h))
        assert again["warnings"] == expense["warnings"]
        listed = data_of(shop.client.get(EXPENSES, headers=shop.op_h))
        assert listed[0]["warnings"] == expense["warnings"]

    def test_a_job_without_a_vehicle_gives_no_warning(self, shop: Shop) -> None:
        bare = data_of(
            shop.client.post(
                "/api/v1/transport-jobs", json={"cargo_description": "Boş"}, headers=shop.op_h
            )
        )
        expense = data_of(add(shop.client, shop.op_h, shop.vehicle, job_id=bare["id"]))
        assert expense["warnings"] == []

    def test_an_inactive_vehicle_still_accepts_a_late_receipt(self, shop: Shop) -> None:
        run_sql(shop.engine, "UPDATE vehicles SET is_active = 0 WHERE id = :v", v=shop.vehicle)
        assert add(shop.client, shop.op_h, shop.vehicle).status_code == 201

    def test_vehicle_and_job_must_exist_in_this_tenant(
        self, shop: Shop, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, _, other_op = workspace(client, create_account)
        foreign_vehicle = make_cards(client, other_op)["vehicle_id"]
        foreign_job = ready_job(client, other_op)
        cases = [
            ({"vehicle_id": 999_999_999}, "vehicle_id"),
            ({"vehicle_id": foreign_vehicle}, "vehicle_id"),
            ({"job_id": 999_999_999}, "job_id"),
            ({"job_id": foreign_job["id"]}, "job_id"),
        ]
        for override, field in cases:
            payload = {"vehicle_id": shop.vehicle, **override}
            response = add(client, shop.op_h, payload.pop("vehicle_id"), **payload)
            assert response.status_code == 422, override
            assert error_of(response)["details"] == [{"field": field, "rule": "not_found"}]
        assert shop.rows() == []

    def test_a_future_date_is_refused_today_is_fine(self, shop: Shop) -> None:
        tomorrow = date.fromordinal(today_istanbul().toordinal() + 1).isoformat()
        response = add(shop.client, shop.op_h, shop.vehicle, expense_date=tomorrow)
        assert response.status_code == 422
        assert error_of(response)["details"] == [{"field": "expense_date", "rule": "future"}]
        today = today_istanbul().isoformat()
        assert add(shop.client, shop.op_h, shop.vehicle, expense_date=today).status_code == 201

    @pytest.mark.parametrize(
        "mutation",
        [
            {"amount": "0"},
            {"amount": "-5"},
            {"amount": "10.005"},
            {"amount": None},
            {"expense_type": "SEYAHAT"},
            {"expense_date": "bozuk"},
            {"unexpected": 1},
            {"vehicle_id": 0},
            {"job_id": 0},
            {"document_reference": "x" * 101},
            {"description": "x" * 501},
        ],
    )
    def test_malformed_bodies_are_422_and_write_nothing(
        self, shop: Shop, mutation: dict[str, Any]
    ) -> None:
        payload = {
            "vehicle_id": shop.vehicle,
            "expense_type": "FUEL",
            "amount": "10",
            "expense_date": "2026-03-05",
            **mutation,
        }
        response = shop.client.post(EXPENSES, json=payload, headers=shop.op_h)
        assert response.status_code == 422
        assert shop.rows() == []

    def test_creation_is_audited(self, shop: Shop) -> None:
        expense = data_of(
            add(shop.client, shop.op_h, shop.vehicle, expense_type="REPAIR", amount="2500")
        )
        (row,) = audit_rows(shop.engine, shop.tenant_id, "EXPENSE_RECORDED", expense["id"])
        assert row["amount"]["new"] == "2500.00" and row["expense_type"]["new"] == "REPAIR"
        assert row["vehicle_id"]["new"] == shop.vehicle


# ============================================================================== liste


class TestList:
    def _seed(self, shop: Shop) -> dict[str, Any]:
        job = shop.job()
        a = data_of(add(shop.client, shop.op_h, shop.vehicle, expense_date="2026-03-01"))
        b = data_of(
            add(shop.client, shop.op_h, shop.vehicle, expense_date="2026-03-10", job_id=job["id"])
        )
        c = data_of(add(shop.client, shop.op_h, shop.other_vehicle, expense_date="2026-03-10"))
        return {"job": job, "a": a, "b": b, "c": c}

    def test_newest_first_then_by_id(self, shop: Shop) -> None:
        seed = self._seed(shop)
        listed = shop.client.get(EXPENSES, headers=shop.op_h)
        ids = [e["id"] for e in data_of(listed)]
        assert ids == [seed["c"]["id"], seed["b"]["id"], seed["a"]["id"]]
        assert listed.json()["meta"]["total"] == 3

    def test_filters_and_inclusive_date_bounds(self, shop: Shop) -> None:
        seed = self._seed(shop)

        def ids(query: str) -> list[int]:
            return [
                e["id"] for e in data_of(shop.client.get(f"{EXPENSES}?{query}", headers=shop.op_h))
            ]

        assert ids(f"vehicle_id={shop.other_vehicle}") == [seed["c"]["id"]]
        assert ids(f"job_id={seed['job']['id']}") == [seed["b"]["id"]]
        assert ids("from=2026-03-10") == [seed["c"]["id"], seed["b"]["id"]]  # sınır DAHİL
        assert ids("to=2026-03-01") == [seed["a"]["id"]]  # sınır DAHİL
        assert ids("from=2026-03-02&to=2026-03-09") == []

    def test_cancelled_expenses_are_hidden_unless_asked_for(self, shop: Shop) -> None:
        seed = self._seed(shop)
        assert cancel(shop.client, shop.op_h, seed["a"]["id"]).status_code == 200
        default = [e["id"] for e in data_of(shop.client.get(EXPENSES, headers=shop.op_h))]
        assert seed["a"]["id"] not in default and len(default) == 2
        everything = data_of(
            shop.client.get(f"{EXPENSES}?include_cancelled=true", headers=shop.op_h)
        )
        assert len(everything) == 3
        flags = {e["id"]: e["is_cancelled"] for e in everything}
        assert flags[seed["a"]["id"]] is True and flags[seed["b"]["id"]] is False

    def test_paging_and_total(self, shop: Shop) -> None:
        self._seed(shop)
        first = shop.client.get(f"{EXPENSES}?page=1&page_size=2", headers=shop.op_h)
        second = shop.client.get(f"{EXPENSES}?page=2&page_size=2", headers=shop.op_h)
        assert (len(data_of(first)), len(data_of(second))) == (2, 1)
        assert first.json()["meta"]["total"] == 3 and first.json()["meta"]["page_size"] == 2

    def test_detail_404_and_tenant_isolation(
        self, shop: Shop, client: TestClient, create_account: AccountFactory
    ) -> None:
        expense = data_of(add(shop.client, shop.op_h, shop.vehicle))
        _, _, other_op = workspace(client, create_account)
        assert data_of(client.get(EXPENSES, headers=other_op)) == []
        assert client.get(f"{EXPENSES}/{expense['id']}", headers=other_op).status_code == 404
        assert client.get(f"{EXPENSES}/999999999", headers=shop.op_h).status_code == 404

    @pytest.mark.parametrize(
        "query",
        ["page=0", "page_size=101", "from=bozuk", "vehicle_id=0", "from=2026-05-01&to=2026-04-01"],
    )
    def test_invalid_parameters_are_422(self, shop: Shop, query: str) -> None:
        assert shop.client.get(f"{EXPENSES}?{query}", headers=shop.op_h).status_code == 422


# ============================================================================== iptal


class TestCancel:
    def test_br_exp_03_cancel_keeps_the_row_and_never_deletes(self, shop: Shop) -> None:
        expense = data_of(add(shop.client, shop.op_h, shop.vehicle, amount="640"))
        response = cancel(shop.client, shop.op_h, expense["id"], "Yanlış araç")
        assert response.status_code == 200, response.text
        assert data_of(response)["is_cancelled"] is True and data_of(response)["amount"] == "640.00"
        (row,) = shop.rows()  # SİLİNMEDİ
        assert row["is_cancelled"] in (1, True) and row["amount"] == D("640.00")

    def test_there_is_no_delete_and_no_edit_endpoint(self, shop: Shop) -> None:
        """BR-EXP-03: silme/düzenleme ucu YOK (yanlış yöntem standart zarfla 422 döner)."""
        from app.main import create_app

        methods = create_app().openapi()["paths"]["/api/v1/expenses/{expense_id}"].keys()
        assert set(methods) == {"get"}  # DELETE/PATCH/PUT tanımlı değil
        expense = data_of(add(shop.client, shop.op_h, shop.vehicle))
        url = f"{EXPENSES}/{expense['id']}"
        for response in (
            shop.client.delete(url, headers=shop.op_h),
            shop.client.patch(url, json={"amount": "1"}, headers=shop.op_h),
            shop.client.put(url, json={"amount": "1"}, headers=shop.op_h),
        ):
            assert response.status_code == 422
            assert error_of(response)["code"] == "VALIDATION_ERROR"
        (row,) = shop.rows()  # hiçbir şey değişmedi
        assert row["amount"] == D("1500.00") and row["is_cancelled"] in (0, False)

    def test_a_cancelled_expense_cannot_be_cancelled_again(self, shop: Shop) -> None:
        expense = data_of(add(shop.client, shop.op_h, shop.vehicle))
        assert cancel(shop.client, shop.op_h, expense["id"], "ilk").status_code == 200
        again = cancel(shop.client, shop.op_h, expense["id"], "ikinci")
        assert again.status_code == 409 and error_of(again)["code"] == "INVALID_STATE_TRANSITION"
        assert error_of(again)["details"] == [{"field": "is_cancelled", "rule": "BR-EXP-03"}]
        assert len(audit_rows(shop.engine, shop.tenant_id, "EXPENSE_CANCELLED", expense["id"])) == 1

    def test_parallel_cancels_yield_exactly_one_success(self, shop: Shop) -> None:
        expense = data_of(add(shop.client, shop.op_h, shop.vehicle))
        with ThreadPoolExecutor(max_workers=6) as pool:
            responses = list(
                pool.map(lambda _: cancel(shop.client, shop.op_h, expense["id"]), range(6))
            )
        assert sorted(r.status_code for r in responses) == [200] + [409] * 5
        assert len(audit_rows(shop.engine, shop.tenant_id, "EXPENSE_CANCELLED", expense["id"])) == 1

    def test_cancel_waits_for_the_row_lock(self, shop: Shop) -> None:
        """Satır kilidi GERÇEKTEN alınıyor mu? Başka bağlantı satırı tutarken iptal BEKLER."""
        expense = data_of(add(shop.client, shop.op_h, shop.vehicle))
        holder, transaction = hold_row(shop.engine, "expenses", expense["id"])
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(cancel, shop.client, shop.op_h, expense["id"])
                time.sleep(2.0)
                assert not future.done(), "iptal satır kilidini BEKLEMEDİ"
                transaction.rollback()
                assert future.result(timeout=30).status_code == 200
        finally:
            holder.close()

    def test_an_already_cancelled_expense_also_waits_for_the_row_lock(self, shop: Shop) -> None:
        """Kilidin KENDİ başına etkisi: zaten iptal edilmiş giderde yazma yoktur, yani yazma kilidi
        beklemesi de yoktur; yalnız okuma kilidi bekletir. Kilit kalkarsa (mutasyon Y01) önceki
        kilit testi yine geçer, bu test kırılır."""
        expense = data_of(add(shop.client, shop.op_h, shop.vehicle))
        assert cancel(shop.client, shop.op_h, expense["id"]).status_code == 200
        holder, transaction = hold_row(shop.engine, "expenses", expense["id"])
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(cancel, shop.client, shop.op_h, expense["id"])
                time.sleep(2.0)
                assert not future.done(), "okuma kilidini BEKLEMEDİ"
                transaction.rollback()
                assert future.result(timeout=30).status_code == 409
        finally:
            holder.close()

    @pytest.mark.parametrize(
        "payload", [{}, {"reason": ""}, {"reason": "x" * 501}, {"reason": "a", "x": 1}]
    )
    def test_reason_is_required_by_the_schema(self, shop: Shop, payload: dict[str, Any]) -> None:
        expense = data_of(add(shop.client, shop.op_h, shop.vehicle))
        response = shop.client.post(
            f"{EXPENSES}/{expense['id']}/cancel", json=payload, headers=shop.op_h
        )
        assert response.status_code == 422
        assert shop.rows()[0]["is_cancelled"] in (0, False)

    def test_blank_reason_is_refused_by_the_service(self, shop: Shop) -> None:
        expense = data_of(add(shop.client, shop.op_h, shop.vehicle))
        response = cancel(shop.client, shop.op_h, expense["id"], "   ")
        assert response.status_code == 422
        assert error_of(response)["details"] == [{"field": "reason", "rule": "required"}]
        assert shop.rows()[0]["is_cancelled"] in (0, False)

    def test_unknown_and_foreign_expenses_are_404(
        self, shop: Shop, client: TestClient, create_account: AccountFactory
    ) -> None:
        expense = data_of(add(shop.client, shop.op_h, shop.vehicle))
        _, _, other_op = workspace(client, create_account)
        assert cancel(client, other_op, expense["id"]).status_code == 404
        assert cancel(client, shop.op_h, 999_999_999).status_code == 404
        assert shop.rows()[0]["is_cancelled"] in (0, False)

    def test_cancel_is_audited_with_the_reason(self, shop: Shop) -> None:
        expense = data_of(add(shop.client, shop.op_h, shop.vehicle, amount="99"))
        cancel(shop.client, shop.op_h, expense["id"], "Mükerrer fiş")
        (row,) = audit_rows(shop.engine, shop.tenant_id, "EXPENSE_CANCELLED", expense["id"])
        assert row["is_cancelled"] == {"old": False, "new": True}
        assert row["reason"]["new"] == "Mükerrer fiş" and row["amount"]["new"] == "99.00"


# ============================================================================== izolasyon


class TestIsolation:
    def test_at16_an_expense_changes_neither_the_balance_nor_the_invoice(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """AT-16 (BR-EXP-02): gider eklenir ve iptal edilir; müşteri bakiyesi, cari kayıtları ve
        fatura toplamları AYNEN kalır."""
        env = Env(client, engine, create_account)
        invoice, jobs, _ = env.issued("100000")
        before_entries = ledger(engine, env.tenant_id)
        before_balance = balance(engine, env.customer)
        vehicle = env.cards["vehicle_id"]

        expense = data_of(
            add(
                client,
                env.op_h,
                vehicle,
                job_id=jobs[0]["id"],
                amount="30000",
                expense_type="REPAIR",
            )
        )
        cancel(client, env.op_h, expense["id"])
        add(client, env.op_h, vehicle, amount="5000")

        assert ledger(engine, env.tenant_id) == before_entries
        assert balance(engine, env.customer) == before_balance == D("116000.00")
        after = data_of(client.get(f"/api/v1/invoices/{invoice['id']}", headers=env.fin_h))
        assert after == invoice  # fatura tümüyle aynı (tutarlar, durum, kalemler)
        assert (
            scalar(engine, "SELECT COUNT(*) FROM invoices WHERE tenant_id = :t", t=env.tenant_id)
            == 1
        )

    def test_expense_code_never_touches_invoice_or_ledger_tables(self, shop: Shop) -> None:
        """Sonuç değil YÖNTEM kanıtı: gider yazma/iptal/okuma sırasında hiçbir SQL ifadesi
        `ledger_entries`, `invoices` ya da `invoice_items` tablosuna değmez."""
        job = shop.job()
        forbidden = ("ledger_entries", "invoices", "invoice_items")
        # Uygulamanın havuzu dinlenir (testlerin `engine` havuzu yalnız kurulum/temizlik içindir).
        with captured_sql(get_engine()) as statements:
            expense = data_of(add(shop.client, shop.op_h, shop.vehicle, job_id=job["id"]))
            shop.client.get(f"{EXPENSES}/{expense['id']}", headers=shop.op_h)
            shop.client.get(EXPENSES, headers=shop.op_h)
            cancel(shop.client, shop.op_h, expense["id"])
        assert statements, "SQL yakalanamadı"
        touched = [s for s in statements if any(name in s.lower() for name in forbidden)]
        assert touched == []


# ============================================================================== yetki


WRITE_MATRIX = [
    ("ADMIN", 201),
    ("OPERATOR", 201),
    ("FINANCE", 403),
    ("DISPATCHER", 403),
    ("VIEWER", 403),
]
READ_MATRIX = [
    ("ADMIN", 200),
    ("OPERATOR", 200),
    ("VIEWER", 200),
    ("FINANCE", 403),
    ("DISPATCHER", 403),
]


class TestPermissions:
    @pytest.mark.parametrize(("role", "expected"), WRITE_MATRIX)
    def test_write_matrix(self, shop: Shop, role: str, expected: int) -> None:
        headers = shop.as_role(role)
        target = data_of(add(shop.client, shop.op_h, shop.vehicle))
        assert add(shop.client, headers, shop.vehicle).status_code == expected
        cancel_expected = 200 if expected == 201 else 403
        assert cancel(shop.client, headers, target["id"]).status_code == cancel_expected
        if expected == 403:
            assert len(shop.rows()) == 1 and shop.rows()[0]["is_cancelled"] in (0, False)

    @pytest.mark.parametrize(("role", "expected"), READ_MATRIX)
    def test_read_matrix(self, shop: Shop, role: str, expected: int) -> None:
        headers = shop.as_role(role)
        expense = data_of(add(shop.client, shop.op_h, shop.vehicle))
        assert shop.client.get(EXPENSES, headers=headers).status_code == expected
        assert (
            shop.client.get(f"{EXPENSES}/{expense['id']}", headers=headers).status_code == expected
        )

    def test_unauthenticated_is_401(self, client: TestClient) -> None:
        assert client.get(EXPENSES).status_code == 401
        assert client.get(f"{EXPENSES}/1").status_code == 401
        assert client.post(EXPENSES, json={}).status_code == 401
        assert client.post(f"{EXPENSES}/1/cancel", json={"reason": "x"}).status_code == 401

    @pytest.mark.parametrize(
        ("method", "path", "payload", "role"),
        [
            ("get", EXPENSES, None, "FINANCE"),
            ("get", f"{EXPENSES}/1", None, "DISPATCHER"),
            ("post", EXPENSES, {}, "VIEWER"),
            ("post", EXPENSES, {}, "FINANCE"),
            ("post", f"{EXPENSES}/1/cancel", {"reason": "x"}, "VIEWER"),
            ("post", f"{EXPENSES}/1/cancel", {"reason": "x"}, "DISPATCHER"),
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
        from app.api.deps import get_expense_service

        called: list[str] = []

        class Spy:
            def __getattr__(self, name: str) -> Any:
                called.append(name)
                raise AssertionError(f"servis çağrıldı: {name}")

        admin = create_account(role="ADMIN")
        headers = login_headers(client, create_account(role=role, tenant_id=admin.tenant_id))
        overrides = client.app.dependency_overrides  # type: ignore[attr-defined]
        overrides[get_expense_service] = lambda: Spy()
        try:
            response = client.request(method, path, json=payload, headers=headers)
        finally:
            overrides.pop(get_expense_service, None)
        assert response.status_code == 403 and called == []

    @pytest.mark.parametrize(
        ("role", "call"),
        [
            (role, call)
            for role in (Role.FINANCE, Role.DISPATCHER, Role.VIEWER)
            for call in ("create", "cancel", "search", "get")
            if not (role is Role.VIEWER and call in ("search", "get"))  # VIEWER okuyabilir
        ],
    )
    def test_service_refuses_directly_second_layer(
        self, engine: Engine, create_account: AccountFactory, role: Role, call: str
    ) -> None:
        from app.repositories.expense_repository import ExpenseFilter
        from app.schemas.expense import ExpenseCreate
        from app.services.expense_service import ExpenseService

        account = create_account(role=role.value)
        ctx = RequestContext(account.user_id, account.tenant_id, role, account.email, "T")
        with Session(engine, expire_on_commit=False) as session, pytest.raises(AppError) as caught:
            service = ExpenseService(session)
            if call == "create":
                service.create(
                    ctx,
                    ExpenseCreate(
                        vehicle_id=1,
                        expense_type="FUEL",
                        amount=D("1"),
                        expense_date=date(2026, 1, 1),
                    ),
                )
            elif call == "cancel":
                service.cancel(ctx, 1, "neden")
            elif call == "search":
                service.search(ctx, ExpenseFilter(), page=1, page_size=10)
            else:
                service.get(ctx, 1)
        assert caught.value.code is ErrorCode.FORBIDDEN
