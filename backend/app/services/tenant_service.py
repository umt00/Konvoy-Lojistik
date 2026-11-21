"""Şirket profili ve logo. İş kuralları burada (ADR-06).

Okuma her giriş yapmış kullanıcıya açıktır (arayüz firma adını/logosunu gösterir). Yazma
`user:manage` ister (varsayılan yalnız ADMIN): firma kimliğini (unvan, vergi no, logo) OPERATOR
değiştirmemeli. Değişiklikler sonradan basılan irsaliyeleri etkiler, ESKİ irsaliyeleri etkilemez:
onlar düzenleme anında snapshot'lanmıştır (ADR-02). Logo istisnadır (bkz. migration 013).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.clock import utc_now_naive
from app.core.context import RequestContext
from app.core.db_errors import translate_db_errors
from app.core.envelope import ErrorDetail
from app.core.errors import AppError, ErrorCode
from app.core.logo import LogoError, normalize_content_type, validate_logo
from app.core.permissions import Permission
from app.models.tenant import Tenant
from app.repositories.tenant_repository import TenantProfileRepository
from app.repositories.user_repository import UserRepository
from app.schemas.tenant import TenantLimits, TenantProfile, TenantUpdate
from app.services.audit_service import (
    AuditAction,
    AuditActor,
    AuditEntity,
    AuditService,
    detail,
    diff,
)
from app.services.guards import not_found, require

_PROFILE_FIELDS = (
    "title",
    "tax_office",
    "tax_number",
    "address",
    "phone",
    "default_vat_rate",
    "default_withholding_rate",
)


@dataclass(frozen=True, slots=True)
class LogoFile:
    content_type: str
    data: bytes
    etag: str


def _values(tenant: Tenant) -> dict[str, Any]:
    return {field: getattr(tenant, field) for field in _PROFILE_FIELDS}


def _logo_error(exc: LogoError) -> AppError:
    return AppError(
        ErrorCode.VALIDATION_ERROR, str(exc), [ErrorDetail(field="logo", rule="invalid_logo")]
    )


def parse_logo_content_type(header_value: str | None) -> str:
    """`Content-Type` başlığını doğrular. Gövde okunmadan ÖNCE çağrılır (erken ret)."""
    try:
        return normalize_content_type(header_value)
    except LogoError as exc:
        raise _logo_error(exc) from exc


class TenantService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._audit = AuditService(session)

    def _tenant(self, ctx: RequestContext) -> Tenant:
        tenant = TenantProfileRepository(self._session, ctx.tenant_id).get()
        if tenant is None:  # JWT geçerli ama şirket yok: normalde olmaz
            raise not_found("Şirket")
        return tenant

    def _profile(self, tenant: Tenant) -> TenantProfile:
        users = UserRepository(self._session, tenant.id)
        return TenantProfile(
            code=tenant.code,
            title=tenant.title,
            tax_office=tenant.tax_office,
            tax_number=tenant.tax_number,
            address=tenant.address,
            phone=tenant.phone,
            default_vat_rate=tenant.default_vat_rate,
            default_withholding_rate=tenant.default_withholding_rate,
            has_logo=tenant.logo_content_type is not None,  # logo_data'yı YÜKLEMEDEN
            logo_updated_at=tenant.logo_updated_at,
            limits=TenantLimits(
                max_users=tenant.max_users,
                max_admins=tenant.max_admins,
                used_users=users.count_seats(),
                used_admins=users.count_admin_seats(),
                ai_enabled=tenant.ai_enabled,
            ),
        )

    def get_profile(self, ctx: RequestContext) -> TenantProfile:
        with self._session.begin():
            return self._profile(self._tenant(ctx))

    def update_profile(self, ctx: RequestContext, data: TenantUpdate) -> TenantProfile:
        require(ctx, Permission.USER_MANAGE)
        with translate_db_errors(), self._session.begin():
            tenant = self._tenant(ctx)
            before = _values(tenant)
            for field, value in data.model_dump(exclude_unset=True).items():
                setattr(tenant, field, value)
            self._session.flush()
            changes = diff(before, _values(tenant))
            if changes:
                self._audit.record(
                    tenant_id=ctx.tenant_id,
                    actor=AuditActor.of(ctx),
                    action=AuditAction.TENANT_PROFILE_UPDATED,
                    entity_type=AuditEntity.TENANT,
                    entity_id=tenant.id,
                    changes=changes,
                )
            return self._profile(tenant)

    def set_logo(self, ctx: RequestContext, content_type: str, data: bytes) -> TenantProfile:
        require(ctx, Permission.USER_MANAGE)
        try:
            validate_logo(content_type, data)
        except LogoError as exc:
            raise _logo_error(exc) from exc
        with translate_db_errors(), self._session.begin():
            tenant = self._tenant(ctx)
            tenant.logo_data = data
            tenant.logo_content_type = content_type
            tenant.logo_updated_at = utc_now_naive()
            self._session.flush()
            # Denetim kaydına logo BAYTLARI girmez: yalnız tür, boyut ve özet.
            self._audit.record(
                tenant_id=ctx.tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.TENANT_LOGO_CHANGED,
                entity_type=AuditEntity.TENANT,
                entity_id=tenant.id,
                changes=detail(
                    operation="set",
                    content_type=content_type,
                    size_bytes=len(data),
                    sha256=hashlib.sha256(data).hexdigest()[:16],
                ),
            )
            return self._profile(tenant)

    def clear_logo(self, ctx: RequestContext) -> TenantProfile:
        """Logoyu kaldırır. Zaten yoksa değişiklik de iz de yok (idempotent)."""
        require(ctx, Permission.USER_MANAGE)
        with self._session.begin():
            tenant = self._tenant(ctx)
            if tenant.logo_content_type is not None:
                tenant.logo_data = None
                tenant.logo_content_type = None
                tenant.logo_updated_at = None
                self._session.flush()
                self._audit.record(
                    tenant_id=ctx.tenant_id,
                    actor=AuditActor.of(ctx),
                    action=AuditAction.TENANT_LOGO_CHANGED,
                    entity_type=AuditEntity.TENANT,
                    entity_id=tenant.id,
                    changes=detail(operation="cleared"),
                )
            return self._profile(tenant)

    def get_logo(self, ctx: RequestContext) -> LogoFile:
        with self._session.begin():
            tenant = TenantProfileRepository(self._session, ctx.tenant_id).get_with_logo()
            if tenant is None or tenant.logo_data is None or tenant.logo_content_type is None:
                raise not_found("Logo")
            data = bytes(tenant.logo_data)
            etag = '"' + hashlib.sha256(data).hexdigest()[:32] + '"'
            return LogoFile(tenant.logo_content_type, data, etag)
