"""Firma (parties) veri erişimi. İş kuralı içermez (ADR-06)."""

from __future__ import annotations

from typing import Literal

from sqlalchemy import or_, select, true

from app.models.location import District, Province
from app.models.party import Party
from app.repositories.base import TenantRepository, like_contains

PartyRole = Literal["customer", "shipper", "receiver"]


class PartyRepository(TenantRepository[Party]):
    model = Party

    def get(self, party_id: int) -> Party | None:
        return self._session.execute(
            self._select().where(Party.id == party_id)
        ).scalar_one_or_none()

    def get_for_update(self, party_id: int) -> Party | None:
        """Firma satırını KİLİTLER (`UPDLOCK, ROWLOCK`): aynı müşteriye aynı anda açılış bakiyesi
        giren iki istek sıraya girer (D9: "tek aktif OPENING" filtreli UNIQUE ile yazılamaz)."""
        stmt = (
            select(Party)
            .where(Party.tenant_id == self._tenant_id, Party.id == party_id)
            .with_hint(Party, "WITH (UPDLOCK, ROWLOCK)", "mssql")
            .execution_options(populate_existing=True)
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def add(self, party: Party) -> Party:
        party.tenant_id = self._tenant_id
        self._session.add(party)
        self._session.flush()
        return party

    def search(
        self,
        *,
        q: str | None,
        role: PartyRole | None,
        is_active: bool | None,
        page: int,
        page_size: int,
    ) -> tuple[list[Party], int]:
        stmt = self._select()
        if q:
            pattern = like_contains(q)
            stmt = stmt.where(
                or_(
                    Party.name.like(pattern, escape="\\"),
                    Party.tax_number.like(pattern, escape="\\"),
                    Party.province_code.in_(
                        select(Province.code).where(Province.name.like(pattern, escape="\\"))
                    ),
                    Party.district_id.in_(
                        select(District.id).where(District.name.like(pattern, escape="\\"))
                    ),
                )
            )
        if role == "customer":
            stmt = stmt.where(Party.is_customer == true())
        elif role == "shipper":
            stmt = stmt.where(Party.is_shipper == true())
        elif role == "receiver":
            stmt = stmt.where(Party.is_receiver == true())
        if is_active is not None:
            stmt = stmt.where(Party.is_active == is_active)
        return self._paginate(stmt, Party.name, Party.id, page=page, page_size=page_size)

    def list_for_matching(self, *, limit: int = 5000) -> list[tuple[int, str, bool, bool, bool]]:
        """Aktif firmalar: (id, ad, müşteri?, gönderen?, alıcı?). AI eşleştirmesi için liste."""
        rows = self._session.execute(
            select(Party.id, Party.name, Party.is_customer, Party.is_shipper, Party.is_receiver)
            .where(Party.tenant_id == self._tenant_id, Party.is_active == true())
            .order_by(Party.id)
            .limit(limit)
        ).all()
        return [(int(r[0]), str(r[1]), bool(r[2]), bool(r[3]), bool(r[4])) for r in rows]
