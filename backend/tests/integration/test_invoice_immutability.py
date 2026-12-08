"""D-4 (migration 014): düzenlenmiş faturanın VERİTABANI düzeyinde donması.

İki savunma ayrı ayrı sınanır (D18 ile aynı ilke):
  1. YAPISAL: `invoices` / `invoice_items` her kolonu ya trigger tanımında geçer ya da bu dosyadaki
     bilinçli "serbest" listededir. Yeni kolon eklenip trigger güncellenmezse test KIRILIR.
  2. DAVRANIŞSAL: her korunan kolon için ham SQL UPDATE denenir; THROW 50011/50012 beklenir.

Uygulama kuralları (InvoiceService) ayrıca sınanır; burada uygulama atlanır, doğrudan SQL gelir.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from tests.integration.sql_helpers import run_sql, scalar
from tests.integration.test_invoice_draft import INVOICES, body, create, priced
from tests.integration.test_ready_items_bulk_pricing import setup
from tests.integration.transport_helpers import AccountFactory, data_of, make_cards

INVOICE_TRIGGER = "dbo.TR_invoices_immutable"
ITEM_TRIGGER = "dbo.TR_invoice_items_immutable"

# Bilinçli SERBEST kolonlar (korunmayanlar). Yenisi eklenirse buraya ya da trigger'a girmek ZORUNDA.
INVOICE_MUTABLE = {"id", "status", "external_invoice_number", "cancelled_at", "cancel_reason"}
ITEM_MUTABLE = {"id", "is_active"}

# Trigger'ın korudığı kolonlar için DB'nin kabul edeceği, ESKİDEN FARKLI değerler (CHECK'lere uyar).
INVOICE_CHANGES: dict[str, str] = {
    "customer_id": "{other_customer}",
    "invoice_number": "'ZZ-9999'",
    "invoice_date": "DATEADD(day, 1, invoice_date)",
    "period_start": "'2026-01-01'",
    "period_end": "'2026-12-31'",
    "subtotal": "subtotal + 1",
    "vat_rate": "0.1000",
    "vat_amount": "vat_amount + 1",
    "withholding_rate": "0.5000",
    "withholding_amount": "withholding_amount + 1",
    "grand_total": "grand_total + 1",
    "payable_total": "payable_total + 1",
    "issued_at": "DATEADD(second, 1, issued_at)",
    "created_at": "DATEADD(second, 1, created_at)",
    "created_by": "NULL",
}
ITEM_CHANGES: dict[str, str] = {
    "ss_description": "N'değişti'",
    "ss_quantity": "ss_quantity + 1",
    "ss_unit": "'KG'",
    "ss_unit_price": "ss_unit_price + 1",
    "line_total": "line_total + 1",
    "created_at": "DATEADD(second, 1, created_at)",
    "created_by": "NULL",
}


def table_columns(engine: Engine, table: str) -> list[str]:
    with engine.connect() as connection:
        return list(
            connection.execute(
                text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = :t ORDER BY ORDINAL_POSITION"
                ),
                {"t": table},
            ).scalars()
        )


def trigger_definition(engine: Engine, trigger: str) -> str:
    return str(scalar(engine, f"SELECT OBJECT_DEFINITION(OBJECT_ID('{trigger}'))"))


class Fixture:
    """Bir şirkette TASLAK, DÜZENLENMİŞ, İPTAL fatura (kalemli) ve serbest bir irsaliye."""

    def __init__(self, client: TestClient, engine: Engine, create_account: AccountFactory) -> None:
        self.engine = engine
        admin, _, op_h, fin_h = setup(client, create_account)
        self.cards = make_cards(client, op_h)
        self.other_cards = make_cards(client, op_h)
        self.tenant_id = admin.tenant_id

        def invoice(unit_price: str) -> dict[str, Any]:
            _, note_id = priced(
                client, op_h, self.cards, price_type="PER_TRIP", unit_price=unit_price
            )
            return data_of(create(client, fin_h, body(self.cards["customer_id"], [note_id])))

        self.draft = invoice("100")
        self.issued = invoice("200")
        assert (
            client.post(f"{INVOICES}/{self.issued['id']}/issue", headers=fin_h).status_code == 200
        )
        self.cancelled = invoice("300")
        assert (
            client.post(f"{INVOICES}/{self.cancelled['id']}/issue", headers=fin_h).status_code
            == 200
        )
        cancel = client.post(
            f"{INVOICES}/{self.cancelled['id']}/cancel", json={"reason": "test"}, headers=fin_h
        )
        assert cancel.status_code == 200, cancel.text
        _, self.free_note = priced(client, op_h, self.cards, price_type="PER_TRIP", unit_price="1")

    def item_of(self, invoice: dict[str, Any]) -> int:
        return int(invoice["items"][0]["id"])

    def sql(self, statement: str, **params: object) -> None:
        run_sql(
            self.engine,
            statement.replace("{other_customer}", str(self.other_cards["customer_id"])),
            **params,
        )


@pytest.fixture
def fx(client: TestClient, engine: Engine, create_account: AccountFactory) -> Fixture:
    return Fixture(client, engine, create_account)


# ============================================================================== yapısal


def test_every_invoice_column_is_protected_or_deliberately_free(engine: Engine) -> None:
    definition = trigger_definition(engine, INVOICE_TRIGGER)
    unaccounted = [
        column
        for column in table_columns(engine, "invoices")
        if column not in INVOICE_MUTABLE
        and (f"i.{column}" not in definition or f"d.{column}" not in definition)
    ]
    assert not unaccounted, (
        f"TR_invoices_immutable şu kolonları KORUMUYOR: {unaccounted}. Yeni migration'da trigger'ı "
        "güncelleyin ya da bilinçli olarak INVOICE_MUTABLE listesine ekleyin."
    )


def test_every_item_column_is_protected_or_deliberately_free(engine: Engine) -> None:
    definition = trigger_definition(engine, ITEM_TRIGGER)
    unaccounted = [
        column
        for column in table_columns(engine, "invoice_items")
        if column not in ITEM_MUTABLE
        and (f"i.{column}" not in definition or f"d.{column}" not in definition)
    ]
    assert not unaccounted, f"TR_invoice_items_immutable şu kolonları KORUMUYOR: {unaccounted}"


def test_the_behavioural_tables_cover_every_protected_column(engine: Engine) -> None:
    """Aşağıdaki davranış testleri bir kolonu atlamasın: korunan her kolon ya burada ya da
    bilinçli bir istisna (kimlik/tenant/para birimi) olarak sayılır."""
    exempt = {"id", "tenant_id", "currency", "invoice_id", "transport_note_id", "job_id"}
    for table, mutable, changes in (
        ("invoices", INVOICE_MUTABLE, INVOICE_CHANGES),
        ("invoice_items", ITEM_MUTABLE, ITEM_CHANGES),
    ):
        protected = set(table_columns(engine, table)) - mutable - exempt
        assert protected == set(changes), (table, protected ^ set(changes))


# ============================================================================== fatura


class TestInvoiceTrigger:
    @pytest.mark.parametrize("column", sorted(INVOICE_CHANGES))
    def test_issued_invoice_columns_are_frozen(self, fx: Fixture, column: str) -> None:
        value = INVOICE_CHANGES[column]
        # customer_id (migration 021'den beri) cari borç satırının bileşik FK'sine bağlı: kesilmiş
        # faturanın borç satırı olduğundan FK trigger'dan ÖNCE reddeder. Trigger koruması
        # yapısal testle (trigger metninde geçiyor mu) ayrıca doğrulanır.
        expected = "FK_ledger_entries_invoice_party" if column == "customer_id" else "50011"
        with pytest.raises(DBAPIError, match=expected):
            fx.sql(f"UPDATE invoices SET {column} = {value} WHERE id = :i", i=fx.issued["id"])

    def test_issued_invoice_may_receive_the_official_number(self, fx: Fixture) -> None:
        fx.sql(
            "UPDATE invoices SET external_invoice_number = 'GIB2026000001' WHERE id = :i",
            i=fx.issued["id"],
        )
        assert (
            scalar(
                fx.engine,
                "SELECT external_invoice_number FROM invoices WHERE id = :i",
                i=fx.issued["id"],
            )
            == "GIB2026000001"
        )

    def test_issued_invoice_may_be_cancelled_and_nothing_else_moves(self, fx: Fixture) -> None:
        fx.sql(
            "UPDATE invoices SET status = 'CANCELLED', cancelled_at = SYSUTCDATETIME(), "
            "cancel_reason = N'neden' WHERE id = :i",
            i=fx.issued["id"],
        )
        assert (
            scalar(fx.engine, "SELECT status FROM invoices WHERE id = :i", i=fx.issued["id"])
            == "CANCELLED"
        )

    def test_cancel_cannot_smuggle_an_amount_change(self, fx: Fixture) -> None:
        with pytest.raises(DBAPIError, match="50011"):
            fx.sql(
                "UPDATE invoices SET status = 'CANCELLED', cancelled_at = SYSUTCDATETIME(), "
                "cancel_reason = N'neden', payable_total = payable_total + 1 WHERE id = :i",
                i=fx.issued["id"],
            )

    @pytest.mark.parametrize(
        "assignment",
        [
            "external_invoice_number = 'X'",
            "cancel_reason = N'başka'",
            "subtotal = subtotal + 1",
            "cancelled_at = DATEADD(second, 1, cancelled_at)",
        ],
    )
    def test_cancelled_invoice_never_changes(self, fx: Fixture, assignment: str) -> None:
        with pytest.raises(DBAPIError, match="50011"):
            fx.sql(f"UPDATE invoices SET {assignment} WHERE id = :i", i=fx.cancelled["id"])

    def test_cancelled_invoice_cannot_be_reissued(self, fx: Fixture) -> None:
        with pytest.raises(DBAPIError, match="50011"):
            fx.sql(
                "UPDATE invoices SET status = 'ISSUED', cancelled_at = NULL WHERE id = :i",
                i=fx.cancelled["id"],
            )

    def test_status_cannot_go_backwards(self, fx: Fixture) -> None:
        """Üç kural aynı hata NUMARASINI (50011) taşır; hangisinin tetiklendiği MESAJDAN anlaşılır.
        Geri dönüş, önce durum kuralına (2) takılmalı: yalnızca numarayı denetleyen bir test, bu
        kural silinse de diğer kurallar (3) hatayı üreteceği için geçerdi."""
        with pytest.raises(DBAPIError, match="invalid status transition"):
            fx.sql(
                "UPDATE invoices SET status = 'DRAFT', issued_at = NULL WHERE id = :i",
                i=fx.issued["id"],
            )

    def test_draft_invoice_is_still_freely_editable_and_can_move_forward(self, fx: Fixture) -> None:
        """Taslakta kısıt YOK: düzenleme (issue) toplamları yeniden hesaplayıp yazabilmeli."""
        fx.sql("UPDATE invoices SET subtotal = subtotal + 1 WHERE id = :i", i=fx.draft["id"])
        fx.sql(
            "UPDATE invoices SET status = 'ISSUED', issued_at = SYSUTCDATETIME() WHERE id = :i",
            i=fx.draft["id"],
        )

    def test_multi_row_update_is_checked_row_by_row_and_rolled_back_whole(
        self, fx: Fixture
    ) -> None:
        """Bir UPDATE hem taslağı hem düzenlenmişi etkilerse düzenlenmiş satır engellenir ve
        TÜM ifade geri alınır (taslak da değişmez)."""
        before = scalar(fx.engine, "SELECT subtotal FROM invoices WHERE id = :i", i=fx.draft["id"])
        with pytest.raises(DBAPIError, match="50011"):
            fx.sql(
                "UPDATE invoices SET subtotal = subtotal + 1 WHERE id IN (:a, :b)",
                a=fx.draft["id"],
                b=fx.issued["id"],
            )
        assert (
            scalar(fx.engine, "SELECT subtotal FROM invoices WHERE id = :i", i=fx.draft["id"])
            == before
        )


# ============================================================================== kalem


class TestItemTriggers:
    @pytest.mark.parametrize("column", sorted(ITEM_CHANGES))
    @pytest.mark.parametrize("which", ["draft", "issued"])
    def test_item_snapshot_columns_never_change(self, fx: Fixture, column: str, which: str) -> None:
        invoice = fx.draft if which == "draft" else fx.issued
        with pytest.raises(DBAPIError, match="50012"):
            fx.sql(
                f"UPDATE invoice_items SET {column} = {ITEM_CHANGES[column]} WHERE id = :i",
                i=fx.item_of(invoice),
            )

    def test_an_item_can_be_released_but_not_reactivated(self, fx: Fixture) -> None:
        item = fx.item_of(fx.draft)
        fx.sql("UPDATE invoice_items SET is_active = 0 WHERE id = :i", i=item)
        with pytest.raises(DBAPIError, match="50012"):
            fx.sql("UPDATE invoice_items SET is_active = 1 WHERE id = :i", i=item)

    def test_items_of_a_cancelled_invoice_stay_released(self, fx: Fixture) -> None:
        item = fx.item_of(fx.cancelled)
        assert scalar(fx.engine, "SELECT is_active FROM invoice_items WHERE id = :i", i=item) in (
            0,
            False,
        )
        with pytest.raises(DBAPIError, match="50012"):
            fx.sql("UPDATE invoice_items SET is_active = 1 WHERE id = :i", i=item)

    @staticmethod
    def _insert_item(fx: Fixture, invoice_id: int) -> None:
        note = fx.free_note
        job_id = scalar(fx.engine, "SELECT job_id FROM transport_notes WHERE id = :n", n=note)
        fx.sql(
            "INSERT INTO invoice_items (tenant_id, invoice_id, transport_note_id, job_id, "
            "ss_description, ss_quantity, ss_unit, ss_unit_price, line_total) "
            "VALUES (:t, :inv, :n, :j, N'kalem', 1, 'TRIP', 1, 1)",
            t=fx.tenant_id,
            inv=invoice_id,
            n=note,
            j=job_id,
        )

    @pytest.mark.parametrize("which", ["issued", "cancelled"])
    def test_items_cannot_be_added_to_a_non_draft_invoice(self, fx: Fixture, which: str) -> None:
        invoice = fx.issued if which == "issued" else fx.cancelled
        with pytest.raises(DBAPIError, match="50012"):
            self._insert_item(fx, invoice["id"])

    def test_items_can_be_added_to_a_draft_invoice(self, fx: Fixture) -> None:
        self._insert_item(fx, fx.draft["id"])
        count = scalar(
            fx.engine, "SELECT COUNT(*) FROM invoice_items WHERE invoice_id = :i", i=fx.draft["id"]
        )
        assert count == 2
