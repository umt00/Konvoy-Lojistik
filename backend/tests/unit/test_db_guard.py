"""tests/db_guard.py birim testleri: ortak veriyi korur."""

from __future__ import annotations

import pytest

from tests.db_guard import unsafe_test_database

DRIVER = "driver=ODBC+Driver+18+for+SQL+Server"


@pytest.mark.parametrize(
    "url",
    [
        f"mssql+pyodbc://sa:x@localhost:1433/ftl?{DRIVER}",  # kendi bilgisayarın: serbest
        f"mssql+pyodbc://sa:x@127.0.0.1:1433/ftl?{DRIVER}",
        f"mssql+pyodbc://sa:x@db:1433/ftl_test?{DRIVER}",  # ortak sunucu ama test veritabanı
        f"mssql+pyodbc://sa:x@10.1.2.3:1433/FTL_TEST?{DRIVER}",  # büyük/küçük harf fark etmez
    ],
)
def test_safe_targets_are_allowed(url: str) -> None:
    assert unsafe_test_database(url) is None


@pytest.mark.parametrize(
    "url",
    [
        f"mssql+pyodbc://sa:x@10.1.2.3:1433/ftl?{DRIVER}",
        f"mssql+pyodbc://sa:x@db:1433/ftl?{DRIVER}",
        f"mssql+pyodbc://sa:x@sunucu.ornek.com:1433/ftl_prod?{DRIVER}",
        f"mssql+pyodbc://sa:x@10.1.2.3:1433/test_ftl?{DRIVER}",  # "test" ile BAŞLAMAK yetmez
    ],
)
def test_shared_server_requires_a_test_database(url: str) -> None:
    message = unsafe_test_database(url)
    assert message is not None
    assert "_test" in message
    assert "sa:x" not in message  # parola mesaja sızmaz
