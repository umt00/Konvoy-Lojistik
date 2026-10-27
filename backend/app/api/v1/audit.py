"""`/api/v1/audit-log`: değişmez denetim kaydını okuma (`audit:read` izni; varsayılan ADMIN).

Kullanıcı yalnızca KENDİ şirketinin kayıtlarını görür. Kayıtlar yazılmaz/silinmez; yazma
servislerin içinde, iş işlemiyle aynı transaction'da yapılır (ADR-14).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import AuditQueryServiceDep, require_permission
from app.core.context import RequestContext
from app.core.envelope import Envelope, Meta
from app.core.middleware import request_id_of
from app.core.permissions import Permission
from app.repositories.audit_log_repository import AuditFilter
from app.schemas.audit import AuditEntryOut

router = APIRouter(prefix="/audit-log", tags=["Denetim kaydı"])

AuditReader = Annotated[RequestContext, Depends(require_permission(Permission.AUDIT_READ))]

_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": Envelope[None], "description": "Giriş gerekli."},
    403: {"model": Envelope[None], "description": "Denetim kaydını okuma izni (audit:read) yok."},
    422: {"model": Envelope[None], "description": "İstek geçersiz."},
}


@router.get(
    "",
    response_model=Envelope[list[AuditEntryOut]],
    summary="Denetim kaydı",
    responses=_ERRORS,
)
def list_audit_log(
    request: Request,
    ctx: AuditReader,
    service: AuditQueryServiceDep,
    actor_user_id: Annotated[int | None, Query(description="İşlemi yapan kullanıcı.")] = None,
    entity_type: Annotated[str | None, Query(max_length=50, description="Örn. user.")] = None,
    entity_id: Annotated[int | None, Query(description="Kaydın numarası.")] = None,
    action: Annotated[str | None, Query(max_length=50, description="Örn. USER_INVITED.")] = None,
    since: Annotated[datetime | None, Query(description="Bu andan itibaren (UTC).")] = None,
    until: Annotated[datetime | None, Query(description="Bu andan önce (UTC).")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> Envelope[list[AuditEntryOut]]:
    """Kim, ne zaman, neyi değiştirdi: yeniden eskiye sıralı, sayfalı.

    Kişi ayrılsa ya da e-postası değişse de kayıttaki ad/e-posta işlem anındaki değeridir.
    """
    criteria = AuditFilter(
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        since=_naive_utc(since),
        until=_naive_utc(until),
    )
    entries, total = service.search(ctx, criteria, page=page, page_size=page_size)
    return Envelope[list[AuditEntryOut]](
        success=True,
        data=entries,
        meta=Meta(request_id=request_id_of(request), page=page, page_size=page_size, total=total),
    )


def _naive_utc(value: datetime | None) -> datetime | None:
    """DATETIME2 saat dilimsiz UTC saklar; saat dilimli girdi UTC'ye çevrilip dilimi atılır."""
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)
