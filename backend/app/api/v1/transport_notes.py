"""`/api/v1/transport-notes`: irsaliyeler (liste, detay, baskı, iptal).

İrsaliyeyi OLUŞTURMAK `POST /transport-jobs/{id}/issue-note` ile yapılır (seferin eylemi).
Belge alanları hiçbir uçla güncellenemez (BR-NOTE-07): yalnızca baskı sayacı ve iptal değişir.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.deps import (
    NoteCancelContext,
    NotePrintContext,
    NoteReadContext,
    NoteServiceDep,
)
from app.api.v1._common import READ_ERRORS, WRITE_ERRORS, Page, PageSize, SearchText, paged
from app.core.envelope import Envelope, ok
from app.core.middleware import request_id_of
from app.repositories.transport_note_repository import NoteFilter
from app.schemas.transport_note import (
    CancelNoteRequest,
    ConfirmPrintRequest,
    NoteDetail,
    NoteEventOut,
    NoteOut,
    NoteStatus,
    NoteSummary,
    PrintData,
)

router = APIRouter(prefix="/transport-notes", tags=["İrsaliyeler"])


@router.get(
    "",
    response_model=Envelope[list[NoteSummary]],
    summary="İrsaliyeleri listele",
    responses=READ_ERRORS,
)
def list_notes(
    request: Request,
    ctx: NoteReadContext,
    service: NoteServiceDep,
    status: Annotated[NoteStatus | None, Query(description="İrsaliye durumu.")] = None,
    from_date: Annotated[
        date | None, Query(alias="from", description="Düzenleme tarihi >=")
    ] = None,
    to_date: Annotated[date | None, Query(alias="to", description="Düzenleme tarihi <=")] = None,
    q: SearchText = None,
    job_id: Annotated[int | None, Query(ge=1, description="Bağlı sefer numarası.")] = None,
    page: Page = 1,
    page_size: PageSize = 50,
) -> Envelope[list[NoteSummary]]:
    """En yeni belge en üstte. İptal edilenler de listelenir (numara boşluğu açıklanabilsin).
    `q`: belge no, sefer no, gönderen/alıcı unvanı ya da plaka."""
    criteria = NoteFilter(
        status=status, issued_from=from_date, issued_to=to_date, q=q, job_id=job_id
    )
    items, total = service.search(ctx, criteria, page=page, page_size=page_size)
    return paged(items, request, page=page, page_size=page_size, total=total)


@router.get(
    "/{note_id}",
    response_model=Envelope[NoteDetail],
    summary="İrsaliye detayı (snapshot + olaylar)",
    responses=READ_ERRORS,
)
def get_note(
    note_id: int, request: Request, ctx: NoteReadContext, service: NoteServiceDep
) -> Envelope[NoteDetail]:
    return ok(service.get(ctx, note_id), request_id_of(request))


@router.post(
    "/{note_id}/print",
    response_model=Envelope[PrintData],
    summary="Baskı verisini al (sayaç artar)",
    responses=WRITE_ERRORS,
)
def print_note(
    note_id: int, request: Request, ctx: NotePrintContext, service: NoteServiceDep
) -> Envelope[PrintData]:
    """Her çağrı `print_count`'u 1 artırır ve olay yazar (ilk: `PRINTED`, sonra `REPRINTED`).
    Veri yalnızca belge snapshot'ından gelir; kartlar değişse de baskı aynıdır. İptal edilmiş
    belge basılamaz (`409`). Sayaç, yanıt dönmeden ÖNCE commit edilir."""
    return ok(service.print_note(ctx, note_id), request_id_of(request))


@router.post(
    "/{note_id}/confirm-print",
    response_model=Envelope[NoteEventOut],
    summary="Fiziksel baskıyı onayla",
    responses=WRITE_ERRORS,
)
def confirm_print(
    note_id: int,
    body: ConfirmPrintRequest,
    request: Request,
    ctx: NotePrintContext,
    service: NoteServiceDep,
) -> Envelope[NoteEventOut]:
    return ok(service.confirm_print(ctx, note_id, body.print_count), request_id_of(request))


@router.post(
    "/{note_id}/cancel",
    response_model=Envelope[NoteOut],
    summary="İrsaliyeyi iptal et",
    responses=WRITE_ERRORS,
)
def cancel_note(
    note_id: int,
    body: CancelNoteRequest,
    request: Request,
    ctx: NoteCancelContext,
    service: NoteServiceDep,
) -> Envelope[NoteOut]:
    """Gerekçe zorunlu; `OTHER` ise açıklama da. Sefer `DRAFT`'a döner, numara başka sefere
    verilmez. Teslim edilmiş seferin (D6) ya da aktif faturadaki (`NOTE_ALREADY_INVOICED`)
    irsaliyesi iptal edilemez."""
    return ok(
        service.cancel_note(ctx, note_id, body.reason_code, body.reason_text),
        request_id_of(request),
    )
