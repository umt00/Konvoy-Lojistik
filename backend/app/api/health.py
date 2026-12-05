"""Sağlık kontrolleri (kimlik gerektirmez, yönerge OBS-03).

* `GET /health/live`  (canlılık): süreç ayakta ve istek işleyebiliyor mu? Veritabanına GİTMEZ.
  "Yeniden başlatmalı mıyım?" sorusunun cevabıdır: veritabanı geçici olarak düşük diye API'yi
  yeniden başlatmak bir şey düzeltmez.
* `GET /health`       (hazırlık): veritabanına da ulaşıyor mu? "Trafik göndermeli miyim?"
  sorusunun cevabıdır. Ulaşılamıyorsa `INTERNAL_ERROR` döner (§9.3 hata kodları sabittir).
  Kurulum betikleri ve Docker healthcheck bunu kullanır.

Ayrıntı (sürüm, bağlantı bilgisi, hata metni) bilerek verilmez.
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


class LivenessData(BaseModel):
    status: str


@router.get("/health/live", response_model=Envelope[LivenessData], summary="Canlılık kontrolü")
def live(request: Request) -> Envelope[LivenessData]:
    return ok(LivenessData(status="ok"), request_id_of(request))


@router.get("/health", response_model=Envelope[HealthData], summary="Hazırlık kontrolü (DB dahil)")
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
