"""Metinden sefer taslağı önerisi (P6): ana düğme, maskeleme, yapay zekâ/yedek yol, eşleştirme.

Akış (spec §6, BR-AI-*):
  1. Ana düğme kapalıysa özellik YOKTUR (404). İzin: `ai:use` (OPERATOR, ADMIN).
  2. Kart adları (firma/araç/şoför) kısa bir OKUMA transaction'ında alınır ve transaction KAPANIR:
     yapay zekâ çağrısı (ağ, 10 sn'ye kadar) veritabanı transaction'ı İÇİNDE yapılmaz (ADR-07).
  3. Metin MASKELENİR (TC kimlik, telefon, IBAN, e-posta) ve ancak ondan sonra hizmete gider.
  4. Hizmet yok/zaman aşımı/geçersiz çıktı -> kural tabanlı yedek; `source=FALLBACK`, HTTP 200.
  5. BR-AI-01: hiçbir şey YAZILMAZ (ne kart ne sefer ne audit). BR-AI-05: log'a metin/yanıt
     YAZILMAZ; yalnız uzunluk, süre ve kaynak.
"""

from __future__ import annotations

import logging
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import fallback
from app.ai.llm_client import LlmClient, LlmError
from app.ai.masking import mask_personal_data
from app.ai.parser import Cards, build_draft
from app.core.clock import today_istanbul
from app.core.context import RequestContext
from app.core.errors import AppError, ErrorCode
from app.core.permissions import Permission
from app.core.tenant_scope import bind_tenant
from app.models.tenant import Tenant
from app.schemas.ai import AiStatus, DispatchDraft
from app.services.guards import require
from app.services.master_refs import MasterDataRefs

logger = logging.getLogger("app.ai")

_REASON_TEXT = {
    "timeout": "Yapay zekâ hizmeti zamanında yanıt vermedi",
    "network": "Yapay zekâ hizmetine ulaşılamadı",
    "invalid_json": "Yapay zekâ hizmeti geçersiz biçimde yanıt verdi",
    "invalid_response": "Yapay zekâ hizmeti geçersiz biçimde yanıt verdi",
    "schema": "Yapay zekâ hizmeti beklenen alanlarda yanıt vermedi",
}


class AiService:
    def __init__(self, session: Session, *, enabled: bool, llm: LlmClient | None) -> None:
        self._session = session
        self._enabled = enabled
        self._llm = llm

    def _is_on(self, ctx: RequestContext) -> bool:
        """Sunucu düğmesi (AI_ENABLED) VE firma ayarı (tenants.ai_enabled, 015) birlikte açık mı."""
        if not self._enabled:
            return False
        bind_tenant(self._session, ctx.tenant_id)  # RLS etiketi (tenants satırı)
        with self._session.begin():  # kısa OKUMA
            flag = self._session.execute(
                select(Tenant.ai_enabled).where(Tenant.id == ctx.tenant_id)
            ).scalar_one_or_none()
        return bool(flag)

    def status(self, ctx: RequestContext) -> AiStatus:
        require(ctx, Permission.AI_USE)
        if not self._is_on(ctx):
            return AiStatus(enabled=False, mode="OFF")
        return AiStatus(enabled=True, mode="LLM" if self._llm is not None else "FALLBACK_ONLY")

    def parse_dispatch(self, ctx: RequestContext, text: str) -> DispatchDraft:
        require(ctx, Permission.AI_USE)
        if not self._is_on(ctx):
            raise AppError(ErrorCode.NOT_FOUND, "Metinden doldurma özelliği kapalı.")
        started = time.monotonic()

        with self._session.begin():  # kısa OKUMA; ağ çağrısından ÖNCE kapanır (ADR-07)
            parties, vehicles, drivers = MasterDataRefs(
                self._session, ctx.tenant_id
            ).matching_cards()
        cards = Cards(parties=parties, vehicles=vehicles, drivers=drivers)

        masked = mask_personal_data(text)  # hizmete gitmeden ÖNCE (BR-AI-04)
        warnings: list[str] = []
        if masked.total:
            warnings.append(
                "Metindeki kimlik, telefon, IBAN ya da e-posta bilgileri gizlendi ve işlenmedi."
            )

        today = today_istanbul()
        source = "FALLBACK"
        extraction = None
        if self._llm is not None:
            try:
                extraction = self._llm.extract(masked.text, today=today)
                source = "LLM"
            except LlmError as exc:
                warnings.append(
                    f"{_REASON_TEXT.get(exc.reason, 'Yapay zekâ hizmeti kullanılamadı')}; "
                    "yerel kurallarla ayrıştırıldı."
                )
        if extraction is None:
            if self._llm is None:
                warnings.append("Yapay zekâ kapalı; yerel kurallarla ayrıştırıldı.")
            extraction = fallback.extract(masked.text, today=today)

        draft = build_draft(extraction, cards, source=source, warnings=warnings)  # type: ignore[arg-type]
        # BR-AI-05: içerik YOK; yalnız uzunluk, süre, kaynak ve gizlenen veri SAYISI.
        logger.info(
            "ai.parse_dispatch length=%d masked=%d source=%s elapsed_ms=%d",
            len(text),
            masked.total,
            source,
            int((time.monotonic() - started) * 1000),
        )
        return draft
