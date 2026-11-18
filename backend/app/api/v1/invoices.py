"""`/api/v1/invoices`: faturalama (P4).

NOT: `/invoices/ready-items` sabit yoldur ve `/invoices/{invoice_id}`'den ÖNCE kaydedilmelidir;
yoksa "ready-items" bir `invoice_id` olarak okunmaya çalışılır (422).
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.deps import InvoiceReadContext, InvoiceServiceDep
from app.api.v1._common import READ_ERRORS, Page, PageSize, paged
from app.core.envelope import Envelope
from app.schemas.invoice import (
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
