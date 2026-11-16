"""Şoför (drivers) veri erişimi. İş kuralı içermez (ADR-06).

KVKK: `q` araması TC kimlik numarasında YAPILMAZ (maskeli gösterilen veri aranabilir olmamalı).
"""

from __future__ import annotations

from sqlalchemy import or_

from app.models.driver import Driver
from app.repositories.base import TenantRepository, like_contains


class DriverRepository(TenantRepository[Driver]):
    model = Driver

    def get(self, driver_id: int) -> Driver | None:
        return self._session.execute(
            self._select().where(Driver.id == driver_id)
        ).scalar_one_or_none()

    def add(self, driver: Driver) -> Driver:
        driver.tenant_id = self._tenant_id
        self._session.add(driver)
        self._session.flush()
        return driver

    def search(
        self, *, q: str | None, is_active: bool | None, page: int, page_size: int
    ) -> tuple[list[Driver], int]:
        stmt = self._select()
        if q:
            pattern = like_contains(q)
            stmt = stmt.where(
                or_(
                    Driver.full_name.like(pattern, escape="\\"),
                    Driver.phone.like(pattern, escape="\\"),
                )
            )
        if is_active is not None:
            stmt = stmt.where(Driver.is_active == is_active)
        return self._paginate(stmt, Driver.full_name, Driver.id, page=page, page_size=page_size)
