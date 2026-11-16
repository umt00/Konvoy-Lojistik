"""OQ-14 (KESİN KAPANIŞ): trigger'lı tablolarda ORM UPDATE/DELETE yolu.

SQL Server, AFTER trigger'ı olan bir tabloda `OUTPUT` (INTO'suz) içeren DML'e izin vermez. P2b'de
INSERT yolu `implicit_returning=False` ile kanıtlandı; P3 irsaliyeyi ORM ile UPDATE eder (baskı
sayacı, iptal). Bu dosya ORM yolunun TAMAMINI gerçek veritabanında doğrular:

  1. Serbest kolonlar (baskı/iptal alanları) ORM UPDATE ile güncellenir ve SQL'de `OUTPUT` yoktur.
  2. Korunan kolonlar (`ss_*`, numara...) ORM ile de DEĞİŞTİRİLEMEZ: trigger 50010.
  3. Olay tablosu yalnızca-ekleme: ORM UPDATE ve DELETE reddedilir. İrsaliye silinemez.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import Engine, event
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models.transport_note import TransportNote, TransportNoteEvent
from tests.integration.conftest import Account
from tests.integration.sql_helpers import seed_full_chain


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


@pytest.fixture
def seeded(engine: Engine, create_account: Callable[..., Account]) -> tuple[Account, int]:
    account = create_account(role="ADMIN")
    with engine.begin() as connection:
        ids = seed_full_chain(connection, account.tenant_id, account.user_id)
    return account, ids["note"]


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def test_orm_update_of_free_columns_works_and_emits_no_output_clause(
    engine: Engine, seeded: tuple[Account, int]
) -> None:
    account, note_id = seeded
    with Session(engine, expire_on_commit=False) as session, captured_sql(engine) as statements:
        with session.begin():
            note = session.get(TransportNote, note_id)
            assert note is not None
            note.print_count = note.print_count + 1
            note.last_printed_at = _now()
            note.last_printed_by = account.user_id
        updates = [s for s in statements if s.lstrip().upper().startswith("UPDATE")]
        assert updates, "ORM UPDATE üretmedi"
        assert all("OUTPUT" not in s.upper() for s in updates), updates
    with Session(engine) as session:
        assert session.get(TransportNote, note_id).print_count == 1  # type: ignore[union-attr]


def test_orm_cancel_update_passes_the_trigger(engine: Engine, seeded: tuple[Account, int]) -> None:
    account, note_id = seeded
    with Session(engine, expire_on_commit=False) as session, session.begin():
        note = session.get(TransportNote, note_id)
        assert note is not None
        note.status = "CANCELLED"
        note.cancel_reason_code = "SPOILED_FORM"
        note.cancelled_at = _now()
        note.cancelled_by = account.user_id
    with Session(engine) as session:
        assert session.get(TransportNote, note_id).status == "CANCELLED"  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("ss_vehicle_plate", "34ZZ999"),
        ("ss_carrier_title", "Değiştirilmiş Ünvan"),
        ("ss_quantity", 99),
        ("document_number", "Z-999999"),
        ("sequence_number", 777),
    ],
)
def test_orm_update_of_a_protected_column_is_rejected_by_the_trigger(
    engine: Engine, seeded: tuple[Account, int], column: str, value: object
) -> None:
    _, note_id = seeded
    with pytest.raises(DBAPIError, match="50010"), Session(engine) as session, session.begin():
        note = session.get(TransportNote, note_id)
        assert note is not None
        setattr(note, column, value)


def test_orm_cannot_delete_a_note(engine: Engine, seeded: tuple[Account, int]) -> None:
    _, note_id = seeded
    with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
        note = session.get(TransportNote, note_id)
        assert note is not None
        session.delete(note)
    with Session(engine) as session:
        assert session.get(TransportNote, note_id) is not None


def test_events_are_append_only_through_the_orm(
    engine: Engine, seeded: tuple[Account, int]
) -> None:
    account, note_id = seeded
    with Session(engine, expire_on_commit=False) as session, session.begin():
        added = TransportNoteEvent(
            tenant_id=account.tenant_id,
            note_id=note_id,
            event_type="PRINTED",
            user_id=account.user_id,
        )
        session.add(added)
    event_id = added.id
    assert event_id is not None

    with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
        row = session.get(TransportNoteEvent, event_id)
        assert row is not None
        row.event_type = "CANCELLED"
    with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
        row = session.get(TransportNoteEvent, event_id)
        assert row is not None
        session.delete(row)
    with Session(engine) as session:
        assert session.get(TransportNoteEvent, event_id).event_type == "PRINTED"  # type: ignore[union-attr]
