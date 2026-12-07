"""P3: baskı, iptal, teslim, sefer iptali ve irsaliye okuma. Gerçek SQL Server + HTTP.

Kapsam: AT-06 (snapshot değişmezliği), AT-07 (yeniden baskı), AT-08 (bozuk form), AT-20/21/22 (rol
matrisi), BR-PRINT-01/02, BR-NOTE-09/10, D6, BR-JOB-04, durum makinesi, atomiklik, kilit sırası.

NOT (D3): paralellik testleri yerel Docker SQL Server'da (Rosetta) koşar; sonuçlar "yerel/Rosetta"
etiketlidir.
"""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.context import RequestContext, Role
from app.core.errors import AppError, ErrorCode
from tests.integration.api_helpers import login_headers
from tests.integration.sql_helpers import run_sql
from tests.integration.test_issue_note import job_status, notes_in_db, series_next
from tests.integration.transport_helpers import (
    JOBS,
    AccountFactory,
    Headers,
    audit_rows,
    data_of,
    error_of,
    force_job,
    issue,
    make_cards,
    make_series,
    patch_job,
    ready_job,
    workspace,
)

NOTES = "/api/v1/transport-notes"


# ------------------------------------------------------------------------------------ yardımcılar


def print_note(client: TestClient, headers: Headers, note_id: int) -> Any:
    return client.post(f"{NOTES}/{note_id}/print", headers=headers)


def cancel_note(
    client: TestClient,
    headers: Headers,
    note_id: int,
    code: str = "SPOILED_FORM",
    reason_text: str | None = None,
) -> Any:
    body: dict[str, Any] = {"reason_code": code}
    if reason_text is not None:
        body["reason_text"] = reason_text
    return client.post(f"{NOTES}/{note_id}/cancel", json=body, headers=headers)


def deliver(client: TestClient, headers: Headers, job_id: int, body: Any = None) -> Any:
    return client.post(f"{JOBS}/{job_id}/deliver", json=body, headers=headers)


def cancel_job(
    client: TestClient, headers: Headers, job_id: int, reason: str = "Müşteri vazgeçti"
) -> Any:
    return client.post(f"{JOBS}/{job_id}/cancel", json={"reason": reason}, headers=headers)


def issued(
    client: TestClient, op_h: Headers, cards: dict[str, int] | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(sefer, irsaliye): düzenlenmiş bir belge. Koçan önceden açılmış olmalı."""
    job = ready_job(client, op_h, cards)
    response = issue(client, op_h, job["id"])
    assert response.status_code == 201, response.text
    return job, data_of(response)


def note_row(engine: Engine, note_id: int) -> dict[str, Any]:
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT status, print_count, last_printed_by, cancel_reason_code, "
                "cancel_reason_text, cancelled_by FROM transport_notes WHERE id = :i"
            ),
            {"i": note_id},
        ).one()
    return dict(row._mapping)


def event_types(engine: Engine, note_id: int) -> list[str]:
    with engine.connect() as connection:
        return list(
            connection.execute(
                text(
                    "SELECT event_type FROM transport_note_events WHERE note_id = :i "
                    "ORDER BY occurred_at, id"
                ),
                {"i": note_id},
            ).scalars()
        )


def job_columns(engine: Engine, job_id: int) -> dict[str, Any]:
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT execution_status, delivered_at, cancel_reason "
                "FROM transport_jobs WHERE id = :i"
            ),
            {"i": job_id},
        ).one()
    return dict(row._mapping)


def attach_invoice_item(engine: Engine, tenant_id: int, job: dict[str, Any], note_id: int) -> None:
    """Belgeyi aktif bir fatura kalemine bağlar (fatura modülü P4'te; burada ham SQL)."""
    with engine.begin() as connection:
        invoice_id = connection.execute(
            text(
                "INSERT INTO dbo.invoices (tenant_id, customer_id, invoice_number, invoice_date, "
                "vat_rate) OUTPUT inserted.id VALUES (:t, :c, :n, SYSUTCDATETIME(), 0.2000)"
            ),
            {"t": tenant_id, "c": job["customer_id"], "n": f"F-{uuid.uuid4().hex[:8]}"},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO dbo.invoice_items (tenant_id, invoice_id, transport_note_id, job_id, "
                "ss_description, ss_quantity, ss_unit, ss_unit_price, line_total) "
                "VALUES (:t, :i, :n, :j, 'kalem', 26, 'TON', 100, 2600)"
            ),
            {"t": tenant_id, "i": invoice_id, "n": note_id, "j": job["id"]},
        )


# ============================================================================== baskı


class TestPrint:
    def test_first_print_then_reprint_at07(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """AT-07: iki baskı -> numara aynı, print_count=2, next_number değişmez."""
        admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        _, note = issued(client, op_h)
        next_before = series_next(engine, series["id"])

        first = print_note(client, op_h, note["id"])
        assert first.status_code == 200, first.text
        first_data = data_of(first)
        assert (first_data["print_count"], first_data["is_reprint"]) == (1, False)
        assert first_data["document_number"] == note["document_number"] == "A-000001"

        second_data = data_of(print_note(client, op_h, note["id"]))
        assert (second_data["print_count"], second_data["is_reprint"]) == (2, True)
        assert second_data["document_number"] == "A-000001"

        assert series_next(engine, series["id"]) == next_before  # numara harcanmadı
        assert note_row(engine, note["id"])["print_count"] == 2
        assert event_types(engine, note["id"]) == ["ISSUED", "PRINTED", "REPRINTED"]
        assert len(notes_in_db(engine, admin.tenant_id)) == 1

    def test_print_confirmation_tracks_attempt_without_incrementing_count(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, op_h)
        url = f"/api/v1/transport-notes/{note['id']}/confirm-print"
        assert print_note(client, op_h, note["id"]).status_code == 200
        first = data_of(client.post(url, headers=op_h, json={"print_count": 1}))
        retry = data_of(client.post(url, headers=op_h, json={"print_count": 1}))
        assert first == retry and first["event_type"] == "PRINT_CONFIRMED"
        assert note_row(engine, note["id"])["print_count"] == 1
        assert print_note(client, op_h, note["id"]).status_code == 200
        assert client.post(url, headers=op_h, json={"print_count": 1}).status_code == 409
        second = data_of(client.post(url, headers=op_h, json={"print_count": 2}))
        assert second["detail"] == "2" and second["id"] != first["id"]
        assert event_types(engine, note["id"]).count("PRINT_CONFIRMED") == 2

    def test_last_printed_by_is_the_actor(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, admin_h, _ = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, admin_h)
        assert print_note(client, admin_h, note["id"]).status_code == 200
        assert note_row(engine, note["id"])["last_printed_by"] == admin.user_id

    def test_print_data_comes_only_from_the_snapshot_at06(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """AT-06: düzenlemeden sonra plaka ve firma unvanı değişir -> baskı ESKİYİ gösterir."""
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        cards = make_cards(client, op_h)
        _, note = issued(client, op_h, cards)
        old = data_of(print_note(client, op_h, note["id"]))["snapshot"]

        client.patch(
            f"/api/v1/vehicles/{cards['vehicle_id']}",
            json={"plate_number": "06 ZZ 999"},
            headers=admin_h,
        )
        client.patch("/api/v1/tenant", json={"title": "Yeni Ünvan A.Ş."}, headers=admin_h)
        client.patch(
            f"/api/v1/parties/{cards['shipper_id']}", json={"name": "Yeni Gönderen"}, headers=op_h
        )

        again = data_of(print_note(client, op_h, note["id"]))
        assert again["snapshot"] == old
        assert again["snapshot"]["vehicle_plate"] != "06ZZ999"
        assert "Yeni" not in str(again["snapshot"])
        assert "driver_identity_number" not in again["snapshot"]  # KVKK (OQ-05)

    def test_cancelled_note_cannot_be_printed(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, op_h)
        assert cancel_note(client, op_h, note["id"]).status_code == 200
        response = print_note(client, op_h, note["id"])
        assert response.status_code == 409
        assert error_of(response)["code"] == "INVALID_STATE_TRANSITION"
        assert note_row(engine, note["id"])["print_count"] == 0
        assert "PRINTED" not in event_types(engine, note["id"])

    def test_reprint_is_allowed_after_delivery(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, note = issued(client, op_h)
        assert deliver(client, op_h, job["id"]).status_code == 200
        assert print_note(client, op_h, note["id"]).status_code == 200

    def test_unknown_and_foreign_notes_are_404(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, op_h)
        _, _, other_h = workspace(client, create_account)
        assert print_note(client, other_h, note["id"]).status_code == 404
        assert print_note(client, op_h, 999_999_999).status_code == 404

    def test_print_is_audited(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, op_h)
        print_note(client, op_h, note["id"])
        print_note(client, op_h, note["id"])
        rows = audit_rows(engine, admin.tenant_id, "NOTE_PRINTED", note["id"])
        assert [r["print_count"]["new"] for r in rows] == [1, 2]
        assert [r.get("reprint", {}).get("new", False) for r in rows] == [False, True]

    def test_parallel_prints_lose_no_count(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """UPDLOCK: 8 paralel baskı -> print_count=8, olaylar 1 PRINTED + 7 REPRINTED."""
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, op_h)
        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(lambda _: print_note(client, op_h, note["id"]), range(8)))
        assert [r.status_code for r in responses] == [200] * 8
        assert sorted(data_of(r)["print_count"] for r in responses) == list(range(1, 9))
        assert note_row(engine, note["id"])["print_count"] == 8
        events = event_types(engine, note["id"])
        assert events.count("PRINTED") == 1 and events.count("REPRINTED") == 7

    def test_print_waits_while_another_transaction_holds_the_note_row(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """İrsaliye okuması GERÇEKTEN `UPDLOCK` taşıyor mu? (kilitsiz okuma sayaç kaybettirir)"""
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, op_h)
        holder = engine.connect()
        transaction = holder.begin()
        try:
            holder.execute(
                text("SELECT id FROM transport_notes WITH (UPDLOCK, ROWLOCK) WHERE id = :i"),
                {"i": note["id"]},
            )
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(print_note, client, op_h, note["id"])
                time.sleep(2.0)
                assert not future.done(), "baskı kilitli satırı BEKLEMEDİ: kilit üretilmiyor"
                assert note_row(engine, note["id"])["print_count"] == 0
                transaction.rollback()
                assert future.result(timeout=30).status_code == 200
        finally:
            holder.close()


# ============================================================================== iptal (irsaliye)


class TestCancelNote:
    def test_at08_spoiled_form_returns_job_to_draft_and_next_number_follows(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """AT-08: SPOILED_FORM iptal -> sefer DRAFT -> yeniden düzenleme SONRAKİ numarayı alır;
        iptal edilen numara listede 'İptal' görünür."""
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, note = issued(client, op_h)
        print_note(client, op_h, note["id"])

        response = cancel_note(client, op_h, note["id"], "SPOILED_FORM")
        assert response.status_code == 200, response.text
        cancelled = data_of(response)
        assert cancelled["status"] == "CANCELLED"
        assert (cancelled["cancel_reason_code"], cancelled["document_number"]) == (
            "SPOILED_FORM",
            "A-000001",
        )
        assert cancelled["cancelled_at"] and cancelled["cancelled_by"]
        assert job_status(engine, job["id"]) == "DRAFT"

        reissued = data_of(issue(client, op_h, job["id"]))
        assert (
            reissued["document_number"] == "A-000002"
        )  # eski numara başka sefere/belgeye verilmez

        listed = data_of(client.get(NOTES, headers=op_h))
        by_number = {n["document_number"]: n for n in listed}
        assert by_number["A-000001"]["status"] == "CANCELLED"
        assert by_number["A-000001"]["cancel_reason_code"] == "SPOILED_FORM"
        assert by_number["A-000002"]["status"] == "ISSUED"
        assert event_types(engine, note["id"]) == ["ISSUED", "PRINTED", "CANCELLED"]
        assert len(notes_in_db(engine, admin.tenant_id)) == 2

    def test_job_is_editable_again_after_cancel(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, note = issued(client, op_h)
        assert (
            patch_job(client, op_h, job, cargo_description="Başka mal").status_code == 409
        )  # DISPATCHED: kilitli
        cancel_note(client, op_h, note["id"], "WRONG_DATA")
        fresh = data_of(client.get(f"{JOBS}/{job['id']}", headers=op_h))
        assert patch_job(client, op_h, fresh, cargo_description="Başka mal").status_code == 200

    def test_other_requires_a_text_and_nothing_changes_when_missing(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, note = issued(client, op_h)
        for blank in (None, "", "   "):
            response = cancel_note(client, op_h, note["id"], "OTHER", blank)
            assert response.status_code == 422, blank
            assert error_of(response)["details"][0]["field"] == "reason_text"
        assert note_row(engine, note["id"])["status"] == "ISSUED"
        assert job_status(engine, job["id"]) == "DISPATCHED"

        ok = cancel_note(client, op_h, note["id"], "OTHER", "Yazıcı kâğıdı sıkıştırdı")
        assert ok.status_code == 200
        assert data_of(ok)["cancel_reason_text"] == "Yazıcı kâğıdı sıkıştırdı"

    def test_reason_code_is_required_and_job_cancelled_cannot_be_chosen_directly(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, op_h)
        assert client.post(f"{NOTES}/{note['id']}/cancel", json={}, headers=op_h).status_code == 422
        assert cancel_note(client, op_h, note["id"], "JOB_CANCELLED").status_code == 422
        assert cancel_note(client, op_h, note["id"], "BILINMEYEN").status_code == 422

    def test_double_cancel_is_a_conflict_and_keeps_the_first_reason(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, op_h)
        assert cancel_note(client, op_h, note["id"], "SPOILED_FORM").status_code == 200
        second = cancel_note(client, op_h, note["id"], "WRONG_DATA")
        assert second.status_code == 409
        assert error_of(second)["code"] == "INVALID_STATE_TRANSITION"
        assert note_row(engine, note["id"])["cancel_reason_code"] == "SPOILED_FORM"

    def test_d6_delivered_job_note_cannot_be_cancelled(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, note = issued(client, op_h)
        assert deliver(client, op_h, job["id"]).status_code == 200
        response = cancel_note(client, op_h, note["id"])
        assert response.status_code == 409
        assert error_of(response)["code"] == "INVALID_STATE_TRANSITION"
        assert error_of(response)["details"][0]["rule"] == "D6"
        assert note_row(engine, note["id"])["status"] == "ISSUED"
        assert job_status(engine, job["id"]) == "DELIVERED"

    def test_br_note_10_invoiced_note_cannot_be_cancelled(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, note = issued(client, op_h)
        attach_invoice_item(engine, admin.tenant_id, job, note["id"])
        response = cancel_note(client, op_h, note["id"])
        assert response.status_code == 409
        assert error_of(response)["code"] == "NOTE_ALREADY_INVOICED"
        assert note_row(engine, note["id"])["status"] == "ISSUED"
        assert job_status(engine, job["id"]) == "DISPATCHED"

    def test_inactive_invoice_item_does_not_block(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """İptal edilmiş faturanın kalemi (is_active=0) irsaliyeyi bağlamaz."""
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, note = issued(client, op_h)
        attach_invoice_item(engine, admin.tenant_id, job, note["id"])
        run_sql(
            engine,
            "UPDATE invoice_items SET is_active = 0 WHERE transport_note_id = :n",
            n=note["id"],
        )
        assert cancel_note(client, op_h, note["id"]).status_code == 200

    def test_cancel_is_atomic_when_a_later_step_fails(
        self,
        client: TestClient,
        engine: Engine,
        create_account: AccountFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Olay yazılırken hata -> irsaliye ISSUED, sefer DISPATCHED, iptal alanları boş kalır."""
        from app.repositories.transport_note_repository import NoteEventRepository

        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, note = issued(client, op_h)
        with monkeypatch.context() as patch:
            patch.setattr(
                NoteEventRepository,
                "add",
                lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
            )
            failed = cancel_note(client, op_h, note["id"])
        assert failed.status_code == 500 and "boom" not in failed.text
        row = note_row(engine, note["id"])
        assert (row["status"], row["cancel_reason_code"], row["cancelled_by"]) == (
            "ISSUED",
            None,
            None,
        )
        assert job_status(engine, job["id"]) == "DISPATCHED"
        assert event_types(engine, note["id"]) == ["ISSUED"]
        assert cancel_note(client, op_h, note["id"]).status_code == 200  # düzelince çalışır

    def test_database_rejects_a_cancelled_note_without_a_reason(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """İkinci savunma: CK_notes_cancel_state (servis atlansa bile DB reddeder)."""
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, op_h)
        with pytest.raises(DBAPIError, match="CK_notes_cancel_state"):
            run_sql(
                engine,
                "UPDATE transport_notes SET status = 'CANCELLED' WHERE id = :i",
                i=note["id"],
            )
        with pytest.raises(DBAPIError, match="CK_notes_cancel_state"):
            run_sql(
                engine,
                "UPDATE transport_notes SET status = 'CANCELLED', cancel_reason_code = 'OTHER', "
                "cancelled_at = SYSUTCDATETIME(), cancelled_by = :u WHERE id = :i",
                i=note["id"],
                u=1,
            )

    def test_cancel_is_audited_with_reason_and_job_transition(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, op_h)
        cancel_note(client, op_h, note["id"], "OTHER", "Hatalı form")
        (row,) = audit_rows(engine, admin.tenant_id, "NOTE_CANCELLED", note["id"])
        assert row["status"] == {"old": "ISSUED", "new": "CANCELLED"}
        assert row["reason_code"]["new"] == "OTHER" and row["reason_text"]["new"] == "Hatalı form"
        assert (row["job_status_before"]["new"], row["job_status_after"]["new"]) == (
            "DISPATCHED",
            "DRAFT",
        )

    def test_foreign_note_is_404_and_untouched(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, op_h)
        _, _, other_h = workspace(client, create_account)
        assert cancel_note(client, other_h, note["id"]).status_code == 404
        assert note_row(engine, note["id"])["status"] == "ISSUED"


# ============================================================================== teslim


class TestDeliver:
    def test_delivers_a_dispatched_job_with_default_time(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, _ = issued(client, op_h)
        before = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=2)
        response = deliver(client, op_h, job["id"])
        assert response.status_code == 200, response.text
        body = data_of(response)
        assert body["execution_status"] == "DELIVERED"
        delivered = datetime.fromisoformat(body["delivered_at"]).replace(tzinfo=None)
        assert before <= delivered <= datetime.now(UTC).replace(tzinfo=None) + timedelta(seconds=2)
        (row,) = audit_rows(engine, admin.tenant_id, "JOB_DELIVERED", job["id"])
        assert row["execution_status"] == {"old": "DISPATCHED", "new": "DELIVERED"}

    def test_explicit_delivery_time_is_stored_as_utc(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, _ = issued(client, op_h)
        moment = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=1)
        local = moment.astimezone(timezone_istanbul())
        response = deliver(client, op_h, job["id"], {"delivered_at": local.isoformat()})
        assert response.status_code == 200, response.text
        assert job_columns(engine, job["id"])["delivered_at"] == moment.replace(tzinfo=None)

    @pytest.mark.parametrize("status", ["DRAFT", "DELIVERED", "CANCELLED"])
    def test_only_dispatched_jobs_can_be_delivered(
        self, client: TestClient, engine: Engine, create_account: AccountFactory, status: str
    ) -> None:
        _, _, op_h = workspace(client, create_account)
        job = ready_job(client, op_h)
        force_job(engine, job["id"], execution_status=status)
        response = deliver(client, op_h, job["id"])
        assert response.status_code == 409
        assert error_of(response)["code"] == "INVALID_STATE_TRANSITION"
        assert error_of(response)["details"][0]["rule"] == "BR-JOB-04"
        assert job_status(engine, job["id"]) == status

    def test_double_delivery_is_a_conflict(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, _ = issued(client, op_h)
        assert deliver(client, op_h, job["id"]).status_code == 200
        assert deliver(client, op_h, job["id"]).status_code == 409

    def test_future_and_pre_dispatch_times_are_rejected(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, _ = issued(client, op_h)
        future = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
        past = (datetime.now(UTC) - timedelta(days=2)).isoformat()
        for value in (future, past):
            response = deliver(client, op_h, job["id"], {"delivered_at": value})
            assert response.status_code == 422, value
            assert error_of(response)["details"][0]["field"] == "delivered_at"
        assert job_status(engine, job["id"]) == "DISPATCHED"

    def test_naive_timestamp_is_rejected(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, _ = issued(client, op_h)
        response = deliver(client, op_h, job["id"], {"delivered_at": "2026-11-16T10:00:00"})
        assert response.status_code == 422

    def test_unknown_and_foreign_job_are_404(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, _ = issued(client, op_h)
        _, _, other_h = workspace(client, create_account)
        assert deliver(client, other_h, job["id"]).status_code == 404
        assert deliver(client, op_h, 999_999_999).status_code == 404


def timezone_istanbul() -> Any:
    from zoneinfo import ZoneInfo

    return ZoneInfo("Europe/Istanbul")


# ============================================================================== iptal (sefer)


class TestCancelJob:
    def test_draft_job_is_cancelled_with_a_reason(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, _, op_h = workspace(client, create_account)
        job = ready_job(client, op_h)
        response = cancel_job(client, op_h, job["id"], "Müşteri vazgeçti")
        assert response.status_code == 200, response.text
        assert data_of(response)["execution_status"] == "CANCELLED"
        assert job_columns(engine, job["id"])["cancel_reason"] == "Müşteri vazgeçti"
        (row,) = audit_rows(engine, admin.tenant_id, "JOB_CANCELLED", job["id"])
        assert row["execution_status"] == {"old": "DRAFT", "new": "CANCELLED"}
        assert row["reason"]["new"] == "Müşteri vazgeçti"

    def test_dispatched_job_cancels_its_note_in_the_same_transaction(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        series = make_series(client, admin_h)
        cards = make_cards(client, op_h)
        job, note = issued(client, op_h, cards)

        response = cancel_job(client, op_h, job["id"], "Araç arızalandı")
        assert response.status_code == 200, response.text
        assert data_of(response)["execution_status"] == "CANCELLED"
        row = note_row(engine, note["id"])
        assert (row["status"], row["cancel_reason_code"], row["cancel_reason_text"]) == (
            "CANCELLED",
            "JOB_CANCELLED",
            "Araç arızalandı",
        )
        assert event_types(engine, note["id"]) == ["ISSUED", "CANCELLED"]
        assert len(audit_rows(engine, admin.tenant_id, "NOTE_CANCELLED", note["id"])) == 1
        assert len(audit_rows(engine, admin.tenant_id, "JOB_CANCELLED", job["id"])) == 1

        # numara harcanmış kalır (BR-NOTE-08): sonraki sefer 000002 alır
        other = data_of(issue(client, op_h, ready_job(client, op_h, cards)["id"]))
        assert other["document_number"] == "A-000002"
        assert series_next(engine, series["id"]) == 3

    def test_cancelled_job_cannot_be_issued_or_edited_or_cancelled_again(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job = ready_job(client, op_h)
        cancel_job(client, op_h, job["id"])
        assert issue(client, op_h, job["id"]).status_code == 409
        assert cancel_job(client, op_h, job["id"]).status_code == 409
        assert deliver(client, op_h, job["id"]).status_code == 409

    def test_delivered_job_cannot_be_cancelled_d6(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, note = issued(client, op_h)
        deliver(client, op_h, job["id"])
        response = cancel_job(client, op_h, job["id"])
        assert response.status_code == 409
        assert error_of(response)["code"] == "INVALID_STATE_TRANSITION"
        assert job_status(engine, job["id"]) == "DELIVERED"
        assert note_row(engine, note["id"])["status"] == "ISSUED"

    def test_invoiced_job_cannot_be_cancelled(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, _, op_h = workspace(client, create_account)
        job = ready_job(client, op_h)
        run_sql(
            engine,
            "UPDATE transport_jobs SET invoicing_status = 'INVOICED' WHERE id = :i",
            i=job["id"],
        )
        response = cancel_job(client, op_h, job["id"])
        assert response.status_code == 409
        assert job_status(engine, job["id"]) == "DRAFT"

    @pytest.mark.parametrize("reason", ["", "   "])
    def test_blank_reason_is_rejected(
        self, client: TestClient, engine: Engine, create_account: AccountFactory, reason: str
    ) -> None:
        _, _, op_h = workspace(client, create_account)
        job = ready_job(client, op_h)
        assert cancel_job(client, op_h, job["id"], reason).status_code == 422
        assert job_status(engine, job["id"]) == "DRAFT"

    def test_invoice_item_blocks_and_rolls_back_the_whole_cancellation(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """Aktif fatura kalemi varsa sefer iptali de başarısız olur; yarım kalmaz."""
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, note = issued(client, op_h)
        attach_invoice_item(engine, admin.tenant_id, job, note["id"])
        response = cancel_job(client, op_h, job["id"])
        assert response.status_code == 409
        assert error_of(response)["code"] == "NOTE_ALREADY_INVOICED"
        assert job_status(engine, job["id"]) == "DISPATCHED"
        assert note_row(engine, note["id"])["status"] == "ISSUED"

    def test_unknown_job_is_404(self, client: TestClient, create_account: AccountFactory) -> None:
        _, _, op_h = workspace(client, create_account)
        assert cancel_job(client, op_h, 999_999_999).status_code == 404


# ============================================================================== kilit sırası


class TestConcurrency:
    def test_cancel_note_racing_cancel_job_never_deadlocks(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """Kilit sırası sefer -> irsaliye: iki yönlü yarışta deadlock (500) OLMAZ, tutarlı sonuç."""
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h, end=500)
        cards = make_cards(client, op_h)
        for _ in range(6):
            job, note = issued(client, op_h, cards)
            with ThreadPoolExecutor(max_workers=3) as pool:
                futures = [
                    pool.submit(cancel_note, client, op_h, note["id"]),
                    pool.submit(cancel_job, client, op_h, job["id"]),
                    pool.submit(print_note, client, op_h, note["id"]),
                ]
                codes = [f.result(timeout=60).status_code for f in futures]
            assert 500 not in codes, codes
            assert note_row(engine, note["id"])["status"] == "CANCELLED"
            assert job_status(engine, job["id"]) in ("DRAFT", "CANCELLED")

    def test_deliver_racing_cancel_note_has_one_winner(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """D6 yarışı: teslim ile iptal aynı anda -> tek kazanan, ikisi birden OLMAZ."""
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h, end=500)
        cards = make_cards(client, op_h)
        for _ in range(6):
            job, note = issued(client, op_h, cards)
            with ThreadPoolExecutor(max_workers=2) as pool:
                d = pool.submit(deliver, client, op_h, job["id"])
                c = pool.submit(cancel_note, client, op_h, note["id"])
                delivered, cancelled = d.result(timeout=60), c.result(timeout=60)
            assert {delivered.status_code, cancelled.status_code} <= {200, 409}
            assert (delivered.status_code, cancelled.status_code) in ((200, 409), (409, 200))
            status, n_status = job_status(engine, job["id"]), note_row(engine, note["id"])["status"]
            assert (status, n_status) in (("DELIVERED", "ISSUED"), ("DRAFT", "CANCELLED"))


# ============================================================================== okuma


class TestReads:
    def test_detail_returns_snapshot_and_chronological_events(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        job, note = issued(client, op_h)
        print_note(client, op_h, note["id"])
        print_note(client, op_h, note["id"])
        detail = data_of(client.get(f"{NOTES}/{note['id']}", headers=op_h))
        assert detail["document_number"] == "A-000001" and detail["job_number"] == job["job_number"]
        assert [e["event_type"] for e in detail["events"]] == ["ISSUED", "PRINTED", "REPRINTED"]
        assert detail["print_count"] == 2 and detail["last_printed_at"]
        assert detail["snapshot"]["cargo_description"] == job["cargo_description"]
        assert "driver_identity_number" not in detail["snapshot"]

    def test_list_filters_search_and_paging(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h, end=500)
        cards = make_cards(client, op_h)
        notes = [issued(client, op_h, cards)[1] for _ in range(3)]
        cancel_note(client, op_h, notes[0]["id"])

        everything = client.get(NOTES, headers=op_h)
        assert [n["document_number"] for n in data_of(everything)] == [
            "A-000003",
            "A-000002",
            "A-000001",
        ]  # en yeni önce; iptal edilen de listede
        assert everything.json()["meta"]["total"] == 3

        only_cancelled = data_of(client.get(f"{NOTES}?status=CANCELLED", headers=op_h))
        assert [n["document_number"] for n in only_cancelled] == ["A-000001"]
        assert len(data_of(client.get(f"{NOTES}?status=ISSUED", headers=op_h))) == 2

        page = client.get(f"{NOTES}?page=2&page_size=2", headers=op_h)
        assert [n["document_number"] for n in data_of(page)] == ["A-000001"]
        assert page.json()["meta"]["total"] == 3

        today = datetime.now(UTC).date()
        tomorrow = (today + timedelta(days=2)).isoformat()
        assert len(data_of(client.get(f"{NOTES}?from={tomorrow}", headers=op_h))) == 0
        assert len(data_of(client.get(f"{NOTES}?to={tomorrow}", headers=op_h))) == 3

        assert [
            n["document_number"] for n in data_of(client.get(f"{NOTES}?q=000002", headers=op_h))
        ] == ["A-000002"]
        assert len(data_of(client.get(f"{NOTES}?q=Gönderen", headers=op_h))) == 3
        assert data_of(client.get(f"{NOTES}?q=Yokböylebir", headers=op_h)) == []

    def test_search_by_plate_ignores_spaces_dashes_and_case_and_escapes_wildcards(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        cards = make_cards(client, op_h)
        client.patch(
            f"/api/v1/vehicles/{cards['vehicle_id']}",
            json={"plate_number": "34 ABC 123"},
            headers=admin_h,
        )
        issued(client, op_h, cards)
        assert len(data_of(client.get(f"{NOTES}?q=34-abc 123", headers=op_h))) == 1
        assert len(data_of(client.get(f"{NOTES}?q=ABC", headers=op_h))) == 1
        assert data_of(client.get(f"{NOTES}?q=%25", headers=op_h)) == []  # '%' joker DEĞİL
        assert data_of(client.get(f"{NOTES}?q=_", headers=op_h)) == []

    def test_list_and_detail_are_tenant_scoped(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, op_h)
        _, _, other_h = workspace(client, create_account)
        assert data_of(client.get(NOTES, headers=other_h)) == []
        assert client.get(f"{NOTES}/{note['id']}", headers=other_h).status_code == 404

    def test_invalid_filter_values_are_422(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        _, _, op_h = workspace(client, create_account)
        assert client.get(f"{NOTES}?status=NOPE", headers=op_h).status_code == 422
        assert client.get(f"{NOTES}?from=bozuk", headers=op_h).status_code == 422
        assert client.get(f"{NOTES}?page=0", headers=op_h).status_code == 422


# ============================================================================== yetki matrisi


ROLES = ["ADMIN", "OPERATOR", "DISPATCHER", "FINANCE", "VIEWER"]


class TestPermissionMatrix:
    """AT-20/21/22. Oku: hepsi; bas: A,O,D; irsaliye iptal, teslim, sefer iptal: A,O."""

    @pytest.mark.parametrize("role", ROLES)
    def test_read_endpoints_are_open_to_every_role(
        self, client: TestClient, create_account: AccountFactory, role: str
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, op_h)
        headers = login_headers(client, create_account(role=role, tenant_id=admin.tenant_id))
        assert client.get(NOTES, headers=headers).status_code == 200
        assert client.get(f"{NOTES}/{note['id']}", headers=headers).status_code == 200

    @pytest.mark.parametrize(
        ("role", "allowed"),
        [
            ("ADMIN", True),
            ("OPERATOR", True),
            ("DISPATCHER", True),
            ("FINANCE", False),
            ("VIEWER", False),
        ],
    )
    def test_print(
        self, client: TestClient, create_account: AccountFactory, role: str, allowed: bool
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h)
        _, note = issued(client, op_h)
        headers = login_headers(client, create_account(role=role, tenant_id=admin.tenant_id))
        assert print_note(client, headers, note["id"]).status_code == (200 if allowed else 403)

    @pytest.mark.parametrize(
        ("role", "allowed"),
        [
            ("ADMIN", True),
            ("OPERATOR", True),
            ("DISPATCHER", False),
            ("FINANCE", False),
            ("VIEWER", False),
        ],
    )
    def test_cancel_note_deliver_and_cancel_job(
        self,
        client: TestClient,
        engine: Engine,
        create_account: AccountFactory,
        role: str,
        allowed: bool,
    ) -> None:
        admin, admin_h, op_h = workspace(client, create_account)
        make_series(client, admin_h, end=500)
        cards = make_cards(client, op_h)
        headers = login_headers(client, create_account(role=role, tenant_id=admin.tenant_id))
        expected = 200 if allowed else 403

        _, note = issued(client, op_h, cards)
        assert cancel_note(client, headers, note["id"]).status_code == expected
        job, _ = issued(client, op_h, cards)
        assert deliver(client, headers, job["id"]).status_code == expected
        job2, _ = issued(client, op_h, cards)
        assert cancel_job(client, headers, job2["id"]).status_code == expected
        if not allowed:  # reddedilen çağrı hiçbir şeyi değiştirmedi
            assert job_status(engine, job["id"]) == "DISPATCHED"
            assert job_status(engine, job2["id"]) == "DISPATCHED"

    def test_unauthenticated_is_401(self, client: TestClient) -> None:
        assert client.get(NOTES).status_code == 401
        assert client.get(f"{NOTES}/1").status_code == 401
        assert client.post(f"{NOTES}/1/print").status_code == 401
        assert client.post(f"{NOTES}/1/cancel", json={"reason_code": "OTHER"}).status_code == 401
        assert client.post(f"{JOBS}/1/deliver").status_code == 401
        assert client.post(f"{JOBS}/1/cancel", json={"reason": "x"}).status_code == 401

    @pytest.mark.parametrize(
        ("role", "request_args"),
        [
            ("FINANCE", ("post", f"{NOTES}/1/print", None)),
            ("VIEWER", ("post", f"{NOTES}/1/print", None)),
            ("DISPATCHER", ("post", f"{NOTES}/1/cancel", {"reason_code": "SPOILED_FORM"})),
            ("FINANCE", ("post", f"{NOTES}/1/cancel", {"reason_code": "SPOILED_FORM"})),
            ("DISPATCHER", ("post", f"{JOBS}/1/deliver", None)),
            ("DISPATCHER", ("post", f"{JOBS}/1/cancel", {"reason": "x"})),
            ("FINANCE", ("post", f"{JOBS}/1/cancel", {"reason": "x"})),
        ],
    )
    def test_endpoint_layer_refuses_before_any_service_is_reached(
        self,
        client: TestClient,
        create_account: AccountFactory,
        role: str,
        request_args: tuple[str, str, Any],
    ) -> None:
        """Endpoint izni TEK BAŞINA test edilir: servis katmanı yerine bir casus konur. Aksi hâlde
        servisteki ikinci savunma, endpoint'teki gevşekliği maskeler (mutasyon M17)."""
        from app.api.deps import get_note_service, get_transport_service

        called: list[str] = []

        class Spy:
            def __getattr__(self, name: str) -> Any:
                called.append(name)
                raise AssertionError(f"servis çağrıldı: {name}")

        admin = create_account(role="ADMIN")
        headers = login_headers(client, create_account(role=role, tenant_id=admin.tenant_id))
        overrides = client.app.dependency_overrides  # type: ignore[attr-defined]
        overrides[get_note_service] = lambda: Spy()
        overrides[get_transport_service] = lambda: Spy()
        try:
            method, path, body = request_args
            response = client.request(method, path, json=body, headers=headers)
        finally:
            overrides.pop(get_note_service, None)
            overrides.pop(get_transport_service, None)
        assert response.status_code == 403
        assert called == []

    @pytest.mark.parametrize(
        ("call", "role"),
        [
            ("print_note", Role.FINANCE),
            ("print_note", Role.VIEWER),
            ("cancel_note", Role.DISPATCHER),
            ("cancel_note", Role.FINANCE),
            ("cancel_note", Role.VIEWER),
        ],
    )
    def test_note_service_refuses_directly_second_layer(
        self, engine: Engine, create_account: AccountFactory, call: str, role: Role
    ) -> None:
        """BR-SEC-03: endpoint atlansa bile servis izni yeniden doğrular."""
        from app.services.note_service import NoteService

        account = create_account(role=role.value)
        ctx = RequestContext(account.user_id, account.tenant_id, role, account.email, "T")
        with Session(engine, expire_on_commit=False) as session:
            service = NoteService(session)
            with pytest.raises(AppError) as caught:
                if call == "print_note":
                    service.print_note(ctx, 1)
                else:
                    service.cancel_note(ctx, 1, "SPOILED_FORM", None)
        assert caught.value.code is ErrorCode.FORBIDDEN

    @pytest.mark.parametrize("role", [Role.DISPATCHER, Role.FINANCE, Role.VIEWER])
    @pytest.mark.parametrize("call", ["deliver", "cancel"])
    def test_transport_service_refuses_directly_second_layer(
        self, engine: Engine, create_account: AccountFactory, role: Role, call: str
    ) -> None:
        from app.services.transport_service import TransportService

        account = create_account(role=role.value)
        ctx = RequestContext(account.user_id, account.tenant_id, role, account.email, "T")
        with Session(engine, expire_on_commit=False) as session, pytest.raises(AppError) as caught:
            service = TransportService(session)
            if call == "deliver":
                service.deliver(ctx, 1)
            else:
                service.cancel(ctx, 1, "neden")
        assert caught.value.code is ErrorCode.FORBIDDEN
