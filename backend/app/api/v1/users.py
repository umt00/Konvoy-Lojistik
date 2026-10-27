"""`/api/v1/users`: şirket yöneticisinin çalışanları yönetmesi (davet, liste, pasifleştirme, rol).

`user:manage` izni gerekir (varsayılan: ADMIN rolü; BR-SEC-03). Yönetici YALNIZCA kendi şirketinin
kullanıcılarını görür/yönetir; başka şirketin kullanıcı numarası verilirse 404 döner (varlığı
sızdırılmaz). Davet e-postası, yanıt döndükten sonra arka planda gönderilir. İş kuralları
UserService'tedir; burası ince tutulur (ADR-06).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Request

from app.api.deps import EmailSenderDep, UserServiceDep, require_permission
from app.core.context import RequestContext
from app.core.envelope import Envelope, ok
from app.core.mail import deliver
from app.core.middleware import request_id_of
from app.core.permissions import Permission
from app.schemas.users import InviteResultData, RoleChangeRequest, UserInviteRequest, UserSummary
from app.services.user_service import InviteOutcome

router = APIRouter(prefix="/users", tags=["Kullanıcılar (yönetici)"])

AdminContext = Annotated[RequestContext, Depends(require_permission(Permission.USER_MANAGE))]

_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": Envelope[None], "description": "Giriş gerekli."},
    403: {"model": Envelope[None], "description": "Kullanıcı yönetme izni (user:manage) yok."},
    404: {"model": Envelope[None], "description": "Kullanıcı yok (ya da başka şirkete ait)."},
    409: {"model": Envelope[None], "description": "Bu durumda yapılamaz."},
    422: {"model": Envelope[None], "description": "İstek geçersiz."},
}


def _invite_data(outcome: InviteOutcome) -> InviteResultData:
    return InviteResultData(
        user=outcome.user,
        sent=outcome.mail is not None,
        retry_after_seconds=outcome.retry_after_seconds,
    )


@router.post(
    "",
    status_code=201,
    response_model=Envelope[InviteResultData],
    summary="Çalışan davet et",
    responses=_ERRORS,
)
def invite_user(
    body: UserInviteRequest,
    request: Request,
    background: BackgroundTasks,
    ctx: AdminContext,
    service: UserServiceDep,
    sender: EmailSenderDep,
) -> Envelope[InviteResultData]:
    """Şirkete yeni çalışan ekler (pasif) ve ona davet e-postası gönderir.

    Kişi e-postadaki bağlantıdan **kendi parolasını belirler**; siz parolayı bilmezsiniz. Davet 48
    saat
    geçerlidir. E-posta başka bir hesapta kullanılıyorsa (aynı ya da başka şirket) aynı genel hata
    döner.
    """
    outcome = service.invite_user(
        ctx, email=body.email, full_name=body.full_name, role=body.role
    )
    if outcome.mail is not None:
        background.add_task(deliver, sender, outcome.mail)
    return ok(_invite_data(outcome), request_id_of(request))


@router.get(
    "",
    response_model=Envelope[list[UserSummary]],
    summary="Şirket kullanıcıları",
    responses=_ERRORS,
)
def list_users(
    request: Request, ctx: AdminContext, service: UserServiceDep
) -> Envelope[list[UserSummary]]:
    """Kendi şirketinizin kullanıcıları. Durum: `active`, `invited` (davet bekliyor), `inactive`."""
    return ok(service.list_users(ctx), request_id_of(request))


@router.post(
    "/{user_id}/resend-invite",
    response_model=Envelope[InviteResultData],
    summary="Daveti yeniden gönder",
    responses=_ERRORS,
)
def resend_invite(
    user_id: int,
    request: Request,
    background: BackgroundTasks,
    ctx: AdminContext,
    service: UserServiceDep,
    sender: EmailSenderDep,
) -> Envelope[InviteResultData]:
    """Davet bekleyen kullanıcıya yeni bağlantı gönderir (eski bağlantı geçersiz olur).

    İki davet arasında 60 sn beklenir ve saatte en fazla 5 davet gönderilir; bu durumlarda
    `sent=false`
    ve beklenecek süre döner.
    """
    outcome = service.resend_invite(ctx, user_id)
    if outcome.mail is not None:
        background.add_task(deliver, sender, outcome.mail)
    return ok(_invite_data(outcome), request_id_of(request))


@router.post(
    "/{user_id}/deactivate",
    response_model=Envelope[UserSummary],
    summary="Kullanıcıyı pasifleştir",
    responses=_ERRORS,
)
def deactivate_user(
    user_id: int, request: Request, ctx: AdminContext, service: UserServiceDep
) -> Envelope[UserSummary]:
    """Kullanıcının girişini kapatır (silmez). Bekleyen davet/sıfırlama bağlantıları iptal olur.

    Kendinizi ve şirketin son yöneticisini pasifleştiremezsiniz.
    """
    return ok(service.set_user_active(ctx, user_id, False), request_id_of(request))


@router.post(
    "/{user_id}/activate",
    response_model=Envelope[UserSummary],
    summary="Kullanıcıyı yeniden etkinleştir",
    responses=_ERRORS,
)
def activate_user(
    user_id: int, request: Request, ctx: AdminContext, service: UserServiceDep
) -> Envelope[UserSummary]:
    """Pasifleştirilmiş kullanıcının girişini açar. Davet bekleyen kullanıcı etkinleştirilemez."""
    return ok(service.set_user_active(ctx, user_id, True), request_id_of(request))


@router.patch(
    "/{user_id}/role",
    response_model=Envelope[UserSummary],
    summary="Kullanıcının rolünü değiştir",
    responses=_ERRORS,
)
def change_role(
    user_id: int,
    body: RoleChangeRequest,
    request: Request,
    ctx: AdminContext,
    service: UserServiceDep,
) -> Envelope[UserSummary]:
    """Rolü değiştirir. Kişinin açık oturumları kapanır (yeniden giriş gerekir).

    Kendi rolünüzü ve şirketin son yöneticisinin rolünü değiştiremezsiniz. Değişiklik denetim
    kaydına yazılır.
    """
    return ok(service.change_user_role(ctx, user_id, body.role), request_id_of(request))

