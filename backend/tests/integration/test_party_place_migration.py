"""Migration 025: firmaların serbest yazılmış şehri, il listesine GÜVENLE taşınır.

Gerçek veride şehir farklı yazılmış olabilir ("istanbul", " KOCAELI ", "Sanliurfa"). Bu test
024 şemasına eski usul firmalar yazar ve 025'i uygular:
  * eşleşmeyen tek kayıt bile varsa migration DURUR, hiçbir şey değişmez (THROW 50050),
  * kayıt düzeltilince migration geçer; her yazım doğru ile bağlanır, boş şehir boş kalır,
  * `city` kolonu kalkar (bilgi artık yalnızca il/ilçe tablolarından gelir).
"""

from __future__ import annotations

from collections.abc import Iterator

import pyodbc
import pytest
from sqlalchemy.engine import make_url

from app.core.config import Settings
from scripts import migrate

MIGRATION_025 = 25


@pytest.fixture(scope="module")
def database_at_024(settings: Settings) -> Iterator[pyodbc.Connection]:
    url = make_url(settings.database_url.get_secret_value())
    name = f"{url.database}_mig25"
    cfg = migrate.settings_from_url(
        url.set(database=name).render_as_string(hide_password=False), {}
    )
    try:
        migrate.ensure_database(cfg)
    except pyodbc.Error as exc:
        pytest.skip(f"SQL Server'a ulaşılamadı: {type(exc).__name__}")
    conn = pyodbc.connect(cfg.connection_string(name), autocommit=False)
    try:
        cursor = conn.cursor()
        # RLS (018/019) açık: veri yazabilmek için migrate.py gibi sistem kapsamında çalış.
        cursor.execute("EXEC sp_set_session_context N'konvoy_scope', N'system'")
        cursor.execute(migrate.CREATE_MIGRATIONS_TABLE)
        conn.commit()
        for migration in migrate.discover_migrations():
            if migration.version < MIGRATION_025:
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


def _scalar(cursor: pyodbc.Cursor, sql: str) -> int:
    return int(cursor.execute(sql).fetchone()[0])


def _party(cursor: pyodbc.Cursor, tenant_id: int, name: str, city: str | None) -> int:
    row = cursor.execute(
        "INSERT INTO dbo.parties (tenant_id, name, city, is_customer) OUTPUT inserted.id "
        "VALUES (?, ?, ?, 1)",
        tenant_id,
        name,
        city,
    ).fetchone()
    return int(row[0])


def _migration_025() -> migrate.Migration:
    return next(m for m in migrate.discover_migrations() if m.version == MIGRATION_025)


def _has_column(cursor: pyodbc.Cursor, column: str) -> bool:
    return bool(
        _scalar(
            cursor,
            "SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS "
            f"WHERE TABLE_NAME = 'parties' AND COLUMN_NAME = '{column}'",
        )
    )


def test_existing_cities_move_to_the_province_list_or_the_migration_stops(
    database_at_024: pyodbc.Connection,
) -> None:
    conn = database_at_024
    cursor = conn.cursor()
    tenant = _scalar(
        cursor,
        "INSERT INTO dbo.tenants (code, title, tax_office, tax_number, address) "
        "OUTPUT inserted.id VALUES ('M25', N'T', N'VD', '1234567890', N'A')",
    )
    spelled = {
        "küçük harf": ("istanbul", 34),
        "boşluklu, büyük, noktasız I": (" KOCAELI ", 41),
        "Türkçe karaktersiz": ("Sanliurfa", 63),
        "doğru yazım": ("Iğdır", 76),
        "şehir yok": (None, None),
        "boş şehir": ("", None),
    }
    ids = {label: _party(cursor, tenant, label, city) for label, (city, _) in spelled.items()}
    unknown = _party(cursor, tenant, "kısaltma", "Ist")
    conn.commit()

    # 1) Eşleşmeyen kayıt var: migration durur, şema ve veri olduğu gibi kalır.
    with pytest.raises(pyodbc.Error, match="50050"):
        migrate.apply(conn, _migration_025())
    assert _has_column(cursor, "city")
    assert not _has_column(cursor, "province_code")
    assert _scalar(cursor, "SELECT COUNT(*) FROM dbo.schema_migrations WHERE version = 25") == 0

    # 2) Kayıt düzeltilince migration geçer.
    cursor.execute(f"UPDATE dbo.parties SET city = N'İstanbul' WHERE id = {unknown}")
    conn.commit()
    migrate.apply(conn, _migration_025())

    got = {
        label: cursor.execute(
            f"SELECT province_code FROM dbo.parties WHERE id = {party_id}"
        ).fetchone()[0]
        for label, party_id in ids.items()
    }
    assert got == {label: code for label, (_, code) in spelled.items()}
    assert _scalar(cursor, f"SELECT province_code FROM dbo.parties WHERE id = {unknown}") == 34
    assert not _has_column(cursor, "city")
    assert _scalar(cursor, "SELECT COUNT(*) FROM dbo.parties WHERE district_id IS NOT NULL") == 0
