"""`/api/v1/vehicles`: araç kartları. Plaka normalize edilir (BR-JOB-07)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.deps import MasterReadContext, MasterWriteContext, VehicleServiceDep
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
from app.schemas.master_data import VehicleCreate, VehicleOut, VehicleUpdate

router = APIRouter(prefix="/vehicles", tags=["Araçlar"])


@router.get(
    "", response_model=Envelope[list[VehicleOut]], summary="Araçları listele", responses=READ_ERRORS
)
def list_vehicles(
    request: Request,
    ctx: MasterReadContext,
    service: VehicleServiceDep,
    q: SearchText = None,
    is_active: ActiveFilter = None,
    page: Page = 1,
    page_size: PageSize = 50,
) -> Envelope[list[VehicleOut]]:
    """Plaka ya da araç sahibi unvanına göre arar."""
    items, total = service.search(ctx, q=q, is_active=is_active, page=page, page_size=page_size)
    return paged(items, request, page=page, page_size=page_size, total=total)


@router.post(
    "",
    status_code=201,
    response_model=Envelope[VehicleOut],
    summary="Araç ekle",
    responses=WRITE_ERRORS,
)
def create_vehicle(
    body: VehicleCreate, request: Request, ctx: MasterWriteContext, service: VehicleServiceDep
) -> Envelope[VehicleOut]:
    """Plaka büyük harfe çevrilir, boşluk/tire silinir (`34 abc-123` -> `34ABC123`)."""
    return ok(service.create(ctx, body), request_id_of(request))


@router.get(
    "/{vehicle_id}",
    response_model=Envelope[VehicleOut],
    summary="Araç getir",
    responses=READ_ERRORS,
)
def get_vehicle(
    vehicle_id: int, request: Request, ctx: MasterReadContext, service: VehicleServiceDep
) -> Envelope[VehicleOut]:
    return ok(service.get(ctx, vehicle_id), request_id_of(request))


@router.patch(
    "/{vehicle_id}",
    response_model=Envelope[VehicleOut],
    summary="Aracı güncelle",
    responses=WRITE_ERRORS,
)
def update_vehicle(
    vehicle_id: int,
    body: VehicleUpdate,
    request: Request,
    ctx: MasterWriteContext,
    service: VehicleServiceDep,
) -> Envelope[VehicleOut]:
    """Silme yoktur: kullanımdan kaldırmak için `is_active: false`."""
    return ok(service.update(ctx, vehicle_id, body), request_id_of(request))
