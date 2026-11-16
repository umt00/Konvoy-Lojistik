"""Test altyapısı doğrulaması: iş zinciri kurulup `purge_tenant_domain_data` ile tamamen silinir.

İki amaç:
  1. Temizleyici trigger'lı tablolarda (irsaliye, cari, olay) gerçekten çalışıyor ve trigger'ları
     TEKRAR AÇIYOR (yoksa sonraki testler korumasız veritabanında koşar).
  2. Zincirdeki ham SQL, canlı şemadaki zorunlu kolonları/kısıtları belgeler; sonraki fazlar
     (kartlar, sefer, irsaliye, fatura) aynı şemaya dayanır.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from tests.integration.conftest import Account
from tests.integration.sql_helpers import purge_tenant_domain_data, scalar, seed_full_chain

DOMAIN_TABLES = (
    "invoice_items",
    "ledger_entries",
    "invoices",
    "expenses",
    "transport_note_events",
    "transport_notes",
    "transport_jobs",
    "note_series",
    "document_counters",
    "drivers",
    "vehicles",
    "parties",
)

NOTE_TRIGGERS = (
    ("transport_notes", "TR_transport_notes_no_delete"),
    ("transport_notes", "TR_transport_notes_immutable"),
    ("ledger_entries", "TR_ledger_entries_append_only"),
    ("transport_note_events", "TR_transport_note_events_append_only"),
)


def _enabled(engine: Engine, table: str, trigger: str) -> bool:
    return (
        scalar(
            engine,
            "SELECT COUNT(*) FROM sys.triggers WHERE name = :n AND is_disabled = 0 "
            "AND parent_id = OBJECT_ID(:tbl)",
            n=trigger,
            tbl=f"dbo.{table}",
        )
        == 1
    )


def test_chain_is_purged_and_triggers_are_re_enabled(
    engine: Engine, create_account: Callable[..., Account]
) -> None:
    account = create_account(role="ADMIN")
    with engine.begin() as connection:
        seed_full_chain(connection, account.tenant_id, account.user_id)

    for table in DOMAIN_TABLES:
        count = scalar(
            engine, f"SELECT COUNT(*) FROM dbo.{table} WHERE tenant_id = :t", t=account.tenant_id
        )
        expected = 3 if table == "parties" else 1  # müşteri + gönderen + alıcı
        assert count == expected, f"{table}: {count} satır"

    with engine.begin() as connection:
        purge_tenant_domain_data(connection, account.tenant_id)

    for table in DOMAIN_TABLES:
        left = scalar(
            engine, f"SELECT COUNT(*) FROM dbo.{table} WHERE tenant_id = :t", t=account.tenant_id
        )
        assert left == 0, f"{table} temizlenmedi"
    for table, trigger in NOTE_TRIGGERS:
        assert _enabled(engine, table, trigger), f"{trigger} yeniden açılmadı"


def test_protections_hold_while_purge_exists(
    engine: Engine, create_account: Callable[..., Account]
) -> None:
    """Temizleyici varken bile normal bir DELETE hâlâ trigger'a takılır (korumalar canlı)."""
    account = create_account(role="ADMIN")
    with engine.begin() as connection:
        seed_full_chain(connection, account.tenant_id, account.user_id)

    for table in ("transport_notes", "ledger_entries", "transport_note_events"):
        with engine.connect() as connection, pytest.raises(DBAPIError) as caught:
            connection.execute(
                text(f"DELETE FROM dbo.{table} WHERE tenant_id = :t"), {"t": account.tenant_id}
            )
        assert "cannot be" in str(caught.value.orig) or "APPEND_ONLY" in str(caught.value.orig)
    # fixture teardown bu zinciri `purge_tenant_domain_data` ile siler.
