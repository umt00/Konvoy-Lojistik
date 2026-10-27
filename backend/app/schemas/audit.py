"""Denetim kaydı yanıt şemaları."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class AuditEntryOut(BaseModel):
    id: int
    occurred_at: datetime = Field(description="UTC.")
    actor_user_id: int | None = Field(description="İşlemi yapan kullanıcı; sistem işlemiyse boş.")
    actor_email: str | None = Field(description="İşlem anındaki e-posta (sonra değişse de kalır).")
    actor_name: str | None
    action: str
    entity_type: str
    entity_id: int | None
    changes: dict[str, Any] | None = Field(description='{"alan": {"old": ..., "new": ...}}')
    request_id: str | None
    ip: str | None
