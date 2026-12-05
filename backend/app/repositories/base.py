"""Repository tabanı: çok kiracılı (multi-tenant) güvenlik, ikinci katman (ADR-05).

Üç savunma katmanı vardır:
  1. API      : tenant_id yalnızca JWT'den gelir (RequestContext).
  2. Repository (BURASI): her sorguya `WHERE tenant_id = :tid` otomatik eklenir.
  3. Veritabanı: bileşik yabancı anahtarlar (database/migrations/002) ve satır düzeyi güvenlik
     (RLS, migration 018): repository oluşturulurken Session'ı aynı şirkete bağlar
     (`bind_tenant`); veritabanı da yalnız o şirketin satırlarını gösterir.

`tenant_id` repository NESNESİNE bağlanır; yani metot çağıran "tenant_id'yi unutamaz". Başka
tenant'a ait bir kaydı sormak sonuç olarak `None` döndürür; üst katman bunu `404 NOT_FOUND`
yapar (kayıt var mı yok mu bilgisi sızdırılmaz, PROJECT_SOURCE kural 5).

KURAL (ADR-07): Repository `commit()` çağırmaz; transaction'ı service açar/kapatır.
İş kuralı da içermez; yalnızca veri erişimi yapar.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.core.tenant_scope import bind_tenant
from app.models.base import TenantOwned


def like_contains(text_value: str) -> str:
    """Kullanıcı metnini `LIKE '%...%'` kalıbına çevirir; özel karakterleri KAÇIRIR.

    SQL Server'da `%`, `_` ve `[` joker karakterdir. Kaçırılmazsa "50%" araması her şeyi eşler,
    "[" ise geçersiz kalıp hatası verir. Sorguda `escape="\\"` ile birlikte kullanılır.
    """
    escaped = (
        text_value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_").replace("[", "\\[")
    )
    return f"%{escaped}%"


class TenantRepository[M: TenantOwned]:
    """Tek bir tenant'a kilitli repository tabanı. Alt sınıflar `model` alanını tanımlar."""

    model: type[M]

    def __init__(self, session: Session, tenant_id: int) -> None:
        bind_tenant(session, tenant_id)  # RLS etiketi; başka şirkete bağlı Session'da hata verir
        self._session = session
        self._tenant_id = tenant_id

    def _select(self) -> Select[tuple[M]]:
        """Tenant filtresi ZATEN eklenmiş bir SELECT başlangıcı. Tüm sorgular bundan türer."""
        return select(self.model).where(self.model.tenant_id == self._tenant_id)

    def _paginate_rows(
        self,
        base: Select[Any],
        *order_by: ColumnElement[Any] | InstrumentedAttribute[Any],
        page: int,
        page_size: int,
    ) -> tuple[list[Any], int]:
        """`_paginate` ile aynı, ama birden çok kolon/varlık döndüren (JOIN'li) sorgular için."""
        if not order_by:
            raise ValueError("_paginate_rows: en az bir ORDER BY ifadesi gerekli")
        if page < 1 or page_size < 1:
            raise ValueError("_paginate_rows: page ve page_size 1 veya daha büyük olmalı")
        total = self._session.execute(
            select(func.count()).select_from(base.order_by(None).subquery())
        ).scalar_one()
        rows = self._session.execute(
            base.order_by(*order_by).limit(page_size).offset((page - 1) * page_size)
        ).all()
        return list(rows), total

    def _paginate(
        self,
        base: Select[tuple[M]],
        *order_by: ColumnElement[Any] | InstrumentedAttribute[Any],
        page: int,
        page_size: int,
    ) -> tuple[list[M], int]:
        """Sayfalı liste + filtreye uyan TOPLAM satır sayısı.

        `base` filtreleri zaten içermeli (genelde `_select()`'ten türer). SQL Server'da
        `OFFSET ... FETCH` zorunlu bir `ORDER BY` ister; sıra verilmezse hata alınır, bu yüzden
        en az bir sıralama ifadesi şarttır ve KARARLI olmalıdır (son ifade benzersiz `id`).
        """
        if not order_by:
            raise ValueError("_paginate: en az bir ORDER BY ifadesi gerekli")
        if page < 1 or page_size < 1:
            raise ValueError("_paginate: page ve page_size 1 veya daha büyük olmalı")
        total = self._session.execute(
            select(func.count()).select_from(base.order_by(None).subquery())
        ).scalar_one()
        rows = (
            self._session.execute(
                base.order_by(*order_by).limit(page_size).offset((page - 1) * page_size)
            )
            .scalars()
            .all()
        )
        return list(rows), total
