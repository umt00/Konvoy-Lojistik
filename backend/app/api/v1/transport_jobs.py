"""`/api/v1/transport-jobs`: seferler (taslak, düzenle, kopyala, listele).

Durum değiştiren eylemler (irsaliye düzenle, teslim, iptal) REST "eylem" uç noktalarıdır; durum
kolonları bu uçtaki PATCH ile DEĞİŞMEZ (ADR-10).

NOT: `/transport-jobs/bulk-pricing` (P4) sabit yoldur ve `/{job_id}`'den ÖNCE kaydedilmelidir.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Body, Header, Query, Request, Response

from app.api.deps import (
    InvoiceWriteContext,
    NoteServiceDep,
    TransportManageContext,
    TransportReadContext,
    TransportServiceDep,
    TransportWriteContext,
)
from app.api.v1._common import READ_ERRORS, WRITE_ERRORS, Page, PageSize, SearchText, paged
from app.core.clock import istanbul_day_end_utc, istanbul_day_start_utc
from app.core.envelope import Envelope, ok
from app.core.middleware import request_id_of
from app.repositories.transport_job_repository import JobFilter
from app.schemas.invoice import BulkPricingItem, BulkPricingResult
from app.schemas.transport import ExecutionStatus, InvoicingStatus, JobCreate, JobOut, JobUpdate
from app.schemas.transport_note import (
    CancelJobRequest,
    DeliverJobRequest,
    IdempotencyKey,
    IssueNoteRequest,
    NoteOut,
)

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
    delivered_from: Annotated[date | None, Query(description="Teslim günü >= (İstanbul).")] = None,
    delivered_to: Annotated[date | None, Query(description="Teslim günü <= (İstanbul).")] = None,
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
        delivered_from=(
            istanbul_day_start_utc(delivered_from)
            if delivered_from and delivered_from > date.min
            else None
        ),
        delivered_before=(
            istanbul_day_end_utc(delivered_to) if delivered_to and delivered_to < date.max else None
        ),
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


@router.post(
    "/bulk-pricing",
    response_model=Envelope[list[BulkPricingResult]],
    summary="Toplu fiyat girişi",
    responses=WRITE_ERRORS,
)
def bulk_pricing(
    items: Annotated[list[BulkPricingItem], Body(min_length=1, max_length=200)],
    request: Request,
    ctx: InvoiceWriteContext,
    service: TransportServiceDep,
) -> Envelope[list[BulkPricingResult]]:
    """Yalnız fiyat alanları (`price_type`, `unit_price`, `billable_quantity`); hepsi TEK
    transaction ve **hepsi ya da hiçbiri**. Her satır `row_version` taşır; bayatsa `409
    CONCURRENT_MODIFICATION` ve hiçbir sefer değişmez. Faturalanmış/iptal edilmiş sefer: `409
    INVALID_STATE_TRANSITION`. Bilinmeyen ya da yinelenen `job_id`: `422`. Değişmeyen satırda yazma
    ve audit yoktur (`changed=false`)."""
    return ok(service.bulk_pricing(ctx, items), request_id_of(request))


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


@router.post(
    "/{job_id}/issue-note",
    status_code=201,
    response_model=Envelope[NoteOut],
    summary="İrsaliye düzenle",
    responses={
        **WRITE_ERRORS,
        200: {"model": Envelope[NoteOut], "description": "Aynı Idempotency-Key: mevcut belge."},
    },
)
def issue_note(
    job_id: int,
    request: Request,
    response: Response,
    ctx: TransportWriteContext,
    service: NoteServiceDep,
    body: Annotated[IssueNoteRequest | None, Body()] = None,
    idempotency_key: Annotated[
        IdempotencyKey | None,
        Header(alias="Idempotency-Key", description="Çift tıklama koruması (BR-NOTE-06)."),
    ] = None,
) -> Envelope[NoteOut]:
    """Taslak seferden irsaliye düzenler: zorunlu alan kontrolü, koçandan **boşluksuz** numara,
    snapshot ile belge kaydı ve sefer `DISPATCHED`. Hepsi TEK transaction'dır; hata olursa numara
    harcanmaz.

    - **201**: yeni belge. **200**: aynı `Idempotency-Key` ile tekrar, mevcut belge döner.
    - Aynı anahtar başka seferle: `409 IDEMPOTENCY_KEY_REUSED`.
    - Seferde aktif irsaliye varsa `409 NOTE_ALREADY_ISSUED`.
    - Koçan yok/bitti: `409 SERIES_EXHAUSTED`; birden çok aktif koçan ve `series_id` yok: `422`.
    - Eksik alanlar `422 VALIDATION_ERROR` ile **hepsi birlikte** listelenir.
    """
    options = body or IssueNoteRequest()
    note, is_new = service.issue_note(
        ctx,
        job_id,
        series_id=options.series_id,
        dispatch_date=options.dispatch_date,
        idempotency_key=idempotency_key,
    )
    if not is_new:
        response.status_code = 200
    return ok(note, request_id_of(request))


@router.post(
    "/{job_id}/deliver",
    response_model=Envelope[JobOut],
    summary="Seferi teslim edildi yap",
    responses=WRITE_ERRORS,
)
def deliver_job(
    job_id: int,
    request: Request,
    ctx: TransportManageContext,
    service: TransportServiceDep,
    body: Annotated[DeliverJobRequest | None, Body()] = None,
) -> Envelope[JobOut]:
    """Yalnızca `DISPATCHED` sefer (BR-JOB-04). `delivered_at` verilmezse şimdi; gelecekte ya da
    sevk tarihinden önce olamaz (`422`). Teslimden sonra irsaliye iptal edilemez (D6)."""
    options = body or DeliverJobRequest()
    return ok(service.deliver(ctx, job_id, options.delivered_at), request_id_of(request))


@router.post(
    "/{job_id}/cancel",
    response_model=Envelope[JobOut],
    summary="Seferi iptal et",
    responses=WRITE_ERRORS,
)
def cancel_job(
    job_id: int,
    body: CancelJobRequest,
    request: Request,
    ctx: TransportManageContext,
    service: TransportServiceDep,
) -> Envelope[JobOut]:
    """`DRAFT` -> `CANCELLED`. `DISPATCHED` ise aktif irsaliye aynı transaction'da `JOB_CANCELLED`
    gerekçesiyle iptal edilir (numara harcanmış kalır, BR-NOTE-08). `DELIVERED` ve faturalanmış
    sefer iptal edilemez (`409`)."""
    return ok(service.cancel(ctx, job_id, body.reason), request_id_of(request))
