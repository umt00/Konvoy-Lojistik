"""`/api/v1/auth`: HERKESE AÇIK hesap uç noktaları (davet kabulü, parola sıfırlama).

Bu uç noktalar giriş gerektirmez; çünkü çağıran kişi henüz parola belirleyemiyor ya da unutmuş.
Güvenlik,
bağlantıdaki 256 bit rastgele tek kullanımlık anahtara dayanır. Hiçbiri hesabın var olup olmadığını
sızdırmaz: "parolamı unuttum" her zaman aynı yanıtı verir; geçersiz bağlantıların hepsi aynı hatayı
verir.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Request

from app.api.deps import EmailSenderDep, UserServiceDep
from app.core.envelope import Envelope, ok
from app.core.mail import deliver
from app.core.middleware import request_id_of
from app.schemas.users import (
    AcceptInviteRequest,
    ForgotPasswordRequest,
    MessageData,
    PasswordSetData,
    ResetPasswordRequest,
)

router = APIRouter(prefix="/auth", tags=["Hesap (davet ve parola)"])

# Hesap var olsa da olmasa da AYNI mesaj döner.
FORGOT_PASSWORD_MESSAGE = "E-posta adresi kayıtlıysa parola sıfırlama bağlantısı gönderildi."

_ERRORS: dict[int | str, dict[str, Any]] = {
    422: {"model": Envelope[None], "description": "Bağlantı geçersiz ya da parola kurala uymuyor."}
}


@router.post(
    "/accept-invite",
    response_model=Envelope[PasswordSetData],
    summary="Daveti kabul et ve parolanı belirle",
    responses=_ERRORS,
)
def accept_invite(
    body: AcceptInviteRequest, request: Request, service: UserServiceDep
) -> Envelope[PasswordSetData]:
    """Davet bağlantısındaki anahtarla KENDİ parolanızı belirler ve hesabı etkinleştirir.

    Sonraki adım normal giriştir (e-posta + parola, ardından e-postaya gelen kod). Parola en az 10
    karakter olmalı. Parola kurala uymazsa bağlantı TÜKETİLMEZ; tekrar deneyebilirsiniz.
    """
    service.accept_invite(body.token, body.password)
    return ok(PasswordSetData(), request_id_of(request))


@router.post(
    "/forgot-password",
    response_model=Envelope[MessageData],
    summary="Parolamı unuttum",
    responses=_ERRORS,
)
def forgot_password(
    body: ForgotPasswordRequest,
    request: Request,
    background: BackgroundTasks,
    service: UserServiceDep,
    sender: EmailSenderDep,
) -> Envelope[MessageData]:
    """Kayıtlı e-postaya parola sıfırlama bağlantısı gönderir.

    Hesap olsun olmasın HER ZAMAN aynı yanıt döner (hesapların varlığı öğrenilemesin). Bağlantı 30
    dakika
    geçerlidir; aynı hesaba 60 sn'de bir, saatte en fazla 5 bağlantı gönderilir.
    """
    mail = service.request_password_reset(body.email)
    if mail is not None:
        background.add_task(deliver, sender, mail)
    return ok(MessageData(message=FORGOT_PASSWORD_MESSAGE), request_id_of(request))


@router.post(
    "/reset-password",
    response_model=Envelope[PasswordSetData],
    summary="Sıfırlama bağlantısıyla yeni parola belirle",
    responses=_ERRORS,
)
def reset_password(
    body: ResetPasswordRequest, request: Request, service: UserServiceDep
) -> Envelope[PasswordSetData]:
    """Sıfırlama anahtarıyla yeni parola belirler. Bekleyen giriş kodları iptal olur."""
    service.reset_password(body.token, body.password)
    return ok(PasswordSetData(), request_id_of(request))
