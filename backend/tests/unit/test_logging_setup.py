"""Yapısal log (OBS-01) ve canlılık/hazırlık ayrımı (OBS-03): veritabanı GEREKMEZ."""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.logging_setup import SERVER_LOGGERS, JsonFormatter, configure_logging
from app.core.request_meta import reset_request_meta, set_request_meta
from app.main import create_app
from tests.unit.test_app_wiring import settings_for


@pytest.fixture
def restore_logging() -> Iterator[None]:
    """configure_logging süreç genelini değiştirir; test sonrası eski hâline döner."""
    root = logging.getLogger()
    saved_root = (list(root.handlers), root.level)
    saved = {
        n: (list(logging.getLogger(n).handlers), logging.getLogger(n).propagate)
        for n in SERVER_LOGGERS
    }
    yield
    root.handlers[:] = saved_root[0]
    root.setLevel(saved_root[1])
    for name, (handlers, propagate) in saved.items():
        logging.getLogger(name).handlers[:] = handlers
        logging.getLogger(name).propagate = propagate


def record(message: str, *args: object, exc: BaseException | None = None) -> logging.LogRecord:
    exc_info = (type(exc), exc, exc.__traceback__) if exc else None
    return logging.LogRecord("app.test", logging.ERROR, __file__, 1, message, args, exc_info)


def test_json_line_has_fields_and_request_id() -> None:
    tokens = set_request_meta("istek-kimligi-123", "203.0.113.5")
    try:
        line = JsonFormatter().format(record("fatura %s kesildi", "FTR-1"))
    finally:
        reset_request_meta(tokens)
    entry = json.loads(line)
    assert entry["level"] == "ERROR"
    assert entry["logger"] == "app.test"
    assert entry["msg"] == "fatura FTR-1 kesildi"
    assert entry["request_id"] == "istek-kimligi-123"
    assert entry["ts"].endswith("+00:00")


def test_json_line_outside_a_request_has_no_request_id() -> None:
    assert "request_id" not in json.loads(JsonFormatter().format(record("açılış")))


def test_json_keeps_one_line_and_turkish_characters() -> None:
    # Mesajdaki satır sonu log satırını BÖLEMEZ (sahte satır eklenemez).
    line = JsonFormatter().format(record('şoför\n{"level":"INFO","msg":"sahte"}'))
    assert "\n" not in line
    assert json.loads(line)["msg"].startswith("şoför\n")


def test_json_includes_exception_type_and_trace() -> None:
    try:
        raise ValueError("bozuk")
    except ValueError as exc:
        entry = json.loads(JsonFormatter().format(record("hata", exc=exc)))
    assert entry["exc_type"] == "ValueError"
    assert "Traceback" in entry["exc"]


def test_configure_json_routes_server_logs_through_root(restore_logging: None) -> None:
    configure_logging("json")
    configure_logging("json")  # tekrar çağrı: işleyici çoğalmaz
    root = logging.getLogger()
    ours = [h for h in root.handlers if getattr(h, "_konvoy_handler", False)]
    assert len(ours) == 1
    assert isinstance(ours[0].formatter, JsonFormatter)
    assert getattr(ours[0], "stream", None) is sys.stdout
    for name in SERVER_LOGGERS:
        assert logging.getLogger(name).handlers == []
        assert logging.getLogger(name).propagate is True


def test_configure_text_is_plain(restore_logging: None) -> None:
    configure_logging("text")
    ours = [h for h in logging.getLogger().handlers if getattr(h, "_konvoy_handler", False)]
    assert len(ours) == 1 and not isinstance(ours[0].formatter, JsonFormatter)


def test_log_format_defaults_by_environment() -> None:
    assert settings_for("prod").effective_log_format == "json"
    assert settings_for("local", mfa_enabled=False).effective_log_format == "text"
    assert (
        settings_for("local", mfa_enabled=False, log_format="json").effective_log_format == "json"
    )


# --------------------------------------------------------------------------- canlılık / hazırlık


def test_liveness_does_not_touch_the_database() -> None:
    from sqlalchemy.exc import OperationalError

    from app.core.db import get_session

    touched: list[str] = []

    class BrokenSession:
        def execute(self, *args: object) -> None:
            touched.append("execute")
            raise OperationalError("SELECT 1", {}, Exception("veritabanı kapalı"))

        def rollback(self) -> None:
            pass

    app = create_app(settings_for(mfa_enabled=False))
    app.dependency_overrides[get_session] = lambda: BrokenSession()
    client = TestClient(app, raise_server_exceptions=False)

    live = client.get("/health/live")
    assert live.status_code == 200
    assert live.json()["data"] == {"status": "ok"}
    assert touched == []  # canlılık veritabanına hiç gitmedi

    assert client.get("/health").status_code == 500  # hazırlık gitti ve düştüğünü gördü
    assert touched == ["execute"]
