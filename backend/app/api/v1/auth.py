"""`/api/v1/auth` uç noktaları. İnce tutulur: iş kuralı yoktur, service'i çağırır (ADR-06).

Giriş iki adımlıdır (2FA, `MFA_ENABLED` açıkken):
    1) POST /login        e-posta + parola  ->  "mfa_required" + challenge_token (kod e-postaya)
    2) POST /mfa/verify   challenge_token + 6 haneli kod  ->  "authenticated" + access_token
       POST /mfa/resend   kod gelmediyse yeniden gönder
MFA kapalıysa /login doğrudan "authenticated" döner.

Oturum:
    POST /refresh   geçerli token ile yeni token (ekran açıkken sessiz yenileme; girişin
                    mutlak üst sınırı SESSION_MAX_HOURS aşılamaz)
    POST /logout    tüm cihazlardan çıkış (açık token'ların hepsi düşer)

E-posta, yanıt döndükten SONRA arka planda gönderilir (`BackgroundTasks`): SMTP yavaşlığı yanıtı
etkilemez ve "e-posta var mı yok mu" süre farkından anlaşılamaz.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Request

from app.api.deps import AuthServiceDep, BearerToken, CurrentContext, EmailSenderDep
from app.core.envelope import Envelope, ok
from app.core.mail import deliver
from app.core.middleware import request_id_of
from app.schemas.auth import (
    LoginAuthenticated,
    LoginData,
    LoginRequest,
    MfaRequired,
    MfaResendData,
    MfaResendRequest,
    MfaVerifyRequest,
    UserOut,
)
from app.schemas.users import MessageData
from app.services.auth_service import LoginResult, MfaPending

router = APIRouter(prefix="/auth", tags=["Kimlik doğrulama"])

# Swagger'da hata yanıtlarının da zarf biçiminde göründüğünü belgeler.
_UNAUTHORIZED: dict[int | str, dict[str, Any]] = {
    401: {"model": Envelope[None], "description": "Kimlik doğrulanamadı."}
}
_INVALID: dict[int | str, dict[str, Any]] = {
    422: {"model": Envelope[None], "description": "İstek geçersiz."}
}


def _authenticated(result: LoginResult) -> LoginAuthenticated:
    return LoginAuthenticated(
        access_token=result.token.access_token,
        expires_in=result.expires_in,
        user=UserOut(
            id=result.user.user_id,
            tenant_id=result.user.tenant_id,
            email=result.user.email,
            full_name=result.user.full_name,
            role=result.user.role,
        ),
    )


@router.post(
    "/login",
    response_model=Envelope[LoginData],
    summary="Giriş yap (1. adım: e-posta + parola)",
    responses={**_UNAUTHORIZED, **_INVALID},
)
def login(
    body: LoginRequest,
    request: Request,
    background: BackgroundTasks,
    service: AuthServiceDep,
    sender: EmailSenderDep,
) -> Envelope[LoginAuthenticated | MfaRequired]:
    """E-posta ve parola ile giriş. Yanıttaki `status` alanına bakın:

    * `authenticated`: giriş tamamlandı, `access_token` hazır. (2 adımlı doğrulama kapalıysa.)
    * `mfa_required`: parola doğru; **e-postanıza 6 haneli kod gönderildi**. `challenge_token`'ı
      saklayıp kodla birlikte `POST /auth/mfa/verify`a gönderin.

    Başarısız girişte (e-posta yok, parola yanlış, hesap pasif) hep aynı `401` ve aynı mesaj
    döner; böylece hangi e-postaların kayıtlı olduğu öğrenilemez.
    """
    result = service.login_with_password(body.email, body.password)
    data: LoginAuthenticated | MfaRequired
    if isinstance(result, MfaPending):
        if result.mail is not None:
            background.add_task(deliver, sender, result.mail)
        data = MfaRequired(
            challenge_token=result.challenge_token,
            expires_in=result.expires_in,
            masked_email=result.masked_email,
        )
    else:
        data = _authenticated(result)
    return ok(data, request_id_of(request))


@router.post(
    "/mfa/verify",
    response_model=Envelope[LoginAuthenticated],
    summary="Giriş yap (2. adım: e-posta kodu)",
    responses={**_UNAUTHORIZED, **_INVALID},
)
def verify_mfa(
    body: MfaVerifyRequest, request: Request, service: AuthServiceDep
) -> Envelope[LoginAuthenticated]:
    """`challenge_token` ve e-postaya gelen 6 haneli kodu doğrular, `access_token` verir.

    Kod 10 dakika geçerli ve tek kullanımlıktır. 5 yanlış denemede kod yanar; yeniden parolayla
    giriş yapmak gerekir. Her hata durumunda aynı `401` döner.
    """
    result = service.verify_mfa(body.challenge_token, body.code)
    return ok(_authenticated(result), request_id_of(request))


@router.post(
    "/mfa/resend",
    response_model=Envelope[MfaResendData],
    summary="Kodu yeniden gönder",
    responses={**_UNAUTHORIZED, **_INVALID},
)
def resend_mfa(
    body: MfaResendRequest,
    request: Request,
    background: BackgroundTasks,
    service: AuthServiceDep,
    sender: EmailSenderDep,
) -> Envelope[MfaResendData]:
    """Kod gelmediyse yenisini gönderir. İki kod arasında 60 sn beklenir ve saatte en fazla 5 kod
    gönderilir; bu durumlarda `sent=false` ve beklenecek süre (`retry_after_seconds`) döner.
    Yeni kod gelince öncekiler geçersiz olur."""
    result = service.resend_mfa(body.challenge_token)
    if result.mail is not None:
        background.add_task(deliver, sender, result.mail)
    data = MfaResendData(sent=result.sent, retry_after_seconds=result.retry_after_seconds)
    return ok(data, request_id_of(request))


@router.get(
    "/me",
    response_model=Envelope[UserOut],
    summary="Giriş yapmış kullanıcı",
    responses=_UNAUTHORIZED,
)
def me(request: Request, ctx: CurrentContext, service: AuthServiceDep) -> Envelope[UserOut]:
    """Token'a ait kullanıcıyı döndürür. Token'ın çalıştığını denemek için kullanılır."""
    return ok(service.get_profile(ctx), request_id_of(request))


@router.post(
    "/refresh",
    response_model=Envelope[LoginAuthenticated],
    summary="Token'ı yenile (sessiz yenileme)",
    responses=_UNAUTHORIZED,
)
def refresh(
    request: Request, token: BearerToken, service: AuthServiceDep
) -> Envelope[LoginAuthenticated]:
    """Geçerli erişim token'ını yenisiyle değiştirir. Ekran açıkken, token süresi dolmadan
    (ör. kalan süre 10 dakikanın altına inince) çağrılır; kullanıcı yeniden kod girmez.

    Yeni token'ın ömrü `expires_in` ile döner. Girişin üst sınırı (varsayılan 10 saat) dolunca,
    çıkış yapılmışsa ya da parola/rol değişmişse `401` döner: kullanıcı yeniden giriş yapar.
    Süresi dolmuş token yenilenemez.
    """
    result = service.refresh(token)
    return ok(_authenticated(result), request_id_of(request))


@router.post(
    "/logout",
    response_model=Envelope[MessageData],
    summary="Çıkış yap (tüm cihazlardan)",
    responses=_UNAUTHORIZED,
)
def logout(request: Request, ctx: CurrentContext, service: AuthServiceDep) -> Envelope[MessageData]:
    """Kullanıcının TÜM açık oturumlarını düşürür (bu cihaz dahil, diğer cihazlar da).

    Ekran token'ı kendi tarafında da silmelidir. Tek cihazdan çıkış yoktur (bilinçli karar).
    """
    service.logout(ctx)
    return ok(MessageData(message="Çıkış yapıldı."), request_id_of(request))
