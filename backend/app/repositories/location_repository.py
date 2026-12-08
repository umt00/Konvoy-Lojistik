"""İl / ilçe referans listesi veri erişimi (tenant'sız, salt okunur; migration 024)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.location import District, Province


class LocationRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def province(self, code: int) -> Province | None:
        return self._session.get(Province, code)

    def district(self, district_id: int) -> District | None:
        return self._session.get(District, district_id)

    def provinces(self) -> list[Province]:
        return list(self._session.execute(select(Province).order_by(Province.code)).scalars())

    def districts(self) -> list[District]:
        return list(
            self._session.execute(
                select(District).order_by(District.province_code, District.id)
            ).scalars()
        )
