"""İrsaliyenin "Sıra" numarası (016, OQ-29): o gün şirketin kaçıncı irsaliyesi. Gerçek SQL Server.

Kurallar: şirket geneli (koçandan bağımsız), gün başına 1'den, iptaller de sayılır,
boşluksuz ve çiftsiz (paralel dahil), iş geri alınırsa geri alınır, değişmez, formda görünür.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from app.core.clock import today_istanbul
from tests.integration.test_note_lifecycle import NOTES, cancel_note
from tests.integration.transport_helpers import (
    AccountFactory,
    data_of,
    issue,
    make_cards,
    make_series,
    ready_job,
    workspace,
)


def dailies(engine: Engine, tenant_id: int, day: date | None = None) -> list[int]:
    """Şirketin (isteğe bağlı: günün) irsaliyelerinin sıra numaraları, düzenleme sırasıyla."""
    sql = "SELECT daily_sequence FROM transport_notes WHERE tenant_id = :t"
    params: dict[str, Any] = {"t": tenant_id}
    if day is not None:
        sql += " AND issue_date = :d"
        params["d"] = day
    with engine.connect() as connection:
        return [int(r[0]) for r in connection.execute(text(sql + " ORDER BY id"), params)]


def counter(engine: Engine, tenant_id: int, day: date) -> int | None:
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT next_value FROM note_daily_counters WHERE tenant_id=:t AND issue_date=:d"),
            {"t": tenant_id, "d": day},
        ).scalar_one_or_none()
    return None if row is None else int(row)


def issue_one(client: TestClient, op_h: dict[str, str], cards: dict[str, int] | None = None) -> Any:
    job = ready_job(client, op_h, cards)
    response = issue(client, op_h, job["id"])
    assert response.status_code == 201, response.text
    return data_of(response)


class TestNumbering:
    def test_the_first_note_of_the_day_is_one_and_each_next_note_adds_one(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        notes = [issue_one(client, op_h) for _ in range(3)]
        assert [n["daily_sequence"] for n in notes] == [1, 2, 3]
        assert [n["sequence_number"] for n in notes] == [1, 2, 3]  # koçan numarası ayrı bir sayaç
        assert counter(engine, admin.tenant_id, today_istanbul()) == 4

    def test_a_new_day_starts_again_at_one_and_the_old_day_is_untouched(
        self,
        client: TestClient,
        engine: Engine,
        create_account: AccountFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import app.services.note_service as module

        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        today = today_istanbul()
        for day in (today - timedelta(days=1), today):
            monkeypatch.setattr(module, "today_istanbul", lambda d=day: d)
            issue_one(client, op_h)
            issue_one(client, op_h)
        assert dailies(engine, admin.tenant_id, today - timedelta(days=1)) == [1, 2]
        assert dailies(engine, admin.tenant_id, today) == [1, 2]
        assert counter(engine, admin.tenant_id, today - timedelta(days=1)) == 3

    def test_cancelled_notes_still_count_and_a_reissue_takes_the_next_number(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        cards = make_cards(client, op_h)
        job = ready_job(client, op_h, cards)
        first = data_of(issue(client, op_h, job["id"]))
        assert cancel_note(client, admin_h, first["id"]).status_code == 200  # bozuk form
        again = data_of(issue(client, op_h, job["id"]))  # aynı sefer yeniden
        other = issue_one(client, op_h)

        assert (first["daily_sequence"], again["daily_sequence"], other["daily_sequence"]) == (
            1,
            2,
            3,
        )
        assert dailies(engine, admin.tenant_id) == [1, 2, 3]  # iptal edilen de listede, boşluk yok

    def test_the_count_is_company_wide_not_per_series(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        a = make_series(client, admin_h, code="A")
        b = make_series(client, admin_h, code="B")
        cards = make_cards(client, op_h)
        one = data_of(
            issue(client, op_h, ready_job(client, op_h, cards)["id"], body={"series_id": a["id"]})
        )
        two = data_of(
            issue(client, op_h, ready_job(client, op_h, cards)["id"], body={"series_id": b["id"]})
        )
        three = data_of(
            issue(client, op_h, ready_job(client, op_h, cards)["id"], body={"series_id": a["id"]})
        )
        assert [n["daily_sequence"] for n in (one, two, three)] == [1, 2, 3]
        assert [n["document_number"] for n in (one, two, three)] == [
            "A-000001",
            "B-000001",
            "A-000002",
        ]

    def test_companies_count_independently(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        first, first_admin, first_op = workspace(client, create_account)
        second, second_admin, second_op = workspace(client, create_account)
        make_series(client, first_admin)
        make_series(client, second_admin)
        for _ in range(3):
            issue_one(client, first_op)
        assert issue_one(client, second_op)["daily_sequence"] == 1  # başka şirketin sayacı ayrı
        assert dailies(engine, first.tenant_id) == [1, 2, 3]
        assert dailies(engine, second.tenant_id) == [1]


class TestConcurrencyAndRollback:
    def test_twenty_parallel_issues_get_unique_gapless_daily_numbers(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h, end=100)
        cards = make_cards(client, op_h)
        jobs = [ready_job(client, op_h, cards) for _ in range(20)]

        with ThreadPoolExecutor(max_workers=20) as pool:
            responses = list(pool.map(lambda j: issue(client, op_h, j["id"]), jobs))

        assert [r.status_code for r in responses] == [201] * 20
        assert sorted(data_of(r)["daily_sequence"] for r in responses) == list(range(1, 21))
        assert counter(engine, admin.tenant_id, today_istanbul()) == 21

    def test_parallel_issues_from_two_series_cannot_collide_on_the_first_note_of_the_day(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """İki koçan birbirini beklemez; günün İLK sırasını aynı anda isteyen iki belge çakışmamalı
        (aynı sayaç satırını ikisi birden eklemeye kalkarsa biri hata alırdı)."""
        admin, admin_h, op_h = workspace(client, create_account)
        a = make_series(client, admin_h, code="A", end=50)
        b = make_series(client, admin_h, code="B", end=50)
        cards = make_cards(client, op_h)
        jobs = [(ready_job(client, op_h, cards), (a, b)[i % 2]["id"]) for i in range(16)]

        with ThreadPoolExecutor(max_workers=16) as pool:
            responses = list(
                pool.map(lambda x: issue(client, op_h, x[0]["id"], body={"series_id": x[1]}), jobs)
            )

        assert [r.status_code for r in responses] == [201] * 16, [r.text for r in responses][:2]
        assert sorted(data_of(r)["daily_sequence"] for r in responses) == list(range(1, 17))
        assert counter(engine, admin.tenant_id, today_istanbul()) == 17

    def test_failures_after_the_number_was_taken_leave_no_gap(
        self,
        client: TestClient,
        engine: Engine,
        create_account: AccountFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from app.services.note_service import NoteService

        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        cards = make_cards(client, op_h)
        jobs = [
            ready_job(client, op_h, cards, notes="FAIL" if i % 4 == 0 else None) for i in range(12)
        ]
        original = NoteService._mark_dispatched

        def flaky(self: NoteService, job: Any) -> None:
            if job.notes == "FAIL":
                raise RuntimeError("sıra alındı, sefer güncellenemedi")
            original(self, job)

        monkeypatch.setattr(NoteService, "_mark_dispatched", flaky)
        with ThreadPoolExecutor(max_workers=12) as pool:
            responses = list(pool.map(lambda j: (j["notes"], issue(client, op_h, j["id"])), jobs))

        ok = [r for notes, r in responses if notes != "FAIL"]
        assert all(r.status_code == 201 for r in ok)
        assert sorted(data_of(r)["daily_sequence"] for r in ok) == list(range(1, len(ok) + 1))
        assert counter(engine, admin.tenant_id, today_istanbul()) == len(ok) + 1

    def test_a_failed_issue_gives_the_sequence_back(
        self,
        client: TestClient,
        engine: Engine,
        create_account: AccountFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job = ready_job(client, op_h)
        with monkeypatch.context() as patch:
            patch.setattr(
                "app.services.note_service.NoteEventRepository.add",
                lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")),
            )
            assert issue(client, op_h, job["id"]).status_code == 500
        assert counter(engine, admin.tenant_id, today_istanbul()) is None  # sayaç satırı bile yok
        assert data_of(issue(client, op_h, job["id"]))["daily_sequence"] == 1  # AYNI sıra


class TestProcedureLocking:
    def test_a_second_transaction_waits_for_the_first_and_then_gets_the_next_number(
        self, engine: Engine, create_account: AccountFactory
    ) -> None:
        """Günün İLK sırası için kasıtlı yarış: sayaç satırı henüz yokken iki transaction aynı anda
        ister. Kilit (UPDLOCK+HOLDLOCK) varsa ikincisi BEKLER ve 2 alır; yoksa ikisi de satırı
        eklemeye kalkar ve ikincisi anahtar çakışması hatası alır."""
        import threading
        import time

        account = create_account(role="ADMIN")
        day = date(2031, 1, 1)
        call = text("DECLARE @v INT; EXEC dbo.sp_next_daily_sequence :t, :d, @v OUTPUT; SELECT @v")
        params = {"t": account.tenant_id, "d": day}
        results: dict[str, Any] = {}

        first = engine.connect()
        first_tx = first.begin()
        try:
            results["first"] = first.execute(call, params).scalar_one()  # satırı oluşturdu, açık

            def second() -> None:
                try:
                    with engine.begin() as connection:
                        results["second"] = connection.execute(call, params).scalar_one()
                except Exception as exc:
                    results["second_error"] = exc

            thread = threading.Thread(target=second)
            thread.start()
            time.sleep(1.0)
            assert thread.is_alive(), "ikinci transaction beklemeliydi"
            first_tx.commit()
            thread.join(timeout=15)
        finally:
            first.close()

        assert "second_error" not in results, results.get("second_error")
        assert (results["first"], results["second"]) == (1, 2)


class TestVisibilityAndIntegrity:
    def test_the_sequence_is_on_the_note_the_list_and_the_print_data_and_never_changes(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        issue_one(client, op_h)
        second = issue_one(client, op_h)

        detail = data_of(client.get(f"{NOTES}/{second['id']}", headers=op_h))
        assert detail["daily_sequence"] == 2
        listed = data_of(client.get(NOTES, headers=op_h))
        assert sorted(row["daily_sequence"] for row in listed) == [1, 2]
        printed = data_of(client.post(f"{NOTES}/{second['id']}/print", headers=op_h))
        reprinted = data_of(client.post(f"{NOTES}/{second['id']}/print", headers=op_h))
        assert printed["daily_sequence"] == reprinted["daily_sequence"] == 2  # yeniden baskıda aynı

    def test_database_enforces_positive_unique_sequences(
        self, engine: Engine, create_account: AccountFactory
    ) -> None:
        from tests.integration.sql_helpers import seed_full_chain

        account = create_account(role="ADMIN")
        with engine.begin() as connection:
            ids = seed_full_chain(connection, account.tenant_id, account.user_id)
        # CHECK > 0 ve (şirket, gün, sıra) benzersizliği: aynı sıra ikinci belgeye verilemez.
        for bad in ("0", "-1"):
            with pytest.raises(DBAPIError), engine.begin() as connection:
                connection.execute(
                    text("UPDATE dbo.transport_notes SET daily_sequence = " + bad + " WHERE id=:i"),
                    {"i": ids["note"]},
                )
        with engine.connect() as connection:
            unique = connection.execute(
                text(
                    "SELECT is_unique FROM sys.indexes "
                    "WHERE name = 'UX_transport_notes_daily_sequence'"
                )
            ).scalar_one()
        assert unique in (1, True)

    def test_the_procedure_refuses_to_run_outside_a_transaction(self, engine: Engine) -> None:
        with (
            engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection,
            pytest.raises(DBAPIError, match="TX_REQUIRED"),
        ):
            connection.execute(
                text("DECLARE @v INT; EXEC dbo.sp_next_daily_sequence 1, '2026-01-01', @v OUTPUT")
            )
