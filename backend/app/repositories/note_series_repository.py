"""Koçan aralığı (note_series) veri erişimi. İş kuralı içermez (ADR-06).

`next_number` burada ASLA artırılmaz; numara tahsisi `dbo.sp_allocate_note_number` ile yapılır
(ADR-04). Burada yalnızca tanımlama ve okuma vardır.
"""

from __future__ import annotations

from sqlalchemy import select

from app.models.note_series import NoteSeries
from app.repositories.base import TenantRepository


class NoteSeriesRepository(TenantRepository[NoteSeries]):
    model = NoteSeries

    def get(self, series_id: int) -> NoteSeries | None:
        return self._session.execute(
            self._select().where(NoteSeries.id == series_id)
        ).scalar_one_or_none()

    def add(self, series: NoteSeries) -> NoteSeries:
        series.tenant_id = self._tenant_id
        self._session.add(series)
        self._session.flush()
        return series

    def list_all(self, *, is_active: bool | None) -> list[NoteSeries]:
        stmt = self._select()
        if is_active is not None:
            stmt = stmt.where(NoteSeries.is_active == is_active)
        rows = self._session.execute(
            stmt.order_by(NoteSeries.series_code, NoteSeries.start_number)
        ).scalars()
        return list(rows)

    def lock_ranges_of_code(self, series_code: str) -> list[NoteSeries]:
        """Aynı seri kodunun TÜM aralıklarını (aktif ya da pasif) kilitleyerek okur.

        `WITH (UPDLOCK, HOLDLOCK)`: aralık kilidi alır; iki yönetici aynı anda çakışan aralık
        eklemeye çalışırsa ikincisi birincinin commit'ini bekler ve çakışmayı GÖRÜR. (SQLAlchemy'nin
        `with_for_update()` ifadesi SQL Server'da kilit üretmez, bu yüzden ipucu açıkça verilir.)
        """
        stmt = (
            select(NoteSeries)
            .where(NoteSeries.tenant_id == self._tenant_id, NoteSeries.series_code == series_code)
            .with_hint(NoteSeries, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
        )
        return list(self._session.execute(stmt).scalars())
