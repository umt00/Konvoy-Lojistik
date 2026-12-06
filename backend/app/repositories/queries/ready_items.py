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

from sqlalchemy import and_, exists, func, or_, select, true
from sqlalchemy.sql.elements import ColumnElement

from app.models.invoice_item import InvoiceItem
from app.models.party import Party
from app.models.transport_job import TransportJob
from app.models.transport_note import TransportNote
from app.repositories.base import TenantRepository


def ready_pricing_condition() -> ColumnElement[bool]:
    """BR-INV-01: pano ve havuzda aynı, NULL döndürmeyen hazır olma koşulu."""
    job = TransportJob
    quantity = func.coalesce(job.billable_quantity, job.actual_quantity, 0)
    return and_(
        job.customer_id.is_not(None),
        job.unit_price.is_not(None),
        or_(job.price_type == "PER_TRIP", and_(quantity > 0, job.unit.is_not(None))),
    )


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
        only_incomplete: bool = False,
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
        complete = ready_pricing_condition()
        if only_incomplete:
            stmt = stmt.where(~complete)
        elif not include_incomplete:
            stmt = stmt.where(complete)
        if customer_id is not None:
            stmt = stmt.where(TransportJob.customer_id == customer_id)
        if delivered_before is not None:
            stmt = stmt.where(TransportJob.delivered_at < delivered_before)
        rows, total = self._paginate_rows(
            stmt, TransportJob.delivered_at, TransportJob.id, page=page, page_size=page_size
        )
        return [ReadyItemRow(*row) for row in rows], total
