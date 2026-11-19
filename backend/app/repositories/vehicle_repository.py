"""Araç (vehicles) veri erişimi. İş kuralı içermez (ADR-06)."""

from __future__ import annotations

from sqlalchemy import or_, select, true

from app.models.vehicle import Vehicle
from app.repositories.base import TenantRepository, like_contains


class VehicleRepository(TenantRepository[Vehicle]):
    model = Vehicle

    def get(self, vehicle_id: int) -> Vehicle | None:
        return self._session.execute(
            self._select().where(Vehicle.id == vehicle_id)
        ).scalar_one_or_none()

    def add(self, vehicle: Vehicle) -> Vehicle:
        vehicle.tenant_id = self._tenant_id
        self._session.add(vehicle)
        self._session.flush()
        return vehicle

    def search(
        self, *, q: str | None, is_active: bool | None, page: int, page_size: int
    ) -> tuple[list[Vehicle], int]:
        stmt = self._select()
        if q:
            pattern = like_contains(q)
            stmt = stmt.where(
                or_(
                    Vehicle.plate_number.like(pattern, escape="\\"),
                    Vehicle.owner_title.like(pattern, escape="\\"),
                )
            )
        if is_active is not None:
            stmt = stmt.where(Vehicle.is_active == is_active)
        return self._paginate(
            stmt, Vehicle.plate_number, Vehicle.id, page=page, page_size=page_size
        )

    def list_for_matching(self, *, limit: int = 5000) -> list[tuple[int, str]]:
        """Aktif araçlar: (id, plaka). AI eşleştirmesi için hafif liste."""
        rows = self._session.execute(
            select(Vehicle.id, Vehicle.plate_number)
            .where(Vehicle.tenant_id == self._tenant_id, Vehicle.is_active == true())
            .order_by(Vehicle.id)
            .limit(limit)
        ).all()
        return [(int(r[0]), str(r[1])) for r in rows]
