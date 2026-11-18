"""`/api/v1/invoices`: faturalama (P4).

NOT: `/invoices/ready-items` sabit yoldur ve `/invoices/{invoice_id}`'den ÖNCE kaydedilmelidir;
yoksa "ready-items" bir `invoice_id` olarak okunmaya çalışılır (422).
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.deps import InvoiceReadContext, InvoiceServiceDep, InvoiceWriteContext
from app.api.v1._common import READ_ERRORS, WRITE_ERRORS, Page, PageSize, SearchText, paged
from app.core.envelope import Envelope, ok
from app.core.middleware import request_id_of
from app.repositories.invoice_repository import InvoiceFilter
from app.schemas.invoice import (
    InvoiceCreate,
    InvoiceDetail,
    InvoiceStatus,
    InvoiceSummary,
    ReadyItem,
)

router = APIRouter(prefix="/invoices", tags=["Faturalar"])


@router.get(
    "/ready-items",
    response_model=Envelope[list[ReadyItem]],
    summary="Faturaya hazır seferler",
    responses=READ_ERRORS,
)
def ready_items(
    request: Request,
    ctx: InvoiceReadContext,
    service: InvoiceServiceDep,
    customer_id: Annotated[int | None, Query(ge=1)] = None,
    to_date: Annotated[
        date | None, Query(alias="to", description="Bu (İstanbul) gün DAHİL teslim edilenler.")
    ] = None,
    include_incomplete: Annotated[
        bool,
        Query(description="Müşterisi/fiyatı eksik teslimleri de getir (`ready=false`)."),
    ] = False,
    page: Page = 1,
    page_size: PageSize = 50,
) -> Envelope[list[ReadyItem]]:
    """BR-INV-01: sefer `DELIVERED` ∧ `UNBILLED` ∧ aktif irsaliye ∧ aktif fatura kalemi yok ∧
    müşteri ve birim fiyat dolu. En eski teslim önce. Her satır, fatura kalemi önizlemesini
    (miktar, birim, tutar) ve `bulk-pricing` için `row_version`'ı taşır."""
    items, total = service.ready_items(
        ctx,
        customer_id=customer_id,
        to_date=to_date,
        include_incomplete=include_incomplete,
        page=page,
        page_size=page_size,
    )
    return paged(items, request, page=page, page_size=page_size, total=total)


@router.get(
    "",
    response_model=Envelope[list[InvoiceSummary]],
    summary="Faturaları listele",
    responses=READ_ERRORS,
)
def list_invoices(
    request: Request,
    ctx: InvoiceReadContext,
    service: InvoiceServiceDep,
    status: Annotated[InvoiceStatus | None, Query(description="Fatura durumu.")] = None,
    customer_id: Annotated[int | None, Query(ge=1)] = None,
    from_date: Annotated[date | None, Query(alias="from", description="Fatura tarihi >=")] = None,
    to_date: Annotated[date | None, Query(alias="to", description="Fatura tarihi <=")] = None,
    q: SearchText = None,
    page: Page = 1,
    page_size: PageSize = 50,
) -> Envelope[list[InvoiceSummary]]:
    """En yeni fatura en üstte. `q`: iç fatura no, resmî (dış) fatura no ya da müşteri adı."""
    criteria = InvoiceFilter(
        status=status, customer_id=customer_id, date_from=from_date, date_to=to_date, q=q
    )
    items, total = service.search(ctx, criteria, page=page, page_size=page_size)
    return paged(items, request, page=page, page_size=page_size, total=total)


@router.post(
    "",
    status_code=201,
    response_model=Envelope[InvoiceDetail],
    summary="Taslak fatura oluştur",
    responses=WRITE_ERRORS,
)
def create_invoice(
    body: InvoiceCreate, request: Request, ctx: InvoiceWriteContext, service: InvoiceServiceDep
) -> Envelope[InvoiceDetail]:
    """Seçilen irsaliyelerden TEK müşteriye taslak fatura. Kalemler fiyat ve miktarla DONDURULUR
    (BR-INV-03); oranlar şirket varsayılanından, tevkifat müşteriye göre belirlenir (BR-INV-04).

    - `409 NOTE_ALREADY_INVOICED`: bir irsaliye başka bir (taslak ya da düzenlenmiş) faturada.
    - `422 CUSTOMER_MISMATCH`: irsaliyeler farklı müşterilere ait.
    - `422 VALIDATION_ERROR`: uygun olmayan irsaliye ya da eksik fiyat; HEPSİ `details[]` içinde.
    - Toplam sıfır ya da altındaysa `422` (D14). Taslak irsaliyeleri tutar; bırakmak için iptal
      edin.
    """
    return ok(service.create_draft(ctx, body), request_id_of(request))


@router.get(
    "/{invoice_id}",
    response_model=Envelope[InvoiceDetail],
    summary="Fatura detayı (kalemlerle)",
    responses=READ_ERRORS,
)
def get_invoice(
    invoice_id: int, request: Request, ctx: InvoiceReadContext, service: InvoiceServiceDep
) -> Envelope[InvoiceDetail]:
    return ok(service.get(ctx, invoice_id), request_id_of(request))
