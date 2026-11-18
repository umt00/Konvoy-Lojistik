"""`/api/v1/ledger`: cari hareket yazma uçları (tahsilat, ters kayıt, açılış bakiyesi). P4-4.

Ekstre ve bakiyeler `/parties/...` altındadır (`party_ledger.py`). Cari kayıtlar yalnızca EKLENİR;
düzeltme ters kayıttır (BR-LED-01).
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.deps import LedgerOpeningContext, LedgerServiceDep, LedgerWriteContext
from app.api.v1._common import WRITE_ERRORS
from app.core.envelope import Envelope, ok
from app.core.middleware import request_id_of
from app.schemas.ledger import LedgerEntryOut, OpeningCreate, PaymentCreate, ReverseRequest

router = APIRouter(prefix="/ledger", tags=["Cari"])


@router.post(
    "/payments",
    status_code=201,
    response_model=Envelope[LedgerEntryOut],
    summary="Tahsilat kaydet (müşteriden alacak)",
    responses=WRITE_ERRORS,
)
def record_payment(
    body: PaymentCreate, request: Request, ctx: LedgerWriteContext, service: LedgerServiceDep
) -> Envelope[LedgerEntryOut]:
    """`PAYMENT` tipinde **alacak** yazar (BR-LED-03). Kısmi ve fazla tahsilat serbesttir. Tarih
    gelecekte olamaz. `invoice_id` yalnız bilgi amaçlıdır (düzenlenmiş, aynı müşterinin faturası);
    faturayı "kapatmaz": bakiye her zaman borç − alacak olarak hesaplanır."""
    return ok(service.record_payment(ctx, body), request_id_of(request))


@router.post(
    "/entries/{entry_id}/reverse",
    status_code=201,
    response_model=Envelope[LedgerEntryOut],
    summary="Cari kaydı ters çevir",
    responses=WRITE_ERRORS,
)
def reverse_entry(
    entry_id: int,
    body: ReverseRequest,
    request: Request,
    ctx: LedgerWriteContext,
    service: LedgerServiceDep,
) -> Envelope[LedgerEntryOut]:
    """Tutarı karşı tarafa yazan bir `REVERSAL` ekler (kayıt değişmez/silinmez). **`INVOICE` ve
    `REVERSAL` çevrilemez (D8)**: fatura borcu yalnızca fatura iptaliyle çevrilir. Bir kayıt en
    fazla bir kez çevrilir (`409`). Gerekçe zorunlu."""
    return ok(service.reverse_entry(ctx, entry_id, body.reason), request_id_of(request))


@router.post(
    "/opening",
    status_code=201,
    response_model=Envelope[LedgerEntryOut],
    summary="Açılış bakiyesi gir (yalnız yönetici)",
    responses=WRITE_ERRORS,
)
def record_opening(
    body: OpeningCreate, request: Request, ctx: LedgerOpeningContext, service: LedgerServiceDep
) -> Envelope[LedgerEntryOut]:
    """Müşteri başına tek, ters çevrilmemiş `OPENING` (D9). `DEBIT`: müşteri bize borçlu; `CREDIT`:
    avans. Düzeltme için önce kayıt ters çevrilir, sonra yenisi girilir."""
    return ok(service.record_opening(ctx, body), request_id_of(request))
