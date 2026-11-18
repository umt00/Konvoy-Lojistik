"""Faturalama servisi (P4). Bu adımda yalnızca OKUMA: faturaya hazır seferler (BR-INV-01).

Taslak, düzenleme ve iptal sonraki adımlarda eklenir. Fiyat önizlemesi `pricing` saf
fonksiyonlarıyla hesaplanır; hesap kuralı burada tekrarlanmaz.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from app.core.clock import istanbul_day_end_utc
from app.core.context import RequestContext
from app.core.permissions import Permission
from app.repositories.queries.ready_items import ReadyItemRow, ReadyItemsQuery
from app.schemas.invoice import (
    ReadyItem,
)
from app.services.guards import require
from app.services.pricing import (
    PricingError,
    line_for_job,
)


def _ready_item(row: ReadyItemRow) -> ReadyItem:
    job, note = row.job, row.note
    missing: list[str] = []
    if job.customer_id is None:
        missing.append("customer_id")
    preview_quantity = preview_unit = preview_total = None
    try:
        line = line_for_job(
            price_type=job.price_type,
            actual_quantity=job.actual_quantity,
            billable_quantity=job.billable_quantity,
            unit=job.unit,
            unit_price=job.unit_price,
        )
        preview_quantity, preview_unit, preview_total = line.quantity, line.unit, line.total
    except PricingError as exc:
        missing.append(exc.field)
    return ReadyItem(
        job_id=job.id,
        job_number=job.job_number,
        note_id=note.id,
        document_number=note.document_number,
        issue_date=note.issue_date,
        delivered_at=job.delivered_at,  # type: ignore[arg-type]  # DELIVERED seferde her zaman dolu
        customer_id=job.customer_id,
        customer_name=row.customer_name,
        shipper_title=note.ss_shipper_title,
        receiver_title=note.ss_receiver_title,
        origin=note.ss_origin,
        destination=note.ss_destination,
        cargo_description=note.ss_cargo_description,
        vehicle_plate=note.ss_vehicle_plate,
        actual_quantity=job.actual_quantity,
        billable_quantity=job.billable_quantity,
        unit=job.unit,  # type: ignore[arg-type]
        price_type=job.price_type,  # type: ignore[arg-type]
        unit_price=job.unit_price,
        row_version=bytes(job.row_version).hex(),
        preview_quantity=preview_quantity,
        preview_unit=preview_unit,
        preview_total=preview_total,
        ready=not missing,
        missing_fields=missing,
    )


class InvoiceService:
    def __init__(self, session: Session) -> None:
        self._session = session

    def ready_items(
        self,
        ctx: RequestContext,
        *,
        customer_id: int | None,
        to_date: date | None,
        include_incomplete: bool,
        page: int,
        page_size: int,
    ) -> tuple[list[ReadyItem], int]:
        """`to_date`: İstanbul yerel günü; o gün DAHİL teslim edilenler."""
        require(ctx, Permission.INVOICE_READ)
        delivered_before = istanbul_day_end_utc(to_date) if to_date is not None else None
        with self._session.begin():
            rows, total = ReadyItemsQuery(self._session, ctx.tenant_id).search(
                customer_id=customer_id,
                delivered_before=delivered_before,
                include_incomplete=include_incomplete,
                page=page,
                page_size=page_size,
            )
            return [_ready_item(row) for row in rows], total
