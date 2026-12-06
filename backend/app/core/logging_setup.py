"""Log yapılandırması (yönerge OBS-01): canlıda her satır tek satırlık JSON.

Neden JSON? Log toplayıcı (ör. Loki, CloudWatch, `docker logs | jq`) alanlara göre arar:
"request_id=X olan bütün satırlar", "level=ERROR olanlar". Düz metin bunu kırılgan yapar.

Her satır şunları taşır: zaman (UTC, ISO 8601), seviye, kaynak (logger), mesaj ve o anki isteğin
`request_id`'si (ara katman ContextVar'a koyar; istek dışındaki satırlarda yoktur). Hata varsa
istisnanın türü ve izi eklenir. Uvicorn'un kendi log'ları (erişim, hata) da aynı biçime girer.

Gizlilik: bu biçimlendirici yalnızca BİÇİMLENDİRİR; hangi bilginin yazılacağına log çağrısı karar
verir. Veritabanı hataları zaten güvenli özetle yazılır (core/errors.log_unhandled).
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Literal

from app.core.request_meta import current_request_id

LogFormat = Literal["text", "json"]
# Uvicorn kendi log'larını bu adlarla yazar; JSON'da hepsi kök üzerinden tek biçime akar.
SERVER_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")
_HANDLER_MARK = "_konvoy_handler"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        request_id = current_request_id()
        if request_id:
            entry["request_id"] = request_id
        if record.exc_info and record.exc_info[0] is not None:
            entry["exc_type"] = record.exc_info[0].__name__
            entry["exc"] = self.formatException(record.exc_info)
        # ensure_ascii=False: Türkçe karakterler okunur kalır; json.dumps satır sonunu \n'e kaçırır,
        # yani mesajdaki satır sonu ile log satırı bölünemez (log injection).
        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging(log_format: LogFormat, level: int = logging.INFO) -> None:
    """Kök logger'a tek bir stdout işleyicisi kurar. Tekrar çağrılması güvenlidir."""
    root = logging.getLogger()
    for handler in [h for h in root.handlers if getattr(h, _HANDLER_MARK, False)]:
        root.removeHandler(handler)

    handler = logging.StreamHandler(sys.stdout)
    setattr(handler, _HANDLER_MARK, True)
    if log_format == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)
    root.setLevel(level)

    if log_format == "json":
        # Uvicorn'un kendi (düz metin) işleyicileri kaldırılır; satırlar kök üzerinden JSON çıkar.
        for name in SERVER_LOGGERS:
            server_logger = logging.getLogger(name)
            server_logger.handlers.clear()
            server_logger.propagate = True
