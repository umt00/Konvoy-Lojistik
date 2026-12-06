"""Log sanitizasyonu (OBS-02, PRIV-03): beklenmeyen veritabanı hatası log'a kişisel veri taşımaz.

SQL Server bazı hatalarda kullanıcının değerini mesaja geri yazar. Bizim log kaydımız yalnızca
teşhis bilgisini (tür, SQLSTATE, hata no, kısıt) yazar; Starlette'in yeniden fırlattığı istisnanın
sunucu (uvicorn) kopyası filtrede düşer.
"""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError

from app.main import create_app
from tests.unit.test_app_wiring import settings_for

SECRET = "ayse.yilmaz@firma.com.tr"


class FakeDriverError(Exception):
    """pyodbc biçimi: args = (SQLSTATE, mesaj)."""


def db_error() -> DBAPIError:
    driver = FakeDriverError(
        "23000",
        f"[23000] Cannot insert duplicate key row in object 'dbo.users' with unique index "
        f"'UX_users_email'. The duplicate key value is ({SECRET}). (2601) (SQLExecDirectW)",
    )
    return DBAPIError("INSERT INTO users ...", {"email": SECRET}, driver)


def boom_client(exc: BaseException) -> TestClient:
    app = create_app(settings_for(mfa_enabled=False))

    @app.get("/boom")
    def boom() -> None:
        raise exc

    return TestClient(app, raise_server_exceptions=False)


def test_db_error_log_has_diagnostics_but_no_personal_data(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.ERROR):
        response = boom_client(db_error()).get("/boom")

    assert response.status_code == 500
    assert SECRET not in caplog.text
    assert "sqlstate=23000" in caplog.text
    assert "native=2601" in caplog.text
    assert "constraint=UX_users_email" in caplog.text
    # 500 yanıtını Starlette ara katmanların DIŞINDA üretir: kimlik başlıkta değil, gövdede.
    assert response.json()["meta"]["request_id"] in caplog.text
    assert "test_log_safety.py" in caplog.text  # nerede olduğu (dosya:satır) kalır


def test_db_error_wrapped_in_another_error_is_still_sanitized(
    caplog: pytest.LogCaptureFixture,
) -> None:
    try:
        try:
            raise db_error()
        except DBAPIError as inner:
            raise RuntimeError(f"kayıt yazılamadı: {inner}") from inner
    except RuntimeError as wrapped:
        outer = wrapped

    with caplog.at_level(logging.ERROR):
        boom_client(outer).get("/boom")
    assert SECRET not in caplog.text
    assert "native=2601" in caplog.text


def test_server_copy_of_handled_error_is_dropped(caplog: pytest.LogCaptureFixture) -> None:
    exc = db_error()
    boom_client(exc).get("/boom")  # yakalayıcı loglar ve işaretler

    with caplog.at_level(logging.ERROR, logger="uvicorn.error"):
        # Starlette yeniden fırlatınca uvicorn tam olarak bunu yapar:
        logging.getLogger("uvicorn.error").error("Exception in ASGI application", exc_info=exc)
    assert SECRET not in caplog.text
    assert "Exception in ASGI application" not in caplog.text


def test_server_errors_we_did_not_handle_are_still_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    create_app(settings_for(mfa_enabled=False))  # filtre kurulu
    with caplog.at_level(logging.ERROR, logger="uvicorn.error"):
        logging.getLogger("uvicorn.error").error("başlatma hatası", exc_info=OSError("port dolu"))
    assert "başlatma hatası" in caplog.text


def test_non_database_errors_keep_full_traceback(caplog: pytest.LogCaptureFixture) -> None:
    # Kontrol grubu: veritabanı dışı hata teşhis için mesajı ve izi ile loglanır.
    with caplog.at_level(logging.ERROR):
        boom_client(ValueError("beklenmedik durum 42")).get("/boom")
    assert "beklenmedik durum 42" in caplog.text
    assert "Traceback" in caplog.text


def test_filter_is_installed_once() -> None:
    create_app(settings_for(mfa_enabled=False))
    create_app(settings_for(mfa_enabled=False))
    from app.core.errors import AlreadyLoggedFilter

    filters = logging.getLogger("uvicorn.error").filters
    assert sum(isinstance(f, AlreadyLoggedFilter) for f in filters) == 1
