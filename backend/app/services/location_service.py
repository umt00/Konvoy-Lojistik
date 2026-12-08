"""Türkiye il / ilçe listesi: firma kartında il ve ilçe yalnızca bu listeden seçilir."""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy.orm import Session

from app.core.context import RequestContext
from app.core.permissions import Permission
from app.repositories.location_repository import LocationRepository
from app.schemas.location import DistrictOut, ProvinceOut
from app.services.guards import require


class LocationService:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_all(self, ctx: RequestContext) -> list[ProvinceOut]:
        """81 il, her birinin ilçeleriyle (tek istek; liste değişmez, istemci önbelleğe alır)."""
        require(ctx, Permission.MASTER_READ)
        with self._session.begin():
            repo = LocationRepository(self._session)
            by_province: defaultdict[int, list[DistrictOut]] = defaultdict(list)
            for district in repo.districts():
                by_province[district.province_code].append(
                    DistrictOut(id=district.id, name=district.name)
                )
            return [
                ProvinceOut(code=p.code, name=p.name, districts=by_province[p.code])
                for p in repo.provinces()
            ]
