"""İstek bağlamı: "bu isteği kim, hangi şirket adına yapıyor?" (ADR-05).

Bağlam YALNIZCA doğrulanmış token'dan ve veritabanındaki kullanıcıdan üretilir. İstek
gövdesinden ya da parametreden `tenant_id` okunmaz (PROJECT_SOURCE kural 4). Service
metotları bağlamı AÇIKÇA parametre olarak alır; gizli global değişken kullanılmaz.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Role(StrEnum):
    """Kullanıcı rolleri (ADR-09). Değerler `users.role` kolonundaki CHECK listesiyle aynıdır."""

    ADMIN = "ADMIN"  # her şey + kullanıcı ve koçan yönetimi
    OPERATOR = "OPERATOR"  # kartlar, sefer, irsaliye, baskı, gider
    FINANCE = "FINANCE"  # fatura, tahsilat, ekstre; sefer/irsaliye salt okunur


@dataclass(frozen=True, slots=True)
class RequestContext:
    """Tek bir isteğin kimlik bilgisi. Değiştirilemez (frozen)."""

    user_id: int
    tenant_id: int
    role: Role
