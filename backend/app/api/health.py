"""`GET /health`: uygulama ve veritabanı sağlık kontrolü (kimlik gerektirmez).

Yük dengeleyici / Docker healthcheck / izleme bunu çağırır. Veritabanına ulaşılamıyorsa
`INTERNAL_ERROR` döner (PROJECT_SOURCE §9.3 hata kodları sabittir). Ayrıntı (sürüm,
bağlantı bilgisi, hata metni) bilerek verilmez.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.deps import SessionDep
from app.core.envelope import Envelope, ok
from app.core.errors import AppError, ErrorCode
from app.core.middleware import request_id_of

logger = logging.getLogger("app.health")
router = APIRouter(tags=["Sağlık"])


class HealthData(BaseModel):
    status: str
    database: str


@router.get("/health", response_model=Envelope[HealthData], summary="Sağlık kontrolü")
def health(request: Request, session: SessionDep) -> Envelope[HealthData]:
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        # Ayrıntı yalnızca sunucu log'unda; bağlantı metni ya da şifre içerebileceği için
        # istemciye ve mesaja yazılmaz.
        logger.error("veritabanı yoklaması başarısız: %s", type(exc).__name__)
        raise AppError(ErrorCode.INTERNAL_ERROR, "Veritabanına ulaşılamıyor.") from exc
    finally:
        session.rollback()  # SELECT için açılan örtük transaction'ı kapat
    return ok(HealthData(status="ok", database="ok"), request_id_of(request))
