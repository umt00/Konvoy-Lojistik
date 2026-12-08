"""İrsaliye değişmezliği: DB trigger'ının her `ss_*` kolonunu koruduğunu KANITLAR (D18, AT-06).

Neden? `TR_transport_notes_immutable` yalnızca saydığı kolonları korur. Yeni bir `ss_*` kolonu
eklenip trigger güncellenmezse o kolon sessizce DEĞİŞTİRİLEBİLİR kalır ve basılmış belge
sonradan değişebilir (hukuki sorun). İki ayrı savunma:

  1. YAPISAL: INFORMATION_SCHEMA'daki her `ss_*` kolonu trigger tanımında geçmeli.
  2. DAVRANIŞSAL: her kolon için gerçek bir UPDATE denenir; THROW 50010 beklenir.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from tests.integration.conftest import Account
from tests.integration.sql_helpers import scalar, seed_full_chain

TRIGGER = "dbo.TR_transport_notes_immutable"

# Trigger'ın korumasını `ss_*` dışında da kapsaması gereken kolonlar (BR-NOTE-07).
OTHER_PROTECTED = (
    "series_code",
    "sequence_number",
    "document_number",
    "issue_date",
    "daily_sequence",
    "job_id",
    "series_id",
)

# Alanın kendi CHECK'ine uyan, ESKİ değerden FARKLI test değerleri.
SPECIAL_VALUES: dict[str, object] = {
    "ss_unit": "KG",  # CHECK: TON/KG/PIECE/PALLET/M3 ('TON' ile kuruldu)
    "ss_quantity": Decimal("99"),  # CHECK > 0
}


def _ss_columns(engine: Engine) -> list[tuple[str, str]]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = 'transport_notes' "
                "AND COLUMN_NAME LIKE 'ss[_]%' ORDER BY ORDINAL_POSITION"
            )
        ).all()
    return [(str(name), str(kind)) for name, kind in rows]


def _different_value(column: str, data_type: str) -> object:
    if column in SPECIAL_VALUES:
        return SPECIAL_VALUES[column]
    if data_type == "date":
        return "2001-01-01"
    if data_type in ("decimal", "numeric", "int", "bigint"):
        return 12345
    return "ZZ-DEGISTI"  # nvarchar: tüm `ss_*` metin kolonlarına sığar


def _unprotected_columns(connection: Connection) -> list[str]:
    """Trigger tanımında `i.<kolon>` ve `d.<kolon>` olarak GEÇMEYEN korunması gereken kolonlar."""
    definition = str(
        connection.execute(text(f"SELECT OBJECT_DEFINITION(OBJECT_ID('{TRIGGER}'))")).scalar_one()
    )
    names = (
        connection.execute(
            text(
                "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = 'transport_notes' "
                "AND COLUMN_NAME LIKE 'ss[_]%'"
            )
        )
        .scalars()
        .all()
    )
    return [
        column
        for column in [*names, *OTHER_PROTECTED]
        if f"i.{column}" not in definition or f"d.{column}" not in definition
    ]


def test_every_ss_column_is_listed_in_the_trigger_definition(engine: Engine) -> None:
    """YAPISAL: kolon adı trigger metninde hem `i.` hem `d.` önekiyle geçmeli."""
    with engine.connect() as connection:
        missing = _unprotected_columns(connection)
    assert not missing, (
        f"Trigger şu kolonları KORUMUYOR (değiştirilebilir!): {missing}. "
        "Yeni bir `ss_*` kolonu eklediyseniz TR_transport_notes_immutable'ı yeni migration'da "
        "CREATE OR ALTER ile güncelleyin."
    )


def test_structural_check_catches_a_column_missing_from_the_trigger(engine: Engine) -> None:
    """ÖZ-KONTROL: trigger'a eklenmemiş yeni bir `ss_*` kolonu gerçekten yakalanıyor mu?

    DDL, SQL Server'da transaction içinde geri alınabilir; kolon eklenir, kontrol çalışır,
    sonra HER ŞEY geri alınır (kalıcı şema değişikliği yok).
    """
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(
                text("ALTER TABLE dbo.transport_notes ADD ss_zz_probe NVARCHAR(10) NULL")
            )
            assert _unprotected_columns(connection) == ["ss_zz_probe"]
        finally:
            transaction.rollback()
    with engine.connect() as connection:
        assert "ss_zz_probe" not in {name for name, _ in _ss_columns(engine)}


def test_ss_column_set_is_the_expected_one(engine: Engine) -> None:
    """Kolon sayısı sessizce değişirse (silinen/eklenen) haberimiz olsun: 18 (001) + 12 (013)."""
    assert len(_ss_columns(engine)) == 30, [name for name, _ in _ss_columns(engine)]


def test_updating_any_protected_column_is_rejected(
    engine: Engine, create_account: Callable[..., Account]
) -> None:
    """DAVRANIŞSAL: her `ss_*` kolonu için ham UPDATE -> THROW 50010 (NULL'dan değere de)."""
    account = create_account(role="ADMIN")
    with engine.begin() as connection:
        ids = seed_full_chain(connection, account.tenant_id, account.user_id)

    survivors: list[str] = []
    for column, data_type in _ss_columns(engine):
        before = scalar(
            engine, f"SELECT {column} FROM dbo.transport_notes WHERE id = :i", i=ids["note"]
        )
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(f"UPDATE dbo.transport_notes SET {column} = :v WHERE id = :i"),
                    {"v": _different_value(column, data_type), "i": ids["note"]},
                )
            survivors.append(column)  # hata fırlamadı: kolon KORUNMUYOR
        except DBAPIError as exc:
            assert "50010" in str(exc.orig), f"{column}: beklenmeyen hata {exc.orig}"
            after = scalar(
                engine, f"SELECT {column} FROM dbo.transport_notes WHERE id = :i", i=ids["note"]
            )
            assert after == before, f"{column}: reddedilen UPDATE geri alınmadı"

    assert not survivors, f"Şu `ss_*` kolonları UPDATE ile değiştirilebildi: {survivors}"


def test_state_columns_remain_updatable(
    engine: Engine, create_account: Callable[..., Account]
) -> None:
    """Pozitif kontrol: baskı sayacı ve iptal alanları DEĞİŞEBİLİR olmalı (BR-PRINT-02/09)."""
    account = create_account(role="ADMIN")
    with engine.begin() as connection:
        ids = seed_full_chain(connection, account.tenant_id, account.user_id)

    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE dbo.transport_notes SET print_count = print_count + 1, "
                "last_printed_at = SYSUTCDATETIME(), last_printed_by = :u WHERE id = :i"
            ),
            {"u": account.user_id, "i": ids["note"]},
        )
    assert (
        scalar(engine, "SELECT print_count FROM dbo.transport_notes WHERE id = :i", i=ids["note"])
        == 1
    )


@pytest.mark.parametrize(
    "column", ("series_code", "sequence_number", "document_number", "issue_date", "daily_sequence")
)
def test_numbering_and_identity_columns_are_protected(
    engine: Engine, create_account: Callable[..., Account], column: str
) -> None:
    """BR-NOTE-07/08: numara, seri, tarih ve sefer bağı hiçbir yoldan değişmez."""
    account = create_account(role="ADMIN")
    with engine.begin() as connection:
        ids = seed_full_chain(connection, account.tenant_id, account.user_id)

    # job_id / series_id burada denenmez: FK'ları trigger'dan ÖNCE devreye girer. Onların
    # korunduğu yapısal testle (trigger metninde geçiyor mu) doğrulanır.
    new_value: dict[str, object] = {
        "series_code": "Z",
        "sequence_number": 999,
        "document_number": "Z-000999",
        "issue_date": "2001-01-01",
        "daily_sequence": 999,
    }
    with pytest.raises(DBAPIError) as caught, engine.begin() as connection:
        connection.execute(
            text(f"UPDATE dbo.transport_notes SET {column} = :v WHERE id = :i"),
            {"v": new_value[column], "i": ids["note"]},
        )
    # series_code (migration 021'den beri) koçanla bileşik FK'ye bağlı: FK trigger'dan ÖNCE
    # reddeder. Trigger koruması yapısal testle (trigger metninde geçiyor mu) ayrıca doğrulanır.
    expected = "FK_transport_notes_series_code" if column == "series_code" else "50010"
    assert expected in str(caught.value.orig)
