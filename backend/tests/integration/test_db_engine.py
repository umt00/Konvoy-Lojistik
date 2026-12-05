"""Veritabanı bağlantı havuzu ayarları (DB-04, OBS-02): gerçek SQL Server.

* Takılan sorgu süre dolunca iptal edilir; bağlantı havuzu kullanılabilir kalır.
* SQL hatası metnine sorgu parametreleri (kişisel veri) yazılmaz.
* Ulaşılamayan sunucuda bağlantı denemesi sınırlı sürede vazgeçer.
"""

from __future__ import annotations

import time

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from app.core.config import Settings
from app.core.db import build_engine
from app.core.db_errors import describe_db_error

SECRET_VALUE = "gizli-vergi-no-1234567890"


def engine_with(settings: Settings, **overrides: object) -> Engine:
    return build_engine(settings.model_copy(update=overrides))


def test_app_engine_uses_hardened_options(engine: Engine, settings: Settings) -> None:
    assert engine.hide_parameters is True
    with engine.connect() as connection:
        raw = connection.connection.driver_connection
        assert raw is not None
        assert raw.timeout == settings.db_query_timeout_seconds


def test_slow_query_is_cancelled_and_pool_recovers(engine: Engine, settings: Settings) -> None:
    del engine  # ayarların ve sunucunun hazır olduğunu garanti eder
    fast = engine_with(settings, db_query_timeout_seconds=1)
    try:
        started = time.monotonic()
        with pytest.raises(DBAPIError), fast.connect() as connection:
            connection.execute(text("WAITFOR DELAY '00:00:05'"))
        assert time.monotonic() - started < 4, "sorgu süre dolunca iptal edilmedi"

        with fast.connect() as connection:  # havuz bozulmadı
            assert connection.execute(text("SELECT 1")).scalar_one() == 1
    finally:
        fast.dispose()


def test_sql_error_parameters_hidden_and_log_summary_is_clean(engine: Engine) -> None:
    with pytest.raises(DBAPIError) as caught, engine.connect() as connection:
        connection.execute(text("SELECT CAST(:v AS INT)"), {"v": SECRET_VALUE})
    message = str(caught.value)
    # SQLAlchemy parametre listesini yazmaz...
    assert "[SQL parameters hidden due to hide_parameters=True]" in message
    # ...ama SQL Server değeri KENDİ mesajına geri koyar ("... 'değer' to data type int").
    # Bu yüzden log'a ham mesaj değil, güvenli özet yazılır (core/errors.log_unhandled).
    assert SECRET_VALUE in message
    summary = describe_db_error(caught.value)
    assert SECRET_VALUE not in summary
    assert "sqlstate=22018" in summary and "native=245" in summary


def test_unreachable_server_gives_up_quickly(engine: Engine, settings: Settings) -> None:
    del engine
    # 192.0.2.0/24 (TEST-NET-1) yönlendirilmez: bağlantı asla kurulamaz.
    url = make_url(settings.database_url.get_secret_value()).set(host="192.0.2.1", port=1433)
    dead = engine_with(
        settings,
        database_url=SecretStr(url.render_as_string(hide_password=False)),
        db_connect_timeout_seconds=2,
    )
    try:
        started = time.monotonic()
        with pytest.raises(DBAPIError), dead.connect():
            pass
        assert time.monotonic() - started < 10, "bağlantı zaman aşımı uygulanmadı"
    finally:
        dead.dispose()
