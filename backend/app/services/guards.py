"""Servis katmanı ortak korumaları (BR-SEC-03: izin ikinci kez serviste doğrulanır)."""

from __future__ import annotations

from app.core.context import RequestContext
from app.core.errors import AppError, ErrorCode
from app.core.permissions import Permission, permissions_of


def require(ctx: RequestContext, permission: Permission) -> None:
    """Endpoint zaten kontrol eder; servis de doğrular (ikinci savunma, BR-SEC-03)."""
    if permission not in permissions_of(ctx.role):
        raise AppError(ErrorCode.FORBIDDEN, "Bu işlem için yetkiniz yok.")


def not_found(what: str) -> AppError:
    """Kayıt yok VEYA başka şirkete ait: ikisi AYNI yanıtı verir (varlık sızdırılmaz, BR-SEC-02)."""
    return AppError(ErrorCode.NOT_FOUND, f"{what} bulunamadı.")
