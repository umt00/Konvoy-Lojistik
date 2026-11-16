"""Araç kartları. İş kuralları burada (ADR-06)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.context import RequestContext
from app.core.db_errors import translate_db_errors
from app.core.permissions import Permission
from app.models.vehicle import Vehicle
from app.repositories.vehicle_repository import VehicleRepository
from app.schemas.master_data import VehicleCreate, VehicleOut, VehicleUpdate
from app.services.audit_service import (
    AuditAction,
    AuditActor,
    AuditEntity,
    AuditService,
    created,
    diff,
)
from app.services.guards import not_found, require

_FIELDS = (
    "plate_number",
    "vehicle_type",
    "ownership_type",
    "default_trailer_plate",
    "owner_title",
    "is_active",
)


def _values(vehicle: Vehicle) -> dict[str, Any]:
    return {field: getattr(vehicle, field) for field in _FIELDS}


def _out(vehicle: Vehicle) -> VehicleOut:
    return VehicleOut.model_validate(vehicle, from_attributes=True)


class VehicleService:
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
    ) -> tuple[list[VehicleOut], int]:
        require(ctx, Permission.MASTER_READ)
        with self._session.begin():
            rows, total = VehicleRepository(self._session, ctx.tenant_id).search(
                q=q, is_active=is_active, page=page, page_size=page_size
            )
            return [_out(row) for row in rows], total

    def get(self, ctx: RequestContext, vehicle_id: int) -> VehicleOut:
        require(ctx, Permission.MASTER_READ)
        with self._session.begin():
            vehicle = VehicleRepository(self._session, ctx.tenant_id).get(vehicle_id)
            if vehicle is None:
                raise not_found("Araç")
            return _out(vehicle)

    def create(self, ctx: RequestContext, data: VehicleCreate) -> VehicleOut:
        require(ctx, Permission.MASTER_WRITE)
        with translate_db_errors(), self._session.begin():
            vehicle = VehicleRepository(self._session, ctx.tenant_id).add(
                Vehicle(created_by=ctx.user_id, **data.model_dump())
            )
            self._audit.record(
                tenant_id=ctx.tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.VEHICLE_CREATED,
                entity_type=AuditEntity.VEHICLE,
                entity_id=vehicle.id,
                changes=created(_values(vehicle)),
            )
            return _out(vehicle)

    def update(self, ctx: RequestContext, vehicle_id: int, data: VehicleUpdate) -> VehicleOut:
        require(ctx, Permission.MASTER_WRITE)
        with translate_db_errors(), self._session.begin():
            vehicle = VehicleRepository(self._session, ctx.tenant_id).get(vehicle_id)
            if vehicle is None:
                raise not_found("Araç")
            before = _values(vehicle)
            for field, value in data.model_dump(exclude_unset=True).items():
                setattr(vehicle, field, value)
            self._session.flush()
            changes = diff(before, _values(vehicle))
            if changes:
                self._audit.record(
                    tenant_id=ctx.tenant_id,
                    actor=AuditActor.of(ctx),
                    action=AuditAction.VEHICLE_UPDATED,
                    entity_type=AuditEntity.VEHICLE,
                    entity_id=vehicle.id,
                    changes=changes,
                )
            return _out(vehicle)
