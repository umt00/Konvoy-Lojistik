"""`/api/v1/expenses`: araç giderleri (P5).

Gider, müşteri faturasına ve cariye HİÇ karışmaz (BR-EXP-02). Silme yok, iptal var (BR-EXP-03).
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.deps import ExpenseReadContext, ExpenseServiceDep, ExpenseWriteContext
from app.api.v1._common import READ_ERRORS, WRITE_ERRORS, Page, PageSize, paged
from app.core.envelope import Envelope, ok
from app.core.middleware import request_id_of
from app.repositories.expense_repository import ExpenseFilter
from app.schemas.expense import ExpenseCancelRequest, ExpenseCreate, ExpenseOut

router = APIRouter(prefix="/expenses", tags=["Giderler"])


@router.get(
    "",
    response_model=Envelope[list[ExpenseOut]],
    summary="Giderleri listele",
    responses=READ_ERRORS,
)
def list_expenses(
    request: Request,
    ctx: ExpenseReadContext,
    service: ExpenseServiceDep,
    vehicle_id: Annotated[int | None, Query(ge=1)] = None,
    job_id: Annotated[int | None, Query(ge=1)] = None,
    from_date: Annotated[date | None, Query(alias="from", description="Gider günü >=")] = None,
    to_date: Annotated[date | None, Query(alias="to", description="Gider günü <=")] = None,
    include_cancelled: Annotated[bool, Query(description="İptal edilenleri de getir.")] = False,
    page: Page = 1,
    page_size: PageSize = 50,
) -> Envelope[list[ExpenseOut]]:
    """En yeni gider önce. Varsayılan olarak iptal edilenler listelenmez."""
    criteria = ExpenseFilter(
        vehicle_id=vehicle_id,
        job_id=job_id,
        date_from=from_date,
        date_to=to_date,
        include_cancelled=include_cancelled,
    )
    items, total = service.search(ctx, criteria, page=page, page_size=page_size)
    return paged(items, request, page=page, page_size=page_size, total=total)


@router.post(
    "",
    status_code=201,
    response_model=Envelope[ExpenseOut],
    summary="Gider kaydet",
    responses=WRITE_ERRORS,
)
def create_expense(
    body: ExpenseCreate, request: Request, ctx: ExpenseWriteContext, service: ExpenseServiceDep
) -> Envelope[ExpenseOut]:
    """Araca (ve opsiyonel sefere) gider yazar. Sefer verilip aracı farklıysa gider YİNE DE
    kaydedilir ve yanıtta `warnings[]` döner (BR-EXP-01). Tarih gelecekte olamaz. Fatura ve cari
    etkilenmez."""
    return ok(service.create(ctx, body), request_id_of(request))


@router.get(
    "/{expense_id}",
    response_model=Envelope[ExpenseOut],
    summary="Gider detayı",
    responses=READ_ERRORS,
)
def get_expense(
    expense_id: int, request: Request, ctx: ExpenseReadContext, service: ExpenseServiceDep
) -> Envelope[ExpenseOut]:
    return ok(service.get(ctx, expense_id), request_id_of(request))


@router.post(
    "/{expense_id}/cancel",
    response_model=Envelope[ExpenseOut],
    summary="Gideri iptal et",
    responses=WRITE_ERRORS,
)
def cancel_expense(
    expense_id: int,
    body: ExpenseCancelRequest,
    request: Request,
    ctx: ExpenseWriteContext,
    service: ExpenseServiceDep,
) -> Envelope[ExpenseOut]:
    """Gerekçe zorunlu. Silme yoktur (BR-EXP-03): gider `is_cancelled` olur; geri açılmaz, düzeltme
    için yenisi girilir. Zaten iptal edilmiş gider `409`."""
    return ok(service.cancel(ctx, expense_id, body.reason), request_id_of(request))
