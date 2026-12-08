"""Migration 021: şema incelemesinde bulunan tutarlılık açıklarının kapandığını KANITLAR.

Her kural için iki yön denenir: yanlış veri REDDEDİLİR (doğru kısıt adıyla) ve doğru veri
KABUL EDİLİR (kısıt fazla sıkı değil). Ayrıca iki türetilmiş alanın (sefer `invoicing_status`,
irsaliye `print_count`) gerçek akışlar boyunca kaynağıyla tutarlı kaldığı denetlenir.

  1. transport_notes.series_code = note_series.series_code  (FK_transport_notes_series_code)
  2. ledger_entries.party_id = invoices.customer_id          (FK_ledger_entries_invoice_party)
  3. parties: en az bir rol                                  (CK_parties_role + servis kuralı)
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from scripts.check_derived_drift import find_drift
from tests.integration.api_helpers import login_headers
from tests.integration.conftest import Account
from tests.integration.sql_helpers import run_sql, scalar, seed_full_chain
from tests.integration.test_invoice_lifecycle import Env, cancel_invoice, issue_invoice
from tests.integration.transport_helpers import Headers, data_of, error_of

PARTIES = "/api/v1/parties"
NOTES = "/api/v1/transport-notes"

# Bir irsaliyeyi, değiştirilen kolonlar dışında aynen kopyalayan INSERT (tüm NOT NULL kolonlar).
_NOTE_COPY = """
INSERT INTO dbo.transport_notes (tenant_id, job_id, series_id, series_code, sequence_number,
    document_number, issue_date, daily_sequence, issued_by, template_version,
    ss_carrier_title, ss_carrier_tax_office, ss_carrier_tax_number, ss_carrier_address,
    ss_shipper_title, ss_shipper_address, ss_receiver_title, ss_receiver_address,
    ss_origin, ss_destination, ss_vehicle_plate, ss_driver_name, ss_cargo_description,
    ss_quantity, ss_unit)
SELECT tenant_id, job_id, series_id, :code, 2, :doc, issue_date, 2, issued_by, template_version,
    ss_carrier_title, ss_carrier_tax_office, ss_carrier_tax_number, ss_carrier_address,
    ss_shipper_title, ss_shipper_address, ss_receiver_title, ss_receiver_address,
    ss_origin, ss_destination, ss_vehicle_plate, ss_driver_name, ss_cargo_description,
    ss_quantity, ss_unit
  FROM dbo.transport_notes WHERE id = :id
"""


def _rejected_by(engine: Engine, constraint: str, sql: str, **params: object) -> None:
    """SQL'i ayrı bir transaction'da çalıştırır; tam olarak `constraint` ile reddedilmeli."""
    with pytest.raises(DBAPIError) as caught, engine.begin() as connection:
        connection.execute(text(sql), params)
    assert constraint in str(caught.value.orig), caught.value.orig


@pytest.fixture
def chain(engine: Engine, create_account: Callable[..., Account]) -> tuple[Account, dict[str, int]]:
    account = create_account(role="ADMIN")
    with engine.begin() as connection:
        ids = seed_full_chain(connection, account.tenant_id, account.user_id)
    return account, ids


def _cancel_note_sql(connection: Connection, note_id: int, user_id: int) -> None:
    """Aynı sefere ikinci irsaliye yazılabilsin diye ilkini iptal eder (UX_..._active_job)."""
    connection.execute(
        text(
            "UPDATE dbo.transport_notes SET status = 'CANCELLED', "
            "cancel_reason_code = 'SPOILED_FORM', cancelled_at = SYSUTCDATETIME(), "
            "cancelled_by = :u WHERE id = :i"
        ),
        {"u": user_id, "i": note_id},
    )


# ------------------------------------------------------------------ 1) irsaliye seri kodu


class TestNoteSeriesCode:
    def test_note_with_a_series_code_other_than_its_series_is_rejected(
        self, engine: Engine, chain: tuple[Account, dict[str, int]]
    ) -> None:
        account, ids = chain
        with engine.begin() as connection:
            _cancel_note_sql(connection, ids["note"], account.user_id)
            connection.execute(
                text(
                    "INSERT INTO dbo.note_series (tenant_id, series_code, start_number, "
                    "end_number, next_number) VALUES (:t, 'B', 1, 100, 1)"
                ),
                {"t": account.tenant_id},
            )
        # A koçanının id'si, B serisinin harfi: eskiden kabul ediliyordu.
        _rejected_by(
            engine,
            "FK_transport_notes_series_code",
            _NOTE_COPY,
            code="B",
            doc="B-000002",
            id=ids["note"],
        )

    def test_note_with_the_matching_series_code_is_accepted(
        self, engine: Engine, chain: tuple[Account, dict[str, int]]
    ) -> None:
        """Pozitif kontrol: aynı kopya, doğru harfle yazılabiliyor (kısıt fazla sıkı değil)."""
        account, ids = chain
        with engine.begin() as connection:
            _cancel_note_sql(connection, ids["note"], account.user_id)
            connection.execute(
                text(_NOTE_COPY), {"code": "A", "doc": "A-000002", "id": ids["note"]}
            )
        count = scalar(
            engine,
            "SELECT COUNT(*) FROM dbo.transport_notes WHERE job_id = :j",
            j=ids["job"],
        )
        assert count == 2

    def test_series_code_of_a_used_series_cannot_change(
        self, engine: Engine, chain: tuple[Account, dict[str, int]]
    ) -> None:
        """Yan etki (istenen): kullanılmış koçanın harfi değişirse basılı belgeler yalan olur."""
        _, ids = chain
        _rejected_by(
            engine,
            "FK_transport_notes_series_code",
            "UPDATE dbo.note_series SET series_code = 'Z' WHERE id = :s",
            s=ids["series"],
        )


# ------------------------------------------------------- 2) cari satırın firması = müşteri


class TestLedgerInvoiceParty:
    _PAYMENT = (
        "INSERT INTO dbo.ledger_entries (tenant_id, party_id, entry_type, invoice_id, "
        "entry_date, credit) VALUES (:t, :p, 'PAYMENT', :i, '2026-11-20', 10)"
    )

    def test_entry_for_an_invoice_on_another_partys_account_is_rejected(
        self, engine: Engine, chain: tuple[Account, dict[str, int]]
    ) -> None:
        account, ids = chain
        _rejected_by(
            engine,
            "FK_ledger_entries_invoice_party",
            self._PAYMENT,
            t=account.tenant_id,
            p=ids["shipper"],  # faturanın müşterisi DEĞİL
            i=ids["invoice"],
        )

    def test_entry_on_the_invoice_customers_account_is_accepted(
        self, engine: Engine, chain: tuple[Account, dict[str, int]]
    ) -> None:
        account, ids = chain
        with engine.begin() as connection:
            connection.execute(
                text(self._PAYMENT),
                {"t": account.tenant_id, "p": ids["customer"], "i": ids["invoice"]},
            )

    def test_entry_without_an_invoice_is_not_checked(
        self, engine: Engine, chain: tuple[Account, dict[str, int]]
    ) -> None:
        """invoice_id boşsa bileşik FK devre dışı: bağımsız tahsilat her firmaya yazılabilir."""
        account, ids = chain
        with engine.begin() as connection:
            connection.execute(
                text(self._PAYMENT),
                {"t": account.tenant_id, "p": ids["shipper"], "i": None},
            )


# ------------------------------------------------------------------ 3) firmanın rolü


class TestPartyRole:
    def test_database_rejects_a_party_without_any_role(
        self, engine: Engine, create_account: Callable[..., Account]
    ) -> None:
        account = create_account(role="ADMIN")
        _rejected_by(
            engine,
            "CK_parties_role",
            "INSERT INTO dbo.parties (tenant_id, name) VALUES (:t, 'Rolsüz')",
            t=account.tenant_id,
        )

    def test_api_refuses_to_create_a_party_without_any_role(
        self, engine: Engine, client: TestClient, admin_headers: tuple[Account, Headers]
    ) -> None:
        account, headers = admin_headers
        response = client.post(PARTIES, json={"name": "Rolsüz Ltd."}, headers=headers)
        assert response.status_code == 422, response.text
        error = error_of(response)
        assert error["code"] == "VALIDATION_ERROR"
        assert {d["rule"] for d in error["details"]} == {"party_role_required"}
        roles = {"is_customer", "is_shipper", "is_receiver"}
        assert {d["field"] for d in error["details"]} == roles
        written = scalar(
            engine, "SELECT COUNT(*) FROM dbo.parties WHERE tenant_id = :t", t=account.tenant_id
        )
        assert written == 0

    def test_api_refuses_to_remove_the_last_role(
        self, engine: Engine, client: TestClient, admin_headers: tuple[Account, Headers]
    ) -> None:
        _, headers = admin_headers
        party = data_of(
            client.post(PARTIES, json={"name": "Tek Rol", "is_customer": True}, headers=headers)
        )
        response = client.patch(
            f"{PARTIES}/{party['id']}", json={"is_customer": False}, headers=headers
        )
        assert response.status_code == 422, response.text
        assert error_of(response)["details"][0]["rule"] == "party_role_required"
        still = scalar(engine, "SELECT is_customer FROM dbo.parties WHERE id = :i", i=party["id"])
        assert still is True

    def test_api_allows_swapping_roles_in_one_request(
        self, client: TestClient, admin_headers: tuple[Account, Headers]
    ) -> None:
        """Kural birleşik SON durumu denetler: bir rol kapanıp diğeri açılabilir."""
        _, headers = admin_headers
        party = data_of(
            client.post(PARTIES, json={"name": "Rol Değişir", "is_customer": True}, headers=headers)
        )
        response = client.patch(
            f"{PARTIES}/{party['id']}",
            json={"is_customer": False, "is_shipper": True},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert data_of(response)["is_shipper"] is True


@pytest.fixture
def admin_headers(
    client: TestClient, create_account: Callable[..., Account]
) -> tuple[Account, Headers]:
    account = create_account(role="ADMIN")
    return account, login_headers(client, account)


# ------------------------------------------------- 4) türetilmiş alanlar kaynağıyla tutarlı

# Sefer INVOICED  <=>  seferin KESİLMİŞ (ISSUED) bir faturada aktif kalemi var.
_JOB_DRIFT = """
SELECT COUNT(*) FROM dbo.transport_jobs AS j
 WHERE j.tenant_id = :t
   AND (CASE WHEN j.invoicing_status = 'INVOICED' THEN 1 ELSE 0 END)
    <> (CASE WHEN EXISTS (SELECT 1 FROM dbo.invoice_items AS ii
                            JOIN dbo.invoices AS i ON i.id = ii.invoice_id
                           WHERE ii.job_id = j.id AND ii.is_active = 1 AND i.status = 'ISSUED')
             THEN 1 ELSE 0 END)
"""
# print_count = PRINTED + REPRINTED olay sayısı.
_PRINT_DRIFT = """
SELECT COUNT(*) FROM dbo.transport_notes AS n
 WHERE n.tenant_id = :t
   AND n.print_count <> (SELECT COUNT(*) FROM dbo.transport_note_events AS e
                          WHERE e.note_id = n.id AND e.event_type IN ('PRINTED', 'REPRINTED'))
"""


@pytest.fixture
def lifecycle(client: TestClient, engine: Engine, create_account: Callable[..., Account]) -> Env:
    return Env(client, engine, create_account)


def _assert_no_drift(env: Env, when: str) -> None:
    jobs = scalar(env.engine, _JOB_DRIFT, t=env.tenant_id)
    prints = scalar(env.engine, _PRINT_DRIFT, t=env.tenant_id)
    assert (jobs, prints) == (0, 0), f"{when}: tutarsız sefer={jobs}, irsaliye={prints}"


def test_derived_status_fields_follow_their_source_through_the_lifecycle(lifecycle: Env) -> None:
    """`invoicing_status` ve `print_count` yalnız servis tarafından tutulur (DB kuralı yok).
    Taslak -> kesim -> baskı -> iptal -> yeniden kesim boyunca kaynaklarıyla aynı kalmalı."""
    env = lifecycle
    draft, _, notes = env.draft("1000", "2000")
    _assert_no_drift(env, "taslak")

    for note_id in (notes[0], notes[0], notes[1]):  # ilk irsaliye iki kez (PRINTED + REPRINTED)
        response = env.client.post(f"{NOTES}/{note_id}/print", headers=env.op_h)
        assert response.status_code == 200, response.text
    _assert_no_drift(env, "baskı")

    issued = issue_invoice(env.client, env.fin_h, draft["id"])
    assert issued.status_code == 200, issued.text
    _assert_no_drift(env, "kesim")

    cancelled = cancel_invoice(env.client, env.fin_h, draft["id"])
    assert cancelled.status_code == 200, cancelled.text
    _assert_no_drift(env, "iptal")

    env.issued("500")
    _assert_no_drift(env, "yeniden kesim")


# ------------------------------- 5) migration 022: seferin fatura durumunu veritabanı günceller


def _job_status(engine: Engine, job_id: int) -> object:
    return scalar(engine, "SELECT invoicing_status FROM dbo.transport_jobs WHERE id = :j", j=job_id)


def test_database_keeps_invoicing_status_in_step_when_the_service_is_bypassed(
    lifecycle: Env,
) -> None:
    """Eskiden: kalem elle pasife alınınca sefer INVOICED kalır, hiç faturalanmazdı."""
    env = lifecycle
    invoice, jobs, _ = env.issued("1000")
    job_id = jobs[0]["id"]
    assert _job_status(env.engine, job_id) == "INVOICED"

    run_sql(
        env.engine,
        "UPDATE dbo.invoice_items SET is_active = 0 WHERE invoice_id = :i",
        i=invoice["id"],
    )
    assert _job_status(env.engine, job_id) == "UNBILLED"
    _assert_no_drift(env, "elle pasife alma")


def test_drift_report_finds_a_directly_edited_status(lifecycle: Env) -> None:
    """Kolonun kendisi elle bozulursa trigger görmez; gece raporu yakalar."""
    env = lifecycle
    _, jobs, _ = env.draft("1000")
    run_sql(
        env.engine,
        "UPDATE dbo.transport_jobs SET invoicing_status = 'INVOICED' WHERE id = :j",
        j=jobs[0]["id"],
    )
    with Session(env.engine) as session:
        drift = find_drift(session)
    assert drift["invoicing_status"].get(env.tenant_id) == 1
    assert drift["print_count"].get(env.tenant_id) is None
