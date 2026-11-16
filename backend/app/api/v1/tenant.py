"""`/api/v1/tenant`: şirket profili ve logosu.

Giriş sonrası arayüz firma adını, adresini ve logosunu buradan alır. Okuma her giriş yapmış
kullanıcıya açıktır; yazma `user:manage` ister (varsayılan yalnız ADMIN).

Logo bir `<img src>` ile DOĞRUDAN yüklenemez: tarayıcı o isteğe `Authorization` başlığı eklemez.
Arayüz `fetch` ile (token'lı) alıp `URL.createObjectURL` ile gösterir.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response
from starlette.concurrency import run_in_threadpool

from app.api.deps import CurrentContext, TenantServiceDep, require_permission
from app.api.v1._common import READ_ERRORS, WRITE_ERRORS
from app.core.context import RequestContext
from app.core.envelope import Envelope, ok
from app.core.errors import AppError, ErrorCode
from app.core.logo import MAX_LOGO_BYTES
from app.core.middleware import request_id_of
from app.core.permissions import Permission
from app.schemas.tenant import TenantProfile, TenantUpdate
from app.services.tenant_service import parse_logo_content_type

router = APIRouter(prefix="/tenant", tags=["Şirket profili"])

TenantAdminContext = Annotated[RequestContext, Depends(require_permission(Permission.USER_MANAGE))]

# Servis edilen logo bir tarayıcıda çizilir: dosya zararlı olsa bile kod çalıştıramasın diye
# sandbox + nosniff (savunma derinliği; asıl doğrulama core/logo.py'de).
_LOGO_HEADERS = {
    "Cache-Control": "private, no-cache",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
    "Content-Disposition": "inline",
}

_TOO_LARGE = AppError(ErrorCode.VALIDATION_ERROR, "Logo en çok 512 KB olabilir.")


@router.get(
    "", response_model=Envelope[TenantProfile], summary="Şirket profili", responses=READ_ERRORS
)
def get_tenant(
    request: Request, ctx: CurrentContext, service: TenantServiceDep
) -> Envelope[TenantProfile]:
    """Unvan, vergi bilgileri, adres, varsayılan KDV/tevkifat oranları ve logo var mı."""
    return ok(service.get_profile(ctx), request_id_of(request))


@router.patch(
    "",
    response_model=Envelope[TenantProfile],
    summary="Şirket profilini güncelle",
    responses=WRITE_ERRORS,
)
def update_tenant(
    body: TenantUpdate, request: Request, ctx: TenantAdminContext, service: TenantServiceDep
) -> Envelope[TenantProfile]:
    """Gönderilmeyen alan değişmez. `code` ve `is_active` değiştirilemez.

    Yeni değerler SONRA düzenlenen irsaliyelere yansır; basılmış irsaliyeler snapshot'tır ve
    değişmez (ADR-02).
    """
    return ok(service.update_profile(ctx, body), request_id_of(request))


@router.get(
    "/logo",
    summary="Logoyu indir",
    responses={
        **READ_ERRORS,
        200: {"description": "Logo dosyası.", "content": {"image/*": {}}},
        304: {"description": "Değişmedi (If-None-Match)."},
    },
    response_class=Response,
)
def get_logo(
    ctx: CurrentContext,
    service: TenantServiceDep,
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    """Ham görüntü (PNG/JPEG/SVG). `ETag` ile önbellek doğrulaması desteklenir."""
    logo = service.get_logo(ctx)
    headers = {**_LOGO_HEADERS, "ETag": logo.etag}
    if if_none_match is not None and logo.etag in {t.strip() for t in if_none_match.split(",")}:
        return Response(status_code=304, headers=headers)
    return Response(content=logo.data, media_type=logo.content_type, headers=headers)


@router.post(
    "/logo",
    response_model=Envelope[TenantProfile],
    summary="Logo yükle",
    responses=WRITE_ERRORS,
    openapi_extra={
        "requestBody": {
            "required": True,
            "description": "Ham dosya gövdesi (multipart DEĞİL). En çok 512 KB.",
            "content": {
                media: {"schema": {"type": "string", "format": "binary"}}
                for media in ("image/png", "image/jpeg", "image/svg+xml")
            },
        }
    },
)
async def upload_logo(
    request: Request, ctx: TenantAdminContext, service: TenantServiceDep
) -> Envelope[TenantProfile]:
    """Logoyu ham gövde olarak yükler: `Content-Type: image/png | image/jpeg | image/svg+xml`.

    PNG/JPEG'de dosya imzası ve piksel boyutu, SVG'de script/olay işleyicisi/harici kaynak/DOCTYPE
    kontrol edilir. Kontrol geçmezse 422.

    NOT: bu, ADR-01'in tek `async` istisnasıdır. Gövde akış halinde okunur ve 512 KB aşıldığı anda
    kesilir (büyük dosya belleğe alınmaz); `def` uç noktada gövde akışı okunamaz. Veritabanı işi
    iş parçacığı havuzunda çalışır.
    """
    content_type = parse_logo_content_type(request.headers.get("content-type"))  # gövdeden ÖNCE
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_LOGO_BYTES:
        raise _TOO_LARGE

    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_LOGO_BYTES:
            raise _TOO_LARGE  # gerisini okumadan kes
        chunks.append(chunk)

    profile = await run_in_threadpool(service.set_logo, ctx, content_type, b"".join(chunks))
    return ok(profile, request_id_of(request))


@router.delete(
    "/logo", response_model=Envelope[TenantProfile], summary="Logoyu kaldır", responses=WRITE_ERRORS
)
def delete_logo(
    request: Request, ctx: TenantAdminContext, service: TenantServiceDep
) -> Envelope[TenantProfile]:
    """Logoyu kaldırır. Zaten yoksa da 200 döner (idempotent)."""
    return ok(service.clear_logo(ctx), request_id_of(request))
