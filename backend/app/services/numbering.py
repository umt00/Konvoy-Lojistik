"""Belge numarası üretimi: sefer (`S-2026-000123`) ve fatura (`F-2026-0001`) numaraları.

Numara `dbo.sp_next_document_number` ile ÇAĞIRANIN transaction'ı içinde alınır (ADR-04 ile aynı
ilke): iş geri alınırsa sayaç da geri alınır. `MAX()+1` ve `IDENTITY/SEQUENCE` KULLANILMAZ.

NOT: bu irsaliye numarası DEĞİLDİR. İrsaliye numarası matbu koçandan gelir
(`sp_allocate_note_number`, P2b) ve boşluksuz olmak ZORUNDADIR; sefer/fatura numarasında boşluk
kabul edilir (BR-JOB-02), yalnızca benzersizlik şarttır.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.clock import today_istanbul
from app.core.tenant_scope import bind_tenant

_CALL = text(
    "DECLARE @v INT; EXEC dbo.sp_next_document_number :tenant, :kind, :year, @v OUTPUT; "
    "SELECT @v AS value"
)


_NEXT_DAILY = text(
    "DECLARE @v INT; EXEC dbo.sp_next_daily_sequence :tenant, :day, @v OUTPUT; SELECT @v AS value"
)

_ALLOCATE_NOTE = text(
    "DECLARE @v INT; EXEC dbo.sp_allocate_note_number :tenant, :series, @v OUTPUT; "
    "SELECT @v AS value"
)


class NumberingService:
    """Açık bir transaction GEREKTİRİR (yoksa prosedür THROW 50001 verir)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def _next(self, tenant_id: int, kind: str, year: int) -> int:
        bind_tenant(self._session, tenant_id)  # RLS etiketi: sayaç o şirketin satırı
        value = self._session.execute(
            _CALL, {"tenant": tenant_id, "kind": kind, "year": year}
        ).scalar_one()
        return int(value)

    def next_job_number(self, tenant_id: int) -> str:
        """`S-{yıl}-{6 hane}`. Yıl, oluşturma anındaki Europe/Istanbul yılıdır (D4)."""
        year = today_istanbul().year
        return f"S-{year}-{self._next(tenant_id, 'JOB', year):06d}"

    def next_invoice_number(self, tenant_id: int, invoice_year: int) -> str:
        """`F-{yıl}-{4 hane}`. Yıl, FATURA TARİHİNİN yılıdır (D4); P4'te kullanılır."""
        return f"F-{invoice_year}-{self._next(tenant_id, 'INVOICE', invoice_year):04d}"

    def next_daily_sequence(self, tenant_id: int, issue_date: date) -> int:
        """İrsaliyenin "Sıra" numarası: o gün şirketin kaçıncı irsaliyesi (1'den, boşluksuz).

        Çağıranın transaction'ında artar; iş geri alınırsa sıra da geri alınır. İptal edilen
        irsaliyeler sayılmaya devam eder. Yeni gün ilk çağrıda 1 verir.
        """
        bind_tenant(self._session, tenant_id)
        value = self._session.execute(
            _NEXT_DAILY, {"tenant": tenant_id, "day": issue_date}
        ).scalar_one()
        return int(value)

    def allocate_note_number(self, tenant_id: int, series_id: int) -> int:
        """Koçandan SIRADAKİ fiziksel numarayı alır (ADR-04). Boşluksuz olmak ZORUNDADIR.

        `sp_allocate_note_number` tek ifadelik `UPDATE ... OUTPUT deleted.next_number` ile atomik
        artırır; çağıranın transaction'ı geri alınırsa numara da geri alınır. Seri yok/pasif/
        tükenmiş/başka şirketin ise THROW 50002 (`SERIES_EXHAUSTED_OR_INACTIVE`) fırlatır; üst
        katman bunu `translate_db_errors` ile SERIES_EXHAUSTED'a çevirir.
        """
        bind_tenant(self._session, tenant_id)
        value = self._session.execute(
            _ALLOCATE_NOTE, {"tenant": tenant_id, "series": series_id}
        ).scalar_one()
        return int(value)
