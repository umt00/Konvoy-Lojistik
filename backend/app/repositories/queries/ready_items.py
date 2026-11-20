"""Faturaya hazır sefer sorgusu (BR-INV-01). TEK SQL, `NOT EXISTS` ile.

Hazır = sefer `DELIVERED` ∧ `UNBILLED` ∧ aktif (`ISSUED`) irsaliyesi var ∧ irsaliye aktif bir fatura
kalemine bağlı değil ∧ `customer_id` dolu ∧ `unit_price` dolu.

`include_incomplete=True`: müşterisi ya da fiyatı EKSİK teslim edilmiş seferler de gelir. Ay sonu
akışı "listele -> fiyatı eksikse gir" olduğu için fiyatsız seferin bir yerden görünmesi gerekir;
bunlar `ready=False` ile işaretlenir ve toplu fiyat girişine (`bulk-pricing`) beslenir.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, exists, select, true

from app.models.invoice_item import InvoiceItem
from app.models.party import Party
from app.models.transport_job import TransportJob
from app.models.transport_note import TransportNote
from app.repositories.base import TenantRepository


@dataclass(frozen=True, slots=True)
class ReadyItemRow:
    job: TransportJob
    note: TransportNote
    customer_name: str | None


class ReadyItemsQuery(TenantRepository[TransportJob]):
    model = TransportJob

    def search(
        self,
        *,
        customer_id: int | None,
        delivered_before: datetime | None,
        include_incomplete: bool,
        page: int,
        page_size: int,
    ) -> tuple[list[ReadyItemRow], int]:
        """`delivered_before`: teslim zamanı bu UTC anından ÖNCE (hariç sınır)."""
        tenant = self._tenant_id
        already_invoiced = exists().where(
            InvoiceItem.tenant_id == tenant,
            InvoiceItem.transport_note_id == TransportNote.id,
            InvoiceItem.is_active == true(),  # MSSQL: `= 1` (`IS 1` geçersiz)
        )
        stmt = (
            select(TransportJob, TransportNote, Party.name)
            .join(
                TransportNote,
                and_(
                    TransportNote.tenant_id == TransportJob.tenant_id,
                    TransportNote.job_id == TransportJob.id,
                    TransportNote.status == "ISSUED",
                ),
            )
            .outerjoin(
                Party,
                and_(
                    Party.tenant_id == TransportJob.tenant_id,
                    Party.id == TransportJob.customer_id,
                ),
            )
            .where(
                TransportJob.tenant_id == tenant,
                TransportJob.execution_status == "DELIVERED",
                TransportJob.invoicing_status == "UNBILLED",
                ~already_invoiced,
            )
        )
        if not include_incomplete:
            stmt = stmt.where(
                TransportJob.customer_id.is_not(None), TransportJob.unit_price.is_not(None)
            )
        if customer_id is not None:
            stmt = stmt.where(TransportJob.customer_id == customer_id)
        if delivered_before is not None:
            stmt = stmt.where(TransportJob.delivered_at < delivered_before)
        rows, total = self._paginate_rows(
            stmt, TransportJob.delivered_at, TransportJob.id, page=page, page_size=page_size
        )
        return [ReadyItemRow(*row) for row in rows], total
