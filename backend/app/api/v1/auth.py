"""`/api/v1/auth` uç noktaları. İnce tutulur: iş kuralı yoktur, service'i çağırır (ADR-06)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from app.api.deps import AuthServiceDep, CurrentContext
from app.core.envelope import Envelope, ok
from app.core.middleware import request_id_of
from app.schemas.auth import LoginData, LoginRequest, UserOut

router = APIRouter(prefix="/auth", tags=["Kimlik doğrulama"])

# Swagger'da hata yanıtlarının da zarf biçiminde göründüğünü belgeler.
_UNAUTHORIZED: dict[int | str, dict[str, Any]] = {
    401: {"model": Envelope[None], "description": "Kimlik doğrulanamadı."}
}


@router.post(
    "/login",
    response_model=Envelope[LoginData],
    summary="Giriş yap",
    responses={**_UNAUTHORIZED, 422: {"model": Envelope[None], "description": "İstek geçersiz."}},
)
def login(body: LoginRequest, request: Request, service: AuthServiceDep) -> Envelope[LoginData]:
    """E-posta ve parola ile giriş yapar, JWT erişim token'ı döndürür.

    Dönen `access_token`, korumalı uç noktalarda `Authorization: Bearer <token>` başlığıyla
    gönderilir. Swagger'da sağ üstteki **Authorize** düğmesine yapıştırın.

    Başarısız girişte (e-posta yok, parola yanlış, hesap pasif) hep aynı `401` ve aynı mesaj
    döner; böylece hangi e-postaların kayıtlı olduğu öğrenilemez.
    """
    result = service.login_with_password(body.email, body.password)
    data = LoginData(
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
