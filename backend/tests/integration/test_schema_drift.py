"""ORM modelleri ile gerçek veritabanı şeması aynı mı? (OQ-15, "şema kayması" testi)

ADR-08: şemanın tek kaynağı `database/migrations`; ORM modelleri ona ELLE eşlenir. Biri
migration'ı değiştirip modeli (ya da tersini) unutursa sessizce kayma olur. Bu test, her model
tablosunu SQL Server'ın `INFORMATION_SCHEMA` görünümüyle karşılaştırıp bunu yakalar.

Yeni model eklendiğinde `Base.metadata` içinde olduğu için otomatik kapsama girer.
"""

from __future__ import annotations

import pytest
from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    Date,
    Engine,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    Unicode,
    text,
)
from sqlalchemy.dialects.mssql import DATETIME2, ROWVERSION, TINYINT
from sqlalchemy.sql.type_api import TypeEngine

import app.models  # noqa: F401  (modellerin Base.metadata'ya kaydolması için)
from app.models.base import Base

COLUMNS_SQL = text(
    """
    SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE, CHARACTER_MAXIMUM_LENGTH,
           NUMERIC_PRECISION, NUMERIC_SCALE, DATETIME_PRECISION
      FROM INFORMATION_SCHEMA.COLUMNS
     WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = :table
    """
)


def describe(column_type: TypeEngine[object]) -> dict[str, object]:
    """ORM kolon tipini, veritabanında beklenen özelliklere çevirir."""
    if isinstance(column_type, BigInteger):
        return {"DATA_TYPE": "bigint"}
    if isinstance(column_type, TINYINT):  # Integer'ın alt sınıfı: ondan ÖNCE kontrol edilmeli
        return {"DATA_TYPE": "tinyint"}
    if isinstance(column_type, SmallInteger):  # Integer'ın alt sınıfı (ilçe kodu, 024)
        return {"DATA_TYPE": "smallint"}
    if isinstance(column_type, Integer):  # BigInteger yukarıda ayrıca ele alındı
        return {"DATA_TYPE": "int"}
    if isinstance(column_type, Boolean):
        return {"DATA_TYPE": "bit"}
    if isinstance(column_type, CHAR):
        return {"DATA_TYPE": "char", "CHARACTER_MAXIMUM_LENGTH": column_type.length}
    if isinstance(column_type, Unicode):
        # NVARCHAR(MAX): SQL Server uzunluğu -1 bildirir; ORM'de uzunluk verilmez.
        length = -1 if column_type.length is None else column_type.length
        return {"DATA_TYPE": "nvarchar", "CHARACTER_MAXIMUM_LENGTH": length}
    if isinstance(column_type, Numeric):
        return {
            "DATA_TYPE": "decimal",
            "NUMERIC_PRECISION": column_type.precision,
            "NUMERIC_SCALE": column_type.scale,
        }
    if isinstance(column_type, DATETIME2):
        return {"DATA_TYPE": "datetime2", "DATETIME_PRECISION": column_type.precision}
    if isinstance(column_type, LargeBinary):  # tenants.logo_data: VARBINARY(MAX) -> uzunluk -1
        return {"DATA_TYPE": "varbinary", "CHARACTER_MAXIMUM_LENGTH": -1}
    if isinstance(column_type, Date):  # iş tarihleri: issue_date, invoice_date, expense_date...
        return {"DATA_TYPE": "date"}
    if isinstance(column_type, ROWVERSION):  # transport_jobs.row_version; INFORMATION_SCHEMA'da
        return {"DATA_TYPE": "timestamp"}  # 'rowversion' değil 'timestamp' olarak görünür
    raise AssertionError(f"Bu tip için eşleme yok: {column_type!r} (teste ekleyin)")


@pytest.mark.parametrize("table_name", sorted(Base.metadata.tables))
def test_model_matches_database(engine: Engine, table_name: str) -> None:
    table = Base.metadata.tables[table_name]
    with engine.connect() as connection:
        rows = connection.execute(COLUMNS_SQL, {"table": table_name}).mappings().all()
    database = {row["COLUMN_NAME"]: row for row in rows}

    assert set(database) == {c.name for c in table.columns}, "kolon adları uyuşmuyor"
    for column in table.columns:
        actual = database[column.name]
        assert (actual["IS_NULLABLE"] == "YES") == column.nullable, f"{column.name}: null durumu"
        for key, expected in describe(column.type).items():
            assert actual[key] == expected, f"{column.name}: {key} {actual[key]!r} != {expected!r}"


def test_describe_knows_date_and_rowversion() -> None:
    """Sonraki modeller `Date` ve `ROWVERSION` kullanır; eşleme eksikse test patlar."""
    assert describe(Date()) == {"DATA_TYPE": "date"}
    assert describe(ROWVERSION()) == {"DATA_TYPE": "timestamp"}


def test_database_reports_date_and_rowversion_as_expected(engine: Engine) -> None:
    """Yukarıdaki eşlemenin GERÇEK SQL Server çıktısıyla uyuştuğunu kanıtlar (tahmin değil)."""
    sql = text(
        "SELECT DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
        "WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = :t AND COLUMN_NAME = :c"
    )
    with engine.connect() as connection:
        rowversion = connection.execute(
            sql, {"t": "transport_jobs", "c": "row_version"}
        ).scalar_one()
        date_type = connection.execute(
            sql, {"t": "transport_notes", "c": "issue_date"}
        ).scalar_one()
    assert rowversion == describe(ROWVERSION())["DATA_TYPE"]
    assert date_type == describe(Date())["DATA_TYPE"]
