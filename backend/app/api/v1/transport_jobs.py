"""`/api/v1/transport-jobs`: seferler (taslak, düzenle, kopyala, listele).

Durum değiştiren eylemler (irsaliye düzenle, teslim, iptal) REST "eylem" uç noktalarıdır ve sonraki
fazlardadır; durum kolonları bu uçtaki PATCH ile DEĞİŞMEZ (ADR-10).

NOT: `/transport-jobs/bulk-pricing` (P4) sabit yoldur ve `/{job_id}`'den ÖNCE kaydedilmelidir.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.deps import (
    TransportReadContext,
    TransportServiceDep,
    TransportWriteContext,
)
from app.api.v1._common import READ_ERRORS, WRITE_ERRORS, Page, PageSize, SearchText, paged
from app.core.envelope import Envelope, ok
from app.core.middleware import request_id_of
from app.repositories.transport_job_repository import JobFilter
from app.schemas.transport import ExecutionStatus, InvoicingStatus, JobCreate, JobOut, JobUpdate

router = APIRouter(prefix="/transport-jobs", tags=["Seferler"])


@router.get(
    "", response_model=Envelope[list[JobOut]], summary="Seferleri listele", responses=READ_ERRORS
)
def list_jobs(
    request: Request,
    ctx: TransportReadContext,
    service: TransportServiceDep,
    status: Annotated[ExecutionStatus | None, Query(description="Sefer durumu.")] = None,
    invoicing_status: Annotated[InvoicingStatus | None, Query()] = None,
    customer_id: Annotated[int | None, Query(ge=1)] = None,
    from_date: Annotated[date | None, Query(alias="from", description="Planlanan tarih >=")] = None,
    to_date: Annotated[date | None, Query(alias="to", description="Planlanan tarih <=")] = None,
    q: SearchText = None,
    page: Page = 1,
    page_size: PageSize = 50,
) -> Envelope[list[JobOut]]:
    """En yeni sefer en üstte. `q`: sefer no, malın cinsi ya da fabrika sevk irsaliye no."""
    criteria = JobFilter(
        execution_status=status,
        invoicing_status=invoicing_status,
        customer_id=customer_id,
        planned_from=from_date,
        planned_to=to_date,
        q=q,
    )
    items, total = service.search(ctx, criteria, page=page, page_size=page_size)
    return paged(items, request, page=page, page_size=page_size, total=total)


@router.post(
    "",
    status_code=201,
    response_model=Envelope[JobOut],
    summary="Taslak sefer oluştur",
    responses=WRITE_ERRORS,
)
def create_job(
    body: JobCreate, request: Request, ctx: TransportWriteContext, service: TransportServiceDep
) -> Envelope[JobOut]:
    """Boş gövdeyle de oluşturulabilir (taslak eksik olabilir). Sefer numarasını sistem verir."""
    return ok(service.create_draft(ctx, body), request_id_of(request))


@router.get(
    "/{job_id}", response_model=Envelope[JobOut], summary="Sefer getir", responses=READ_ERRORS
)
def get_job(
    job_id: int, request: Request, ctx: TransportReadContext, service: TransportServiceDep
) -> Envelope[JobOut]:
    return ok(service.get(ctx, job_id), request_id_of(request))


@router.patch(
    "/{job_id}",
    response_model=Envelope[JobOut],
    summary="Seferi güncelle",
    responses=WRITE_ERRORS,
)
def update_job(
    job_id: int,
    body: JobUpdate,
    request: Request,
    ctx: TransportWriteContext,
    service: TransportServiceDep,
) -> Envelope[JobOut]:
    """`row_version` ZORUNLUDUR: okuduğunuz kayıt başkasınca değiştirildiyse 409.

    İrsaliye düzenlenmiş (DRAFT dışı) seferde basılan alanlar değişmez (BR-JOB-03, 409). Fiyat
    alanları sefer faturalanana kadar değişebilir. Durum alanları bu uçla değişmez.
    """
    return ok(service.update(ctx, job_id, body), request_id_of(request))


@router.post(
    "/{job_id}/duplicate",
    status_code=201,
    response_model=Envelope[JobOut],
    summary="Seferi çoğalt (yeni taslak)",
    responses=WRITE_ERRORS,
)
def duplicate_job(
    job_id: int, request: Request, ctx: TransportWriteContext, service: TransportServiceDep
) -> Envelope[JobOut]:
    """Güzergâh, taraflar, araç, şoför, yük cinsi ve fiyat kopyalanır; miktar, tarih, fabrika belge
    no ve not kopyalanmaz. Yeni sefer numarası alır."""
    return ok(service.duplicate(ctx, job_id), request_id_of(request))
