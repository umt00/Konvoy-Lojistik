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

from app.ai.llm_client import build_llm_client
from app.core.config import Settings, get_settings
from app.core.context import RequestContext
from app.core.db import get_session
from app.core.errors import AppError, ErrorCode
from app.core.mail import EmailSender, sender_from_settings
from app.core.permissions import Permission, permissions_of
from app.core.tenant_scope import bind_tenant
from app.services.ai_service import AiService
from app.services.audit_query_service import AuditQueryService
from app.services.auth_service import AuthService
from app.services.dashboard_service import DashboardService
from app.services.driver_service import DriverService
from app.services.expense_service import ExpenseService
from app.services.invoice_service import InvoiceService
from app.services.ledger_service import LedgerService
from app.services.location_service import LocationService
from app.services.note_series_service import NoteSeriesService
from app.services.note_service import NoteService
from app.services.party_service import PartyService
from app.services.tenant_service import TenantService
from app.services.transport_service import TransportService
from app.services.user_service import UserService
from app.services.vehicle_service import VehicleService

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
    return sender_from_settings(settings)


EmailSenderDep = Annotated[EmailSender, Depends(get_email_sender)]


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


def get_user_service(session: SessionDep, settings: SettingsDep) -> UserService:
    return UserService(session, settings)


UserServiceDep = Annotated[UserService, Depends(get_user_service)]


def get_audit_query_service(session: SessionDep) -> AuditQueryService:
    return AuditQueryService(session)


AuditQueryServiceDep = Annotated[AuditQueryService, Depends(get_audit_query_service)]


def get_bearer_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> str:
    """`Authorization: Bearer ...` başlığındaki ham token. Yoksa 401 (veritabanına dokunmadan)."""
    if credentials is None:
        raise AppError(ErrorCode.UNAUTHORIZED, "Kimlik doğrulaması gerekli.")
    return credentials.credentials


BearerToken = Annotated[str, Depends(get_bearer_token)]


def get_current_context(
    token: BearerToken, service: AuthServiceDep, session: SessionDep
) -> RequestContext:
    """Token'ı doğrular ve isteği yapan kullanıcının bağlamını (id, tenant, rol) döndürür.

    İsteğin Session'ı (FastAPI istek başına tek örnek verir) kullanıcının şirketine bağlanır:
    bu istekteki her sorgu veritabanında da yalnız o şirketi görür (RLS, TEN-03).
    """
    ctx = service.resolve_context(token)
    bind_tenant(session, ctx.tenant_id)
    return ctx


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


# ------------------------------------------------------------------ iş alanı servisleri
# Her yeni servis için: `get_x_service` + `XServiceDep` (servisler birbirinin repository'sini değil
# service'ini çağırır, ADR-06).


def get_party_service(session: SessionDep) -> PartyService:
    return PartyService(session)


def get_location_service(session: SessionDep) -> LocationService:
    return LocationService(session)


def get_vehicle_service(session: SessionDep) -> VehicleService:
    return VehicleService(session)


def get_driver_service(session: SessionDep) -> DriverService:
    return DriverService(session)


def get_note_series_service(session: SessionDep) -> NoteSeriesService:
    return NoteSeriesService(session)


def get_tenant_service(session: SessionDep) -> TenantService:
    return TenantService(session)


def get_transport_service(session: SessionDep) -> TransportService:
    return TransportService(session)


def get_note_service(session: SessionDep) -> NoteService:
    return NoteService(session)


def get_dashboard_service(session: SessionDep) -> DashboardService:
    return DashboardService(session)


DashboardServiceDep = Annotated[DashboardService, Depends(get_dashboard_service)]


def get_ai_service(session: SessionDep, settings: SettingsDep) -> AiService:
    """Ana düğme ve anahtar ayarlardan okunur; anahtar boşsa hizmete HİÇ bağlanılmaz."""
    return AiService(session, enabled=settings.ai_enabled, llm=build_llm_client(settings))


AiServiceDep = Annotated[AiService, Depends(get_ai_service)]


def get_expense_service(session: SessionDep) -> ExpenseService:
    return ExpenseService(session)


ExpenseServiceDep = Annotated[ExpenseService, Depends(get_expense_service)]


def get_invoice_service(session: SessionDep) -> InvoiceService:
    return InvoiceService(session)


InvoiceServiceDep = Annotated[InvoiceService, Depends(get_invoice_service)]


def get_ledger_service(session: SessionDep) -> LedgerService:
    return LedgerService(session)


LedgerServiceDep = Annotated[LedgerService, Depends(get_ledger_service)]
PartyServiceDep = Annotated[PartyService, Depends(get_party_service)]
LocationServiceDep = Annotated[LocationService, Depends(get_location_service)]
NoteServiceDep = Annotated[NoteService, Depends(get_note_service)]
TransportServiceDep = Annotated[TransportService, Depends(get_transport_service)]
TenantServiceDep = Annotated[TenantService, Depends(get_tenant_service)]
VehicleServiceDep = Annotated[VehicleService, Depends(get_vehicle_service)]
DriverServiceDep = Annotated[DriverService, Depends(get_driver_service)]
NoteSeriesServiceDep = Annotated[NoteSeriesService, Depends(get_note_series_service)]

# Sık kullanılan izin bağlamları (bir izne sahip değilse 403)
MasterReadContext = Annotated[RequestContext, Depends(require_permission(Permission.MASTER_READ))]
MasterWriteContext = Annotated[RequestContext, Depends(require_permission(Permission.MASTER_WRITE))]
SeriesManageContext = Annotated[
    RequestContext, Depends(require_permission(Permission.SERIES_MANAGE))
]
TransportReadContext = Annotated[
    RequestContext, Depends(require_permission(Permission.TRANSPORT_READ))
]
TransportManageContext = Annotated[
    RequestContext, Depends(require_permission(Permission.TRANSPORT_MANAGE))
]
InvoiceReadContext = Annotated[RequestContext, Depends(require_permission(Permission.INVOICE_READ))]
InvoiceWriteContext = Annotated[
    RequestContext, Depends(require_permission(Permission.INVOICE_WRITE))
]
LedgerReadContext = Annotated[RequestContext, Depends(require_permission(Permission.LEDGER_READ))]
LedgerWriteContext = Annotated[RequestContext, Depends(require_permission(Permission.LEDGER_WRITE))]
LedgerOpeningContext = Annotated[
    RequestContext, Depends(require_permission(Permission.LEDGER_OPENING))
]
ExpenseReadContext = Annotated[RequestContext, Depends(require_permission(Permission.EXPENSE_READ))]
ExpenseWriteContext = Annotated[
    RequestContext, Depends(require_permission(Permission.EXPENSE_WRITE))
]
AiUseContext = Annotated[RequestContext, Depends(require_permission(Permission.AI_USE))]
NoteReadContext = TransportReadContext
NotePrintContext = Annotated[RequestContext, Depends(require_permission(Permission.NOTE_PRINT))]
NoteCancelContext = Annotated[RequestContext, Depends(require_permission(Permission.NOTE_CANCEL))]
TransportWriteContext = Annotated[
    RequestContext, Depends(require_permission(Permission.TRANSPORT_WRITE))
]
