"""Denetim kaydını okuma (yalnızca `audit:read` izni olan roller)."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from app.core.context import RequestContext
from app.core.errors import AppError, ErrorCode
from app.core.permissions import Permission, permissions_of
from app.repositories.audit_log_repository import AuditFilter, AuditLogRepository
from app.schemas.audit import AuditEntryOut


def _parse_changes(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, dict) else None


class AuditQueryService:
    def __init__(self, session: Session) -> None:
        self._session = session

    def search(
        self, ctx: RequestContext, criteria: AuditFilter, *, page: int, page_size: int
    ) -> tuple[list[AuditEntryOut], int]:
        if Permission.AUDIT_READ not in permissions_of(ctx.role):
            raise AppError(ErrorCode.FORBIDDEN, "Bu işlem için yetkiniz yok.")
        with self._session.begin():
            rows, total = AuditLogRepository(self._session, ctx.tenant_id).search(
                criteria, limit=page_size, offset=(page - 1) * page_size
            )
            entries = [
                AuditEntryOut(
                    id=row.id,
                    occurred_at=row.occurred_at,
                    actor_user_id=row.actor_user_id,
                    actor_email=row.actor_email,
                    actor_name=row.actor_name,
                    action=row.action,
                    entity_type=row.entity_type,
                    entity_id=row.entity_id,
                    changes=_parse_changes(row.changes),
                    request_id=row.request_id,
                    ip=row.ip,
                )
                for row in rows
            ]
        return entries, total
