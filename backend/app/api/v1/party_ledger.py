"""`/api/v1/parties/...` cari okuma uçları: ekstre ve bakiyeler (P4-4).

NOT: `/parties/balances` sabit yoldur ve `parties.py` içindeki `/{party_id}`'den ÖNCE
kaydedilmelidir (router.py'de bu router önce eklenir); yoksa "balances" `party_id` sanılır.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.deps import LedgerReadContext, LedgerServiceDep
from app.api.v1._common import READ_ERRORS, Page, PageSize, SearchText, paged
from app.core.envelope import Envelope, Meta
from app.core.middleware import request_id_of
from app.schemas.ledger import BalanceRow, StatementOut

router = APIRouter(prefix="/parties", tags=["Cari"])


@router.get(
    "/balances",
    response_model=Envelope[list[BalanceRow]],
    summary="Tüm carilerin bakiyesi",
    responses=READ_ERRORS,
)
def balances(
    request: Request,
    ctx: LedgerReadContext,
    service: LedgerServiceDep,
    q: SearchText = None,
    include_zero: Annotated[
        bool, Query(description="Bakiyesi sıfır olan carileri de getir.")
    ] = False,
    page: Page = 1,
    page_size: PageSize = 50,
) -> Envelope[list[BalanceRow]]:
    """Borç − alacak (BR-LED-02); pozitif = müşteri borçlu. En borçlu önce. Bakiye saklanmaz,
    her sorguda hareketlerden hesaplanır."""
    rows, total = service.balances(
        ctx, q=q, include_zero=include_zero, page=page, page_size=page_size
    )
    return paged(rows, request, page=page, page_size=page_size, total=total)


@router.get(
    "/{party_id}/statement",
    response_model=Envelope[StatementOut],
    summary="Cari ekstre",
    responses=READ_ERRORS,
)
def statement(
    party_id: int,
    request: Request,
    ctx: LedgerReadContext,
    service: LedgerServiceDep,
    from_date: Annotated[
        date | None, Query(alias="from", description="Dönem başı (dahil). Boşsa en baştan.")
    ] = None,
    to_date: Annotated[
        date | None, Query(alias="to", description="Dönem sonu (dahil). Boşsa sınırsız.")
    ] = None,
    page: Page = 1,
    page_size: PageSize = 100,
) -> Envelope[StatementOut]:
    """BR-LED-04: `opening_balance` (dönem başından ÖNCEKİ hareketler) + hareketler (yürüyen
    bakiyeyle) + `closing_balance`. Devir, toplamlar ve kapanış tüm dönemi kapsar; yalnız `entries`
    sayfalanır (`meta.total` toplam satır)."""
    result, total = service.statement(
        ctx, party_id, date_from=from_date, date_to=to_date, page=page, page_size=page_size
    )
    return Envelope[StatementOut](
        success=True,
        data=result,
        meta=Meta(request_id=request_id_of(request), page=page, page_size=page_size, total=total),
    )
