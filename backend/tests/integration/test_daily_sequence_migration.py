"""Migration 016: MEVCUT irsaliyesi olan bir veritabanında "Sıra" geriye dönük doğru numaralanır.

Gerçek müşteri verisi olan bir veritabanına 016 uygulanınca hiçbir belge sırasız kalmamalı. Bu test
015 şemasına bilerek karışık sırada eski irsaliyeler yazar, 016'yı uygular ve doğrular:
  * Sıra, şirket + gün başına düzenlenme zamanına (issued_at, sonra id) göre 1'den verilir,
  * iptal edilenler de sayılır, şirketler birbirinden bağımsızdır,
  * sayaç tablosu bir sonraki numarayı gösterir (yeni belge çakışmaz),
  * kolon artık NOT NULL ve değiştirilemez (trigger güncellendi).
"""

from __future__ import annotations

from collections.abc import Iterator

import pyodbc
import pytest
from sqlalchemy.engine import make_url

from app.core.config import Settings
from scripts import migrate

SS = (
    "ss_carrier_title, ss_carrier_tax_office, ss_carrier_tax_number, ss_carrier_address, "
    "ss_shipper_title, ss_shipper_address, ss_receiver_title, ss_receiver_address, ss_origin, "
    "ss_destination, ss_vehicle_plate, ss_driver_name, ss_cargo_description, ss_quantity, ss_unit"
)
SS_VALUES = (
    "'T', 'VD', '1234567890', 'A', 'G', 'A', 'R', 'A', 'Y', 'T', '34ABC123', 'Ş', 'Ç', 18, 'TON'"
)


@pytest.fixture(scope="module")
def migrated(settings: Settings) -> Iterator[pyodbc.Connection]:
    url = make_url(settings.database_url.get_secret_value())
    name = f"{url.database}_mig16"
    cfg = migrate.settings_from_url(
        url.set(database=name).render_as_string(hide_password=False), {}
    )
    try:
        migrate.ensure_database(cfg)
    except pyodbc.Error as exc:
        pytest.skip(f"SQL Server'a ulaşılamadı: {type(exc).__name__}")
    conn = pyodbc.connect(cfg.connection_string(name), autocommit=False)
    try:
        conn.cursor().execute(migrate.CREATE_MIGRATIONS_TABLE)
        conn.commit()
        for migration in migrate.discover_migrations():
            if migration.version <= 15:
                migrate.apply(conn, migration)
        yield conn
    finally:
        conn.close()
        with pyodbc.connect(cfg.connection_string("master"), autocommit=True) as master:
            master.cursor().execute(
                f"IF DB_ID(N'{name}') IS NOT NULL BEGIN "
                f"ALTER DATABASE [{name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{name}]; END"
            )


def scalar(cursor: pyodbc.Cursor, sql: str) -> int:
    return int(cursor.execute(sql).fetchone()[0])


def make_tenant(cursor: pyodbc.Cursor, code: str) -> dict[str, int]:
    tid = scalar(
        cursor,
        "INSERT INTO dbo.tenants (code, title, tax_office, tax_number, address) "
        f"OUTPUT inserted.id VALUES ('{code}', 'T', 'VD', '1234567890', 'A')",
    )
    uid = scalar(
        cursor,
        "INSERT INTO dbo.users (tenant_id, email, password_hash, full_name, role) "
        f"OUTPUT inserted.id VALUES ({tid}, '{code}@x.test', 'x', 'U', 'ADMIN')",
    )
    sid = scalar(
        cursor,
        "INSERT INTO dbo.note_series (tenant_id, series_code, start_number, end_number, "
        f"next_number, number_width) OUTPUT inserted.id VALUES ({tid}, 'A', 1, 100, 1, 6)",
    )
    return {"t": tid, "u": uid, "s": sid}


def make_note(
    cursor: pyodbc.Cursor, ids: dict[str, int], seq: int, day: str, issued_at: str, status: str
) -> int:
    t, u, s = ids["t"], ids["u"], ids["s"]
    job = scalar(
        cursor,
        "INSERT INTO dbo.transport_jobs (tenant_id, job_number, price_type) OUTPUT inserted.id "
        f"VALUES ({t}, 'S-{t}-{seq}-{day}', 'PER_UNIT')",
    )
    cancel = ", cancel_reason_code, cancelled_at, cancelled_by" if status == "CANCELLED" else ""
    cancel_values = f", 'SPOILED_FORM', SYSUTCDATETIME(), {u}" if status == "CANCELLED" else ""
    return scalar(
        cursor,
        "INSERT INTO dbo.transport_notes (tenant_id, job_id, series_id, series_code, "
        "sequence_number, document_number, status, issue_date, issued_at, issued_by, "
        f"template_version, {SS}{cancel}) OUTPUT inserted.id VALUES ({t}, {job}, {s}, 'A', {seq}, "
        f"'A-{seq:06d}', '{status}', '{day}', '{issued_at}', {u}, 'matbu-v1', "
        f"{SS_VALUES}{cancel_values})",
    )


@pytest.fixture(scope="module")
def numbered(migrated: pyodbc.Connection) -> dict[str, dict[str, int]]:
    """015 şemasına karışık sırada eski irsaliyeler yazar, sonra 016'yı uygular.

    Her iki test de bunu kullanır: testler rastgele sırada çalışsa da 016 uygulanmış olur."""
    cursor = migrated.cursor()
    a, b = make_tenant(cursor, "MA"), make_tenant(cursor, "MB")
    # Şirket A, 10 Kasım: id sırası ile düzenlenme saati KARIŞIK, biri iptal.
    n1 = make_note(cursor, a, 1, "2026-11-10", "2026-11-10 10:00:00", "ISSUED")
    n2 = make_note(cursor, a, 2, "2026-11-10", "2026-11-10 09:00:00", "ISSUED")
    n3 = make_note(cursor, a, 3, "2026-11-10", "2026-11-10 11:00:00", "CANCELLED")
    n4 = make_note(
        cursor, a, 4, "2026-11-10", "2026-11-10 11:00:00", "ISSUED"
    )  # aynı saat: id sırası
    n5 = make_note(cursor, a, 5, "2026-11-11", "2026-11-11 08:00:00", "ISSUED")  # başka gün
    m1 = make_note(cursor, b, 1, "2026-11-10", "2026-11-10 12:00:00", "ISSUED")  # başka şirket
    migrated.commit()

    migrate.apply(
        migrated, next(m for m in migrate.discover_migrations() if m.version == 16)
    )  # 016 mevcut veriyle
    notes = {"n1": n1, "n2": n2, "n3": n3, "n4": n4, "n5": n5, "m1": m1}
    return {"a": a, "b": b, "notes": notes}


def test_existing_notes_are_numbered_by_issue_time_per_company_and_day(
    migrated: pyodbc.Connection, numbered: dict[str, dict[str, int]]
) -> None:
    cursor = migrated.cursor()
    a, b = numbered["a"], numbered["b"]
    n1, n2, n3, n4, n5, m1 = (numbered["notes"][k] for k in ("n1", "n2", "n3", "n4", "n5", "m1"))
    seq = {
        nid: scalar(cursor, f"SELECT daily_sequence FROM dbo.transport_notes WHERE id = {nid}")
        for nid in (n1, n2, n3, n4, n5, m1)
    }
    assert seq == {n2: 1, n1: 2, n3: 3, n4: 4, n5: 1, m1: 1}
    nxt = {
        (r[0], str(r[1])): r[2]
        for r in cursor.execute(
            "SELECT tenant_id, issue_date, next_value FROM dbo.note_daily_counters"
        )
    }
    assert nxt == {
        (a["t"], "2026-11-10"): 5,
        (a["t"], "2026-11-11"): 2,
        (b["t"], "2026-11-10"): 2,
    }


def test_after_migration_the_column_is_required_unique_and_protected(
    migrated: pyodbc.Connection, numbered: dict[str, dict[str, int]]
) -> None:
    cursor = migrated.cursor()
    nullable = cursor.execute(
        "SELECT IS_NULLABLE FROM INFORMATION_SCHEMA.COLUMNS "
        "WHERE TABLE_NAME = 'transport_notes' AND COLUMN_NAME = 'daily_sequence'"
    ).fetchone()[0]
    assert nullable == "NO"
    note = scalar(cursor, "SELECT TOP 1 id FROM dbo.transport_notes ORDER BY id")
    with pytest.raises(pyodbc.Error, match="50010"):
        cursor.execute(f"UPDATE dbo.transport_notes SET daily_sequence = 99 WHERE id = {note}")
    migrated.rollback()
    with pytest.raises(pyodbc.Error):  # aynı (şirket, gün, sıra) ikinci belgede olamaz
        cursor.execute(
            "UPDATE dbo.transport_notes SET daily_sequence = 1 WHERE issue_date = '2026-11-10' "
            "AND tenant_id = (SELECT TOP 1 tenant_id FROM dbo.transport_notes ORDER BY id)"
        )
    migrated.rollback()
