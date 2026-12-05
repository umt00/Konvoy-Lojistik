"""Merkezi hata yönetimi (CLAUDE.md: "structured, predictable error responses").

Uygulamanın her yerinde hata `AppError(ErrorCode.X, "Türkçe mesaj")` ile fırlatılır; burada
kayıtlı yakalayıcılar bunu standart yanıt zarfına (ADR-10) çevirir. Böylece endpoint'lerde
dağınık `try/except` bloğu olmaz ve arayüz her hatada aynı biçimi görür.

Hata kodları PROJECT_SOURCE §9.3'teki SABİT listedir. Arayüz metni `code`'a göre seçer, bu
yüzden kodlar sonradan sessizce değiştirilmez/eklenmez. Tek bilinçli genişleme:
`IDEMPOTENCY_KEY_REUSED` (OQ-19; spec §9.3 tablosunda da yer alır).
"""

from __future__ import annotations

import contextlib
import logging
import traceback
from enum import StrEnum

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.envelope import ErrorDetail, fail
from app.core.middleware import request_id_of

logger = logging.getLogger("app.errors")


class ErrorCode(StrEnum):
    """Bölüm 9.3: hata kodu -> HTTP durumu eşlemesi aşağıdaki `HTTP_STATUS` içindedir."""

    UNAUTHORIZED = "UNAUTHORIZED"  # token yok/geçersiz, ya da giriş bilgisi hatalı
    FORBIDDEN = "FORBIDDEN"  # giriş yapılmış ama rol yetkisiz
    NOT_FOUND = "NOT_FOUND"  # kayıt yok VEYA başka tenant'a ait (varlığı sızdırılmaz)
    VALIDATION_ERROR = "VALIDATION_ERROR"
    INVALID_STATE_TRANSITION = "INVALID_STATE_TRANSITION"
    NOTE_ALREADY_ISSUED = "NOTE_ALREADY_ISSUED"
    NOTE_ALREADY_INVOICED = "NOTE_ALREADY_INVOICED"
    SERIES_NOT_SELECTED = "SERIES_NOT_SELECTED"
    SERIES_EXHAUSTED = "SERIES_EXHAUSTED"
    CUSTOMER_MISMATCH = "CUSTOMER_MISMATCH"
    CONCURRENT_MODIFICATION = "CONCURRENT_MODIFICATION"
    # OQ-19: aynı Idempotency-Key başka bir seferle yeniden kullanıldı (ilk belge DÖNMEZ).
    IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
    # Paket sınırları (015): sözleşmedeki kullanıcı/yönetici sayısı doldu. Yönetici kendi başına
    # aşamaz; sınırı biz değiştiririz.
    USER_LIMIT_REACHED = "USER_LIMIT_REACHED"
    ADMIN_LIMIT_REACHED = "ADMIN_LIMIT_REACHED"
    RATE_LIMITED = "RATE_LIMITED"  # çok fazla hatalı deneme; Retry-After başlığı süreyi verir
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"  # istek gövdesi sınırı aştı (MAX_REQUEST_BODY_BYTES)
    INTERNAL_ERROR = "INTERNAL_ERROR"


HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.VALIDATION_ERROR: 422,
    ErrorCode.INVALID_STATE_TRANSITION: 409,
    ErrorCode.NOTE_ALREADY_ISSUED: 409,
    ErrorCode.NOTE_ALREADY_INVOICED: 409,
    ErrorCode.SERIES_NOT_SELECTED: 422,
    ErrorCode.SERIES_EXHAUSTED: 409,
    ErrorCode.CUSTOMER_MISMATCH: 422,
    ErrorCode.CONCURRENT_MODIFICATION: 409,
    ErrorCode.IDEMPOTENCY_KEY_REUSED: 409,
    ErrorCode.USER_LIMIT_REACHED: 409,
    ErrorCode.ADMIN_LIMIT_REACHED: 409,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.PAYLOAD_TOO_LARGE: 413,
    ErrorCode.INTERNAL_ERROR: 500,
}


PAYLOAD_TOO_LARGE_MESSAGE = "İstek gövdesi çok büyük."


class AppError(Exception):
    """Beklenen (iş kuralı / yetki / doğrulama) hata. Mesaj kullanıcıya gösterilebilir."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        details: list[ErrorDetail] | None = None,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        # Yalnızca RATE_LIMITED için: istemci ne kadar beklemesi gerektiğini bilsin.
        self.retry_after_seconds = retry_after_seconds

    @property
    def status_code(self) -> int:
        return HTTP_STATUS[self.code]


def _respond(
    request: Request,
    code: ErrorCode,
    message: str,
    details: list[ErrorDetail] | None = None,
    retry_after_seconds: int | None = None,
) -> JSONResponse:
    body = fail(code.value, message, request_id_of(request), details)
    headers = {"WWW-Authenticate": "Bearer"} if code is ErrorCode.UNAUTHORIZED else None
    if retry_after_seconds is not None:
        headers = {**(headers or {}), "Retry-After": str(max(retry_after_seconds, 1))}
    return JSONResponse(
        status_code=HTTP_STATUS[code],
        content=body.model_dump(mode="json"),
        headers=headers,
    )


async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    return _respond(request, exc.code, exc.message, exc.details, exc.retry_after_seconds)


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Pydantic hata sözlüğündeki "input" alanını KASITLI olarak almıyoruz: giriş isteğinde
    # kullanıcının yazdığı parola burada geri yansıtılabilirdi.
    details = [
        ErrorDetail(
            field=".".join(str(part) for part in error["loc"] if part != "body"),
            rule=str(error["type"]),
        )
        for error in exc.errors()
    ]
    return _respond(request, ErrorCode.VALIDATION_ERROR, "İstek geçersiz.", details)


async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """FastAPI/Starlette'in kendi ürettiği HTTP hatalarını (yol yok, yöntem yanlış...) çevirir."""
    if exc.status_code == 401:
        return _respond(request, ErrorCode.UNAUTHORIZED, "Kimlik doğrulaması gerekli.")
    if exc.status_code == 403:
        return _respond(request, ErrorCode.FORBIDDEN, "Bu işlem için yetkiniz yok.")
    if exc.status_code == 404:
        return _respond(request, ErrorCode.NOT_FOUND, "Kayıt bulunamadı.")
    if exc.status_code == 413:
        return _respond(request, ErrorCode.PAYLOAD_TOO_LARGE, PAYLOAD_TOO_LARGE_MESSAGE)
    if exc.status_code >= 500:
        return _respond(request, ErrorCode.INTERNAL_ERROR, "Beklenmeyen bir hata oluştu.")
    return _respond(request, ErrorCode.VALIDATION_ERROR, "İstek geçersiz.")


# Bu yakalayıcının logladığı istisnaya konan işaret. Starlette istisnayı yanıt gönderildikten sonra
# sunucunun da loglaması için YENİDEN fırlatır; uvicorn'un kopyası (ham mesajıyla) filtrede düşer.
LOGGED_MARK = "_konvoy_logged"


def log_unhandled(exc: BaseException, request_id: str | None) -> None:
    """Beklenmeyen hatayı loglar. Veritabanı hatasında mesaj metni YAZILMAZ (OBS-02, PRIV-03)."""
    from app.core.db_errors import describe_db_error, find_db_error  # döngüsel içe aktarma

    db_error = find_db_error(exc)
    if db_error is None:
        logger.exception("beklenmeyen hata request_id=%s", request_id, exc_info=exc)
    else:
        # Nerede oldu (dosya:satır) yazılır, ne içerdiği (sürücü mesajı) yazılmaz.
        where = "".join(traceback.format_list(traceback.extract_tb(exc.__traceback__)))
        logger.error(
            "beklenmeyen veritabanı hatası request_id=%s %s\n%s",
            request_id,
            describe_db_error(db_error),
            where.rstrip(),
        )
    # __slots__ kullanan nadir istisnaya işaret konamaz; o durumda yalnızca kopya loglanır.
    with contextlib.suppress(AttributeError):
        setattr(exc, LOGGED_MARK, True)


class AlreadyLoggedFilter(logging.Filter):
    """Bizim zaten (güvenli biçimde) logladığımız istisnanın sunucu kopyasını düşürür."""

    def filter(self, record: logging.LogRecord) -> bool:
        exc = record.exc_info[1] if record.exc_info else None
        return not (exc is not None and getattr(exc, LOGGED_MARK, False))


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    # Ayrıntı (stack trace) yalnızca sunucu log'una yazılır, istemciye ASLA dönmez.
    log_unhandled(exc, request_id_of(request))
    return _respond(request, ErrorCode.INTERNAL_ERROR, "Beklenmeyen bir hata oluştu.")


def register_exception_handlers(app: FastAPI) -> None:
    """Yakalayıcıları uygulamaya kaydeder. `create_app()` içinde bir kez çağrılır."""
    app.add_exception_handler(AppError, app_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, validation_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, unhandled_exception_handler)
    # Sunucunun (uvicorn) "Exception in ASGI application" kopyası: ham mesaj log'a düşmesin.
    server_logger = logging.getLogger("uvicorn.error")
    if not any(isinstance(f, AlreadyLoggedFilter) for f in server_logger.filters):
        server_logger.addFilter(AlreadyLoggedFilter())
