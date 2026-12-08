"""Firma kartları (müşteri / gönderen / alıcı). İş kuralları burada (ADR-06)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.context import RequestContext
from app.core.db_errors import translate_db_errors
from app.core.envelope import ErrorDetail
from app.core.errors import AppError, ErrorCode
from app.core.permissions import Permission
from app.models.party import Party
from app.repositories.location_repository import LocationRepository
from app.repositories.party_repository import PartyRepository, PartyRole
from app.schemas.master_data import PartyCreate, PartyOut, PartyUpdate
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
    "name",
    "tax_office",
    "tax_number",
    "address",
    "province_code",
    "district_id",
    "phone",
    "email",
    "is_customer",
    "is_shipper",
    "is_receiver",
    "withholding_applies",
    "is_active",
)


def _values(party: Party) -> dict[str, Any]:
    return {field: getattr(party, field) for field in _FIELDS}


_ROLES = ("is_customer", "is_shipper", "is_receiver")


def _require_role(values: dict[str, Any]) -> None:
    """Firma en az bir rol taşımalı (müşteri, gönderen ya da alıcı).

    Rolsüz firma sefer, fatura ve caride hiçbir yerde seçilemez; yalnızca liste kirletir.
    Veritabanında `CK_parties_role` (migration 021) aynı kuralı son savunma olarak tutar.
    """
    if not any(values[role] for role in _ROLES):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "Firma için en az bir rol seçilmeli: müşteri, gönderen ya da alıcı.",
            [ErrorDetail(field=role, rule="party_role_required") for role in _ROLES],
        )


def _require_valid_place(session: Session, values: dict[str, Any]) -> None:
    """İl listede olmalı; ilçe seçildiyse il de seçilmeli ve ilçe O ile ait olmalı.

    Veritabanı aynı kuralı FK_parties_province / FK_parties_district ile son savunma olarak
    tutar (migration 025); burada kullanıcıya anlaşılır bir mesaj verilir.
    """
    locations = LocationRepository(session)
    province_code, district_id = values["province_code"], values["district_id"]
    if province_code is not None and locations.province(province_code) is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "Seçilen il listede yok.",
            [ErrorDetail(field="province_code", rule="province_not_found")],
        )
    if district_id is None:
        return
    district = locations.district(district_id)
    if district is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "Seçilen ilçe listede yok.",
            [ErrorDetail(field="district_id", rule="district_not_found")],
        )
    if district.province_code != province_code:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "Seçilen ilçe, seçilen ile ait değil.",
            [ErrorDetail(field="district_id", rule="district_province_mismatch")],
        )


def _out(party: Party) -> PartyOut:
    return PartyOut.model_validate(party, from_attributes=True)


class PartyService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._audit = AuditService(session)

    def search(
        self,
        ctx: RequestContext,
        *,
        q: str | None,
        role: PartyRole | None,
        is_active: bool | None,
        page: int,
        page_size: int,
    ) -> tuple[list[PartyOut], int]:
        require(ctx, Permission.MASTER_READ)
        with self._session.begin():
            rows, total = PartyRepository(self._session, ctx.tenant_id).search(
                q=q, role=role, is_active=is_active, page=page, page_size=page_size
            )
            return [_out(row) for row in rows], total

    def get(self, ctx: RequestContext, party_id: int) -> PartyOut:
        require(ctx, Permission.MASTER_READ)
        with self._session.begin():
            party = PartyRepository(self._session, ctx.tenant_id).get(party_id)
            if party is None:
                raise not_found("Firma")
            return _out(party)

    def create(self, ctx: RequestContext, data: PartyCreate) -> PartyOut:
        require(ctx, Permission.MASTER_WRITE)
        _require_role(data.model_dump())
        with translate_db_errors(), self._session.begin():
            _require_valid_place(self._session, data.model_dump())
            party = PartyRepository(self._session, ctx.tenant_id).add(
                Party(created_by=ctx.user_id, **data.model_dump())
            )
            self._audit.record(
                tenant_id=ctx.tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.PARTY_CREATED,
                entity_type=AuditEntity.PARTY,
                entity_id=party.id,
                changes=created(_values(party)),
            )
            return _out(party)

    def update(self, ctx: RequestContext, party_id: int, data: PartyUpdate) -> PartyOut:
        require(ctx, Permission.MASTER_WRITE)
        with translate_db_errors(), self._session.begin():
            repo = PartyRepository(self._session, ctx.tenant_id)
            party = repo.get(party_id)
            if party is None:
                raise not_found("Firma")
            before = _values(party)
            for field, value in data.model_dump(exclude_unset=True).items():
                setattr(party, field, value)
            _require_role(_values(party))  # birleşik son durum; flush'tan önce
            with self._session.no_autoflush:  # denetim, yarım değişikliği yazdırmasın
                _require_valid_place(self._session, _values(party))
            self._session.flush()
            self._session.expire(party, ["province", "district"])  # kodlar değiştiyse adlar da
            changes = diff(before, _values(party))
            if changes:  # değişiklik yoksa iz de yazılmaz (gürültü olmasın)
                self._audit.record(
                    tenant_id=ctx.tenant_id,
                    actor=AuditActor.of(ctx),
                    action=AuditAction.PARTY_UPDATED,
                    entity_type=AuditEntity.PARTY,
                    entity_id=party.id,
                    changes=changes,
                )
            return _out(party)
