"""Denetim kaydı veri erişimi. İş kuralı içermez.

Tablo yalnızca EKLENİR (veritabanı UPDATE/DELETE'i reddeder); burada da güncelleme/silme yoktur.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select

from app.models.audit_log import AuditLog
from app.repositories.base import TenantRepository


@dataclass(frozen=True, slots=True)
class AuditFilter:
    actor_user_id: int | None = None
    entity_type: str | None = None
    entity_id: int | None = None
    action: str | None = None
    since: datetime | None = None
    until: datetime | None = None


class AuditLogRepository(TenantRepository[AuditLog]):
    """Tenant'a kilitli denetim kaydı erişimi."""

    model = AuditLog

    def add(self, entry: AuditLog) -> AuditLog:
        entry.tenant_id = self._tenant_id
        self._session.add(entry)
        self._session.flush()
        return entry

    def search(
        self, criteria: AuditFilter, *, limit: int, offset: int
    ) -> tuple[list[AuditLog], int]:
        """Filtreye uyan kayıtlar (yeniden eskiye) ve toplam sayı."""
        base = self._select()
        if criteria.actor_user_id is not None:
            base = base.where(AuditLog.actor_user_id == criteria.actor_user_id)
        if criteria.entity_type is not None:
            base = base.where(AuditLog.entity_type == criteria.entity_type)
        if criteria.entity_id is not None:
            base = base.where(AuditLog.entity_id == criteria.entity_id)
        if criteria.action is not None:
            base = base.where(AuditLog.action == criteria.action)
        if criteria.since is not None:
            base = base.where(AuditLog.occurred_at >= criteria.since)
        if criteria.until is not None:
            base = base.where(AuditLog.occurred_at < criteria.until)

        total = self._session.execute(
            select(func.count()).select_from(base.order_by(None).subquery())
        ).scalar_one()
        rows = (
            self._session.execute(
                base.order_by(AuditLog.occurred_at.desc(), AuditLog.id.desc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )
        return list(rows), total
