"""`/api/v1/parties`: firma kartları (müşteri, gönderen, alıcı).

`tenant_id` ASLA istekten okunmaz; şirket JWT'den gelir. Başka şirketin kaydı 404 döner.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.deps import MasterReadContext, MasterWriteContext, PartyServiceDep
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
from app.repositories.party_repository import PartyRole
from app.schemas.master_data import PartyCreate, PartyOut, PartyUpdate

router = APIRouter(prefix="/parties", tags=["Firmalar"])


# NOT: ileride eklenecek sabit yollar (`/parties/balances`) `/{party_id}`'den ÖNCE kaydedilmelidir.


@router.get(
    "", response_model=Envelope[list[PartyOut]], summary="Firmaları listele", responses=READ_ERRORS
)
def list_parties(
    request: Request,
    ctx: MasterReadContext,
    service: PartyServiceDep,
    q: SearchText = None,
    role: PartyRole | None = None,
    is_active: ActiveFilter = None,
    page: Page = 1,
    page_size: PageSize = 50,
) -> Envelope[list[PartyOut]]:
    """Ad, vergi no, il ya da ilçe adına göre arar; `role` ile müşteri/gönderen/alıcı süzülür."""
    items, total = service.search(
        ctx, q=q, role=role, is_active=is_active, page=page, page_size=page_size
    )
    return paged(items, request, page=page, page_size=page_size, total=total)


@router.post(
    "",
    status_code=201,
    response_model=Envelope[PartyOut],
    summary="Firma ekle",
    responses=WRITE_ERRORS,
)
def create_party(
    body: PartyCreate, request: Request, ctx: MasterWriteContext, service: PartyServiceDep
) -> Envelope[PartyOut]:
    return ok(service.create(ctx, body), request_id_of(request))


@router.get(
    "/{party_id}", response_model=Envelope[PartyOut], summary="Firma getir", responses=READ_ERRORS
)
def get_party(
    party_id: int, request: Request, ctx: MasterReadContext, service: PartyServiceDep
) -> Envelope[PartyOut]:
    return ok(service.get(ctx, party_id), request_id_of(request))


@router.patch(
    "/{party_id}",
    response_model=Envelope[PartyOut],
    summary="Firmayı güncelle",
    responses=WRITE_ERRORS,
)
def update_party(
    party_id: int,
    body: PartyUpdate,
    request: Request,
    ctx: MasterWriteContext,
    service: PartyServiceDep,
) -> Envelope[PartyOut]:
    """Gönderilmeyen alan değişmez; `null` gönderilen (boş olabilen) alan temizlenir.

    Silme yoktur: kaydı kullanımdan kaldırmak için `is_active: false` gönderin.
    """
    return ok(service.update(ctx, party_id, body), request_id_of(request))
