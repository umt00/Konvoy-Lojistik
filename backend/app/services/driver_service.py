"""Şoför kartları. İş kuralları burada (ADR-06).

KVKK (D10): T.C. kimlik no YAZMA-ONLY. Yanıtta yalnız maskeli hâli döner; denetim kaydına ham
değer girmez (yalnız "dolu/boş" işareti). Listede kimlik no ile ARAMA yapılmaz.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.context import RequestContext
from app.core.db_errors import translate_db_errors
from app.core.permissions import Permission
from app.core.privacy import mask_identity
from app.models.driver import Driver
from app.repositories.driver_repository import DriverRepository
from app.schemas.master_data import DriverCreate, DriverOut, DriverUpdate
from app.services.audit_service import (
    AuditAction,
    AuditActor,
    AuditEntity,
    AuditService,
    created,
    diff,
)
from app.services.guards import not_found, require


def _values(driver: Driver) -> dict[str, Any]:
    """Denetim için: kimlik no HAM yazılmaz, yalnız dolu mu diye işaretlenir."""
    return {
        "full_name": driver.full_name,
        "phone": driver.phone,
        "is_active": driver.is_active,
        "identity_number": "***" if driver.identity_number else None,
    }


def _out(driver: Driver) -> DriverOut:
    return DriverOut(
        id=driver.id,
        full_name=driver.full_name,
        identity_number_masked=mask_identity(driver.identity_number),
        phone=driver.phone,
        is_active=driver.is_active,
        created_at=driver.created_at,
    )


class DriverService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._audit = AuditService(session)

    def search(
        self,
        ctx: RequestContext,
        *,
        q: str | None,
        is_active: bool | None,
        page: int,
        page_size: int,
    ) -> tuple[list[DriverOut], int]:
        require(ctx, Permission.MASTER_READ)
        with self._session.begin():
            rows, total = DriverRepository(self._session, ctx.tenant_id).search(
                q=q, is_active=is_active, page=page, page_size=page_size
            )
            return [_out(row) for row in rows], total

    def get(self, ctx: RequestContext, driver_id: int) -> DriverOut:
        require(ctx, Permission.MASTER_READ)
        with self._session.begin():
            driver = DriverRepository(self._session, ctx.tenant_id).get(driver_id)
            if driver is None:
                raise not_found("Şoför")
            return _out(driver)

    def create(self, ctx: RequestContext, data: DriverCreate) -> DriverOut:
        require(ctx, Permission.MASTER_WRITE)
        with translate_db_errors(), self._session.begin():
            driver = DriverRepository(self._session, ctx.tenant_id).add(
                Driver(created_by=ctx.user_id, **data.model_dump())
            )
            self._audit.record(
                tenant_id=ctx.tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.DRIVER_CREATED,
                entity_type=AuditEntity.DRIVER,
                entity_id=driver.id,
                changes=created(_values(driver)),
            )
            return _out(driver)

    def update(self, ctx: RequestContext, driver_id: int, data: DriverUpdate) -> DriverOut:
        require(ctx, Permission.MASTER_WRITE)
        with translate_db_errors(), self._session.begin():
            driver = DriverRepository(self._session, ctx.tenant_id).get(driver_id)
            if driver is None:
                raise not_found("Şoför")
            before = _values(driver)
            for field, value in data.model_dump(exclude_unset=True).items():
                setattr(driver, field, value)
            self._session.flush()
            changes = diff(before, _values(driver))
            if changes:
                self._audit.record(
                    tenant_id=ctx.tenant_id,
                    actor=AuditActor.of(ctx),
                    action=AuditAction.DRIVER_UPDATED,
                    entity_type=AuditEntity.DRIVER,
                    entity_id=driver.id,
                    changes=changes,
                )
            return _out(driver)
