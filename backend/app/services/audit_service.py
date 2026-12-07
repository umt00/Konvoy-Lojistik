"""Denetim izi: "kim, ne zaman, neyi, eski -> yeni değer" (ADR-14).

KURALLAR
  * Kayıt, iş yazımıyla AYNI transaction'da yazılır (`record` kendi transaction'ını açmaz;
    çağıran servisin `session.begin()` bloğu içinde çağrılır). İş geri alınırsa kayıt da gider,
    iş olduysa kayıt kesin vardır.
  * Her yazan uç nokta/servis bunu çağırmak ZORUNDADIR. Unutulmasın diye
    tests/unit/test_audit_coverage.py tüm yazan rotaları tarar.
  * Gizli alanlar (parola özeti, token, kod...) `changes` içine HİÇ girmez (`FORBIDDEN_FIELDS`).
  * `changes` biçimi: {"alan": {"old": ..., "new": ...}}. Olay ayrıntıları da aynı biçimde
    `detail(neden="...")` ile yazılır.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy.orm import Session

from app.core.context import RequestContext
from app.core.request_meta import current_client_ip, current_request_id
from app.models.audit_log import AuditLog
from app.models.user import User
from app.repositories.audit_log_repository import AuditLogRepository

# Bu adları taşıyan alanlar denetim kaydına yazılmaz (küçük/büyük harf ve alt çizgi fark etmez).
FORBIDDEN_FIELDS: frozenset[str] = frozenset(
    {
        "password",
        "passwordhash",
        "newpassword",
        "token",
        "tokenhash",
        "code",
        "codehash",
        "secret",
        "challengetoken",
        "accesstoken",
    }
)
MAX_VALUE_LENGTH = 500


class AuditAction(StrEnum):
    USER_INVITED = "USER_INVITED"
    USER_CREATED = "USER_CREATED"  # komut satırından, parolayla
    USER_INVITE_RESENT = "USER_INVITE_RESENT"
    USER_ACTIVATED = "USER_ACTIVATED"
    USER_DEACTIVATED = "USER_DEACTIVATED"
    USER_ROLE_CHANGED = "USER_ROLE_CHANGED"
    INVITE_ACCEPTED = "INVITE_ACCEPTED"
    PASSWORD_RESET_REQUESTED = "PASSWORD_RESET_REQUESTED"
    PASSWORD_RESET_COMPLETED = "PASSWORD_RESET_COMPLETED"
    LOGIN_SUCCEEDED = "LOGIN_SUCCEEDED"
    LOGIN_FAILED = "LOGIN_FAILED"
    LOGIN_LOCKED = "LOGIN_LOCKED"  # deneme sınırı aşıldı, giriş geçici kilitlendi
    MFA_FAILED = "MFA_FAILED"
    LOGOUT = "LOGOUT"  # kullanıcı tüm cihazlardan çıktı (kart sürümü +1)
    SESSIONS_REVOKED = "SESSIONS_REVOKED"  # olay müdahalesi: komut satırından toplu oturum iptali

    # --- İş alanı (ADR-14: veri yazan her işlem iz bırakır; ilgili faz eklendikçe kullanılır) ---
    TENANT_PROFILE_UPDATED = "TENANT_PROFILE_UPDATED"
    TENANT_LOGO_CHANGED = "TENANT_LOGO_CHANGED"
    TENANT_LIMITS_CHANGED = "TENANT_LIMITS_CHANGED"  # komut satırından (biz)
    TENANT_DEACTIVATED = "TENANT_DEACTIVATED"  # komut satırından: şirket kapatıldı, oturumlar düştü
    TENANT_ACTIVATED = "TENANT_ACTIVATED"  # komut satırından: şirket yeniden açıldı
    PARTY_CREATED = "PARTY_CREATED"
    PARTY_UPDATED = "PARTY_UPDATED"
    VEHICLE_CREATED = "VEHICLE_CREATED"
    VEHICLE_UPDATED = "VEHICLE_UPDATED"
    DRIVER_CREATED = "DRIVER_CREATED"
    DRIVER_UPDATED = "DRIVER_UPDATED"
    SERIES_CREATED = "SERIES_CREATED"
    SERIES_DEACTIVATED = "SERIES_DEACTIVATED"
    JOB_CREATED = "JOB_CREATED"
    JOB_UPDATED = "JOB_UPDATED"
    JOB_DUPLICATED = "JOB_DUPLICATED"
    JOB_PRICING_UPDATED = "JOB_PRICING_UPDATED"
    JOB_DELIVERED = "JOB_DELIVERED"
    JOB_CANCELLED = "JOB_CANCELLED"
    NOTE_ISSUED = "NOTE_ISSUED"
    NOTE_PRINTED = "NOTE_PRINTED"
    NOTE_PRINT_CONFIRMED = "NOTE_PRINT_CONFIRMED"
    NOTE_CANCELLED = "NOTE_CANCELLED"
    INVOICE_CREATED = "INVOICE_CREATED"
    INVOICE_ISSUED = "INVOICE_ISSUED"
    INVOICE_CANCELLED = "INVOICE_CANCELLED"
    INVOICE_EXTERNAL_NUMBER_SET = "INVOICE_EXTERNAL_NUMBER_SET"
    LEDGER_PAYMENT_RECORDED = "LEDGER_PAYMENT_RECORDED"
    LEDGER_ENTRY_REVERSED = "LEDGER_ENTRY_REVERSED"
    LEDGER_OPENING_RECORDED = "LEDGER_OPENING_RECORDED"
    EXPENSE_RECORDED = "EXPENSE_RECORDED"
    EXPENSE_CANCELLED = "EXPENSE_CANCELLED"


class AuditEntity:
    """`audit_log.entity_type` değerleri (serbest metin olduğu için tek yerde sabitlenir)."""

    USER = "user"
    TENANT = "tenant"
    PARTY = "party"
    VEHICLE = "vehicle"
    DRIVER = "driver"
    NOTE_SERIES = "note_series"
    TRANSPORT_JOB = "transport_job"
    TRANSPORT_NOTE = "transport_note"
    INVOICE = "invoice"
    LEDGER_ENTRY = "ledger_entry"
    EXPENSE = "expense"


@dataclass(frozen=True, slots=True)
class AuditActor:
    """İşlemi yapan kişi. Ad/e-posta o anki değerleriyle kaydedilir."""

    user_id: int | None
    email: str | None
    full_name: str | None

    @classmethod
    def of(cls, ctx: RequestContext) -> AuditActor:
        return cls(ctx.user_id, ctx.email or None, ctx.full_name or None)

    @classmethod
    def of_user(cls, user: User) -> AuditActor:
        return cls(user.id, user.email, user.full_name)


def _normalize(name: str) -> str:
    return name.replace("_", "").replace("-", "").lower()


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, StrEnum):
        return value.value
    text = str(value)
    return text if len(text) <= MAX_VALUE_LENGTH else text[: MAX_VALUE_LENGTH - 1] + "…"


def diff(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Yalnızca DEĞİŞEN alanlar: {"alan": {"old": ..., "new": ...}}. Gizli alanlar atılır."""
    changes: dict[str, dict[str, Any]] = {}
    for field in sorted(old.keys() | new.keys()):
        if _normalize(field) in FORBIDDEN_FIELDS:
            continue
        before, after = old.get(field), new.get(field)
        if before != after:
            changes[field] = {"old": _json_safe(before), "new": _json_safe(after)}
    return changes


def created(values: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Yeni kayıt: tüm alanlar (old=None). Gizli alanlar atılır."""
    return diff({}, values)


def detail(**values: Any) -> dict[str, dict[str, Any]]:
    """Olay ayrıntısı (ör. neden): diff ile aynı biçimde yazılır."""
    return diff({}, values)


class AuditService:
    """Denetim kaydı yazar. AÇIK BİR TRANSACTION içinde çağrılmalıdır."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def record(
        self,
        *,
        tenant_id: int,
        actor: AuditActor | None,
        action: AuditAction,
        entity_type: str,
        entity_id: int | None = None,
        changes: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> None:
        # Savunma derinliği: çağıran diff() kullanmasa da gizli alan adı sızmasın.
        safe = (
            {k: dict(v) for k, v in changes.items() if _normalize(k) not in FORBIDDEN_FIELDS}
            if changes
            else None
        )
        entry = AuditLog(
            actor_user_id=actor.user_id if actor else None,
            actor_email=actor.email if actor else None,
            actor_name=actor.full_name if actor else None,
            action=action.value,
            entity_type=entity_type,
            entity_id=entity_id,
            changes=json.dumps(safe, ensure_ascii=False) if safe else None,
            request_id=current_request_id(),
            ip=current_client_ip(),
        )
        AuditLogRepository(self._session, tenant_id).add(entry)
