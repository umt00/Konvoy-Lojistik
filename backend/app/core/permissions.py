"""İzin kataloğu ve şablon roller (ADR-09, BR-SEC-03).

Uç noktalar ROLE değil İZİN ister (`require_permission`). Hangi rolün hangi izne sahip olduğu
yalnızca burada, `ROLE_PERMISSIONS` içinde yazılıdır. Müşteriye göre farklı bir ekip yapısı
gerektiğinde yeni şablon rol eklenir; uç noktalara dokunulmaz. İleride roller veritabanına
taşınırsa (özel rol ihtiyacı) yalnızca bu eşleme kaynağı değişir.

Rol değişikliği anında etkilidir: token'daki rol ile veritabanındaki rol farklıysa istek 401 alır
(auth_service.resolve_context).
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from app.core.context import Role


class Permission(StrEnum):
    """`modül:eylem` biçiminde izinler."""

    TRANSPORT_READ = "transport:read"  # sefer ve irsaliyeleri görmek
    TRANSPORT_WRITE = "transport:write"  # sefer girmek/düzenlemek, irsaliye düzenlemek
    TRANSPORT_MANAGE = "transport:manage"  # seferi teslim etmek / iptal etmek (DISPATCHER yok)
    NOTE_PRINT = "note:print"  # irsaliyeyi yazdırmak
    NOTE_CANCEL = "note:cancel"  # irsaliyeyi iptal etmek
    MASTER_READ = "master:read"  # firma/araç/şoför/koçan kartlarını görmek
    MASTER_WRITE = "master:write"  # kart açmak/düzenlemek
    SERIES_MANAGE = "series:manage"  # koçan aralıklarını yönetmek
    EXPENSE_READ = "expense:read"
    EXPENSE_WRITE = "expense:write"
    AI_USE = "ai:use"  # serbest metinden sefer taslağı
    INVOICE_READ = "invoice:read"
    INVOICE_WRITE = "invoice:write"  # taslak, düzenleme, iptal
    LEDGER_READ = "ledger:read"  # cari ekstre ve bakiyeler
    LEDGER_WRITE = "ledger:write"  # tahsilat ve ters kayıt
    LEDGER_OPENING = "ledger:opening"  # açılış bakiyesi (BR-LED-05)
    PAYROLL_READ = "payroll:read"  # şoför hakediş/prim (ileride; OQ-24)
    USER_MANAGE = "user:manage"  # kullanıcı davet/pasifleştir/rol değiştir
    AUDIT_READ = "audit:read"  # denetim kaydını okumak


ALL_PERMISSIONS: frozenset[Permission] = frozenset(Permission)

_READ_PERMISSIONS: frozenset[Permission] = frozenset(
    p for p in Permission if p.value.endswith(":read") and p is not Permission.AUDIT_READ
)

ROLE_PERMISSIONS: Mapping[Role, frozenset[Permission]] = MappingProxyType(
    {
        # Her şey; yeni eklenen izin kendiliğinden yöneticiye de verilir.
        Role.ADMIN: ALL_PERMISSIONS,
        Role.OPERATOR: frozenset(
            {
                Permission.TRANSPORT_READ,
                Permission.TRANSPORT_WRITE,
                Permission.TRANSPORT_MANAGE,
                Permission.NOTE_PRINT,
                Permission.NOTE_CANCEL,
                Permission.MASTER_READ,
                Permission.MASTER_WRITE,
                Permission.EXPENSE_READ,
                Permission.EXPENSE_WRITE,
                Permission.AI_USE,
            }
        ),
        Role.FINANCE: frozenset(
            {
                Permission.TRANSPORT_READ,
                Permission.MASTER_READ,
                Permission.INVOICE_READ,
                Permission.INVOICE_WRITE,
                Permission.LEDGER_READ,
                Permission.LEDGER_WRITE,
                Permission.PAYROLL_READ,
            }
        ),
        # İrsaliye hazırlayıcı: sefer/irsaliye girer ve yazdırır; kart açamaz, iptal edemez.
        Role.DISPATCHER: frozenset(
            {
                Permission.TRANSPORT_READ,
                Permission.TRANSPORT_WRITE,
                Permission.NOTE_PRINT,
                Permission.MASTER_READ,
            }
        ),
        # İzleyici: her şeyi görür, hiçbir şeyi değiştiremez.
        Role.VIEWER: _READ_PERMISSIONS,
    }
)


def permissions_of(role: Role) -> frozenset[Permission]:
    """Rolün izinleri. Bilinmeyen rol HİÇBİR izin almaz (güvenli varsayılan)."""
    return ROLE_PERMISSIONS.get(role, frozenset())
