"""ORM taban sınıfları.

ORM modelleri veritabanı şemasına ELLE eşlenir (ADR-08: tek doğruluk kaynağı
`database/migrations`). Tablo oluşturmak/değiştirmek için ORM KULLANILMAZ
(`Base.metadata.create_all` yok). Modeller ile gerçek şemanın uyumu, entegrasyon testindeki
"şema kayması" (schema drift) kontrolüyle doğrulanır (OQ-15).

OQ-13: `relationship()` KULLANILMAZ. Bileşik yabancı anahtarlarda `tenant_id` birden çok
ilişkide paylaşılır ve SQLAlchemy bu kolonu yazmaya çalışıp çakışma uyarısı verir. Birleştirme
(join) gerektiğinde repository'de açıkça yazılır.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, ForeignKey
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# ADR-13: tüm zaman damgaları DATETIME2(0) ve UTC. SQLAlchemy'nin DATETIME2 sınıfı tip
# bilgisi içermediği için burada TEK yerde oluşturulur (mypy uyarısı bir kez susturulur).
DATETIME2_0 = DATETIME2(0)  # type: ignore[no-untyped-call]


class Base(DeclarativeBase):
    """Tüm modellerin ortak tabanı."""


class TenantOwned:
    """`tenant_id` taşıyan (bir şirkete ait) tabloların ortak parçası.

    TenantRepository, `tenant_id` kolonunu bu sınıf sayesinde tip güvenli biçimde kullanır
    (ADR-05, katman 2: her sorguya otomatik tenant filtresi).
    """

    tenant_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("tenants.id"), nullable=False
    )
