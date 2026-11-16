"""`/api/v1/drivers`: şoför kartları. T.C. kimlik no YAZMA-ONLY, yanıtta maskelidir (KVKK)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.deps import DriverServiceDep, MasterReadContext, MasterWriteContext
from app.api.v1._common import (
    READ_ERRORS,
    WRITE_ERRORS,
    ActiveFilter,
    Page,
    PageSize,
    SearchText,
    paged,
)
from app.core.envelope import Envelope, ok
from app.core.middleware import request_id_of
from app.schemas.master_data import DriverCreate, DriverOut, DriverUpdate

router = APIRouter(prefix="/drivers", tags=["Şoförler"])


@router.get(
    "", response_model=Envelope[list[DriverOut]], summary="Şoförleri listele", responses=READ_ERRORS
)
def list_drivers(
    request: Request,
    ctx: MasterReadContext,
    service: DriverServiceDep,
    q: SearchText = None,
    is_active: ActiveFilter = None,
    page: Page = 1,
    page_size: PageSize = 50,
) -> Envelope[list[DriverOut]]:
    """Ad ya da telefona göre arar. Kimlik numarasıyla ARAMA yapılmaz (KVKK)."""
    items, total = service.search(ctx, q=q, is_active=is_active, page=page, page_size=page_size)
    return paged(items, request, page=page, page_size=page_size, total=total)


@router.post(
    "",
    status_code=201,
    response_model=Envelope[DriverOut],
    summary="Şoför ekle",
    responses=WRITE_ERRORS,
)
def create_driver(
    body: DriverCreate, request: Request, ctx: MasterWriteContext, service: DriverServiceDep
) -> Envelope[DriverOut]:
    return ok(service.create(ctx, body), request_id_of(request))


@router.get(
    "/{driver_id}",
    response_model=Envelope[DriverOut],
    summary="Şoför getir",
    responses=READ_ERRORS,
)
def get_driver(
    driver_id: int, request: Request, ctx: MasterReadContext, service: DriverServiceDep
) -> Envelope[DriverOut]:
    return ok(service.get(ctx, driver_id), request_id_of(request))


@router.patch(
    "/{driver_id}",
    response_model=Envelope[DriverOut],
    summary="Şoförü güncelle",
    responses=WRITE_ERRORS,
)
def update_driver(
    driver_id: int,
    body: DriverUpdate,
    request: Request,
    ctx: MasterWriteContext,
    service: DriverServiceDep,
) -> Envelope[DriverOut]:
    """Silme yoktur: `is_active: false`. Kimlik no değiştirilebilir ama okunamaz."""
    return ok(service.update(ctx, driver_id, body), request_id_of(request))
