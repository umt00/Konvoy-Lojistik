"""`/api/v1/ai`: serbest metinden sefer formu ÖNERİSİ (P6).

Hiçbir şey kaydetmez (BR-AI-01). Ana düğme `AI_ENABLED`; kapalıyken `parse-dispatch` 404 döner,
`status` ise arayüzün düğmeyi gizleyebilmesi için `enabled=false` bildirir.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.deps import AiServiceDep, AiUseContext
from app.api.v1._common import READ_ERRORS
from app.core.envelope import Envelope, ok
from app.core.middleware import request_id_of
from app.schemas.ai import AiStatus, DispatchDraft, ParseRequest

router = APIRouter(prefix="/ai", tags=["Yapay zekâ"])


@router.get(
    "/status",
    response_model=Envelope[AiStatus],
    summary="Metinden doldurma durumu",
    responses=READ_ERRORS,
)
def ai_status(request: Request, ctx: AiUseContext, service: AiServiceDep) -> Envelope[AiStatus]:
    """`OFF` (kapalı), `FALLBACK_ONLY` (yalnız yerel kurallar; veri dışarı çıkmaz) ya da `LLM`
    (yapay zekâ hizmeti de kullanılır). Arayüz düğmeyi buna göre gösterir/gizler."""
    return ok(service.status(ctx), request_id_of(request))


@router.post(
    "/parse-dispatch",
    response_model=Envelope[DispatchDraft],
    summary="Metinden sefer taslağı önerisi",
    responses=READ_ERRORS,
)
def parse_dispatch(
    body: ParseRequest, request: Request, ctx: AiUseContext, service: AiServiceDep
) -> Envelope[DispatchDraft]:
    """Plaka, miktar, tarih, güzergâh, şoför ve yük cinsini metinden çıkarıp tenant kayıtlarıyla
    eşleştirir (en çok 3 aday, eşik 0.80; kayıtta olmayan 'yeni' işaretlenir, kart AÇILMAZ).

    - **Hiçbir şey kaydedilmez**; operatör öneriyi düzeltip kaydeder.
    - Yapay zekâ yok/zaman aşımı/geçersiz çıktı: yerel kurallar, `source=FALLBACK`, HTTP 200.
    - TC kimlik, telefon, IBAN ve e-posta yapay zekâya gitmeden önce gizlenir.
    - `AI_ENABLED=false` ise `404`.
    """
    return ok(service.parse_dispatch(ctx, body.text), request_id_of(request))
