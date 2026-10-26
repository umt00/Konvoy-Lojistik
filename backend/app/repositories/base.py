"""Repository tabanı: çok kiracılı (multi-tenant) güvenlik, ikinci katman (ADR-05).

Üç savunma katmanı vardır:
  1. API      : tenant_id yalnızca JWT'den gelir (RequestContext).
  2. Repository (BURASI): her sorguya `WHERE tenant_id = :tid` otomatik eklenir.
  3. Veritabanı: bileşik yabancı anahtarlar (database/migrations/002).

`tenant_id` repository NESNESİNE bağlanır; yani metot çağıran "tenant_id'yi unutamaz". Başka
tenant'a ait bir kaydı sormak sonuç olarak `None` döndürür; üst katman bunu `404 NOT_FOUND`
yapar (kayıt var mı yok mu bilgisi sızdırılmaz, PROJECT_SOURCE kural 5).

KURAL (ADR-07): Repository `commit()` çağırmaz; transaction'ı service açar/kapatır.
İş kuralı da içermez; yalnızca veri erişimi yapar.
"""

from __future__ import annotations

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.models.base import TenantOwned


class TenantRepository[M: TenantOwned]:
    """Tek bir tenant'a kilitli repository tabanı. Alt sınıflar `model` alanını tanımlar."""

    model: type[M]

    def __init__(self, session: Session, tenant_id: int) -> None:
        self._session = session
        self._tenant_id = tenant_id

    def _select(self) -> Select[tuple[M]]:
        """Tenant filtresi ZATEN eklenmiş bir SELECT başlangıcı. Tüm sorgular bundan türer."""
        return select(self.model).where(self.model.tenant_id == self._tenant_id)
