"""`/api/v1/note-series`: matbu irsaliye koçan aralıkları (ADR-03).

Okuma `master:read` ile (OPERATOR da görür); tanımlama ve pasifleştirme `series:manage` ister
(varsayılan yalnız ADMIN).
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.deps import MasterReadContext, NoteSeriesServiceDep, SeriesManageContext
from app.api.v1._common import READ_ERRORS, WRITE_ERRORS, ActiveFilter
from app.core.envelope import Envelope, ok
from app.core.middleware import request_id_of
from app.schemas.master_data import NoteSeriesCreate, NoteSeriesOut

router = APIRouter(prefix="/note-series", tags=["Koçan (irsaliye serisi)"])


@router.get(
    "",
    response_model=Envelope[list[NoteSeriesOut]],
    summary="Koçan aralıklarını listele",
    responses=READ_ERRORS,
)
def list_note_series(
    request: Request,
    ctx: MasterReadContext,
    service: NoteSeriesServiceDep,
    is_active: ActiveFilter = None,
) -> Envelope[list[NoteSeriesOut]]:
    return ok(service.list_all(ctx, is_active=is_active), request_id_of(request))


@router.post(
    "",
    status_code=201,
    response_model=Envelope[NoteSeriesOut],
    summary="Koçan aralığı tanımla",
    responses=WRITE_ERRORS,
)
def create_note_series(
    body: NoteSeriesCreate,
    request: Request,
    ctx: SeriesManageContext,
    service: NoteSeriesServiceDep,
) -> Envelope[NoteSeriesOut]:
    """Matbaadan gelen numara aralığını (örn. A, 1-500) tanımlar.

    Aynı seri kodundaki aralıklar çakışamaz. Mevcut aktif aralık **tükenmişse** otomatik
    pasifleştirilir; tükenmemişse önce `deactivate` ile pasifleştirilmelidir.
    """
    return ok(service.create(ctx, body), request_id_of(request))


@router.post(
    "/{series_id}/deactivate",
    response_model=Envelope[NoteSeriesOut],
    summary="Koçan aralığını pasifleştir",
    responses=WRITE_ERRORS,
)
def deactivate_note_series(
    series_id: int, request: Request, ctx: SeriesManageContext, service: NoteSeriesServiceDep
) -> Envelope[NoteSeriesOut]:
    """Pasif aralıktan numara verilmez. Zaten pasifse 409."""
    return ok(service.deactivate(ctx, series_id), request_id_of(request))
