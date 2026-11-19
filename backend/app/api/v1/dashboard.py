"""`/api/v1/dashboard`: özet ekranı verisi (P7). Salt-okunur; hiçbir şey yazmaz.

Her kart kendi verisinin izniyle korunur (yeni izin yok); izni olmayan role o kart `null` gelir.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.deps import DashboardServiceDep, TransportReadContext
from app.api.v1._common import READ_ERRORS
from app.core.envelope import Envelope, ok
from app.core.middleware import request_id_of
from app.schemas.dashboard import DashboardSummary

router = APIRouter(prefix="/dashboard", tags=["Özet ekranı"])


@router.get(
    "/summary",
    response_model=Envelope[DashboardSummary],
    summary="Özet ekranı verisi",
    responses=READ_ERRORS,
)
def summary(
    request: Request,
    ctx: TransportReadContext,
    service: DashboardServiceDep,
    months: Annotated[
        int, Query(ge=1, le=24, description="Dönem: bu ay DAHİL kaç ay (varsayılan 6).")
    ] = 6,
) -> Envelope[DashboardSummary]:
    """Beş kart: işlerin durumu, faturalanmamış iş, en borçlu müşteriler, aylık fatura ve gider,
    araç masrafları. İzni olmayan kart `null` gelir. Fatura (KDV hariç) ile gider (KDV dahil)
    karşılaştırılamaz: kâr/zarar HESAPLANMAZ."""
    return ok(service.summary(ctx, months), request_id_of(request))
