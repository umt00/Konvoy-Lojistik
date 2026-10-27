"""Uç noktaların ortak bağımlılıkları (FastAPI `Depends`).

Kimlik doğrulama burada toplanır; uç noktalar yalnızca `CurrentContext` ister ve
"kim?" sorusunun nasıl cevaplandığını bilmez.

BR-SEC-01: giriş (login) ve /health dışındaki HER uç nokta `CurrentContext` (ya da
`require_permission`) kullanmalıdır. Yeni bir router eklerken bunu router seviyesinde verin:

    router = APIRouter(dependencies=[Depends(get_current_context)])
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.context import RequestContext
from app.core.db import get_session
from app.core.errors import AppError, ErrorCode
from app.core.mail import EmailSender, build_email_sender
from app.core.permissions import Permission, permissions_of
from app.services.audit_query_service import AuditQueryService
from app.services.auth_service import AuthService
from app.services.user_service import UserService

# auto_error=False: eksik/yanlış başlıkta FastAPI'nin kendi (zarf dışı) hatası yerine,
# aşağıda kendi standart 401 yanıtımızı veririz. Şema OpenAPI'ye girer; Swagger'da
# "Authorize" düğmesi çıkar ve token yapıştırılır.
bearer_scheme = HTTPBearer(
    auto_error=False,
    description="`POST /api/v1/auth/login` ile alınan access_token değerini yapıştırın.",
)

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_auth_service(session: SessionDep, settings: SettingsDep) -> AuthService:
    return AuthService(session, settings)


def get_email_sender(settings: SettingsDep) -> EmailSender:
    """Doğrulama kodlarını gönderecek e-posta göndericisi. Testlerde sahtesiyle değiştirilir."""
    return build_email_sender(
        host=settings.smtp_host,
        port=settings.smtp_port,
        security=settings.smtp_security,
        username=settings.smtp_username,
        password=settings.smtp_password.get_secret_value(),
        mail_from=settings.mail_from,
    )


EmailSenderDep = Annotated[EmailSender, Depends(get_email_sender)]


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


def get_user_service(session: SessionDep, settings: SettingsDep) -> UserService:
    return UserService(session, settings)


UserServiceDep = Annotated[UserService, Depends(get_user_service)]


def get_audit_query_service(session: SessionDep) -> AuditQueryService:
    return AuditQueryService(session)


AuditQueryServiceDep = Annotated[AuditQueryService, Depends(get_audit_query_service)]


def get_current_context(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    service: AuthServiceDep,
) -> RequestContext:
    """Token'ı doğrular ve isteği yapan kullanıcının bağlamını (id, tenant, rol) döndürür."""
    if credentials is None:
        raise AppError(ErrorCode.UNAUTHORIZED, "Kimlik doğrulaması gerekli.")
    return service.resolve_context(credentials.credentials)


CurrentContext = Annotated[RequestContext, Depends(get_current_context)]


def require_permission(permission: Permission) -> Callable[[RequestContext], RequestContext]:
    """Yalnızca verilen izne sahip rolleri geçiren bağımlılık üretir (BR-SEC-03).

    Uç noktalar rol değil İZİN ister; hangi rolün hangi izne sahip olduğu core/permissions.py'dedir.
    Kullanım:  `ctx: Annotated[RequestContext, Depends(require_permission(Permission.USER_MANAGE))]`
    """

    def checker(ctx: CurrentContext) -> RequestContext:
        if permission not in permissions_of(ctx.role):
            raise AppError(ErrorCode.FORBIDDEN, "Bu işlem için yetkiniz yok.")
        return ctx

    return checker
