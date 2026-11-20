"""Fatura (invoices) ve kalem (invoice_items) veri erişimi. İş kuralı içermez (ADR-06)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import Select, and_, func, or_, select, true

from app.models.invoice import Invoice
from app.models.invoice_item import InvoiceItem
from app.models.party import Party
from app.models.transport_note import TransportNote
from app.repositories.base import TenantRepository, like_contains


@dataclass(frozen=True, slots=True)
class InvoiceRow:
    invoice: Invoice
    customer_name: str | None
    item_count: int


@dataclass(frozen=True, slots=True)
class InvoiceItemRow:
    item: InvoiceItem
    document_number: str


@dataclass(frozen=True, slots=True)
class InvoiceFilter:
    status: str | None = None
    customer_id: int | None = None
    date_from: date | None = None
    date_to: date | None = None
    q: str | None = None


class InvoiceRepository(TenantRepository[Invoice]):
    model = Invoice

    def get(self, invoice_id: int) -> Invoice | None:
        return self._session.execute(
            self._select().where(Invoice.id == invoice_id)
        ).scalar_one_or_none()

    def get_for_update(self, invoice_id: int) -> Invoice | None:
        """Faturayı KİLİTLEYEREK okur (`UPDLOCK, ROWLOCK`, ADR-04). Kilit sırası: fatura -> sefer ->
        irsaliye. `populate_existing`: kilitsiz yüklenmiş bayat nesne güncel değerle yenilenir."""
        stmt = (
            select(Invoice)
            .where(Invoice.tenant_id == self._tenant_id, Invoice.id == invoice_id)
            .with_hint(Invoice, "WITH (UPDLOCK, ROWLOCK)", "mssql")
            .execution_options(populate_existing=True)
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def add(self, invoice: Invoice) -> Invoice:
        invoice.tenant_id = self._tenant_id
        self._session.add(invoice)
        self._session.flush()
        return invoice

    def add_item(self, item: InvoiceItem) -> InvoiceItem:
        item.tenant_id = self._tenant_id
        self._session.add(item)
        self._session.flush()
        return item

    def _view(self) -> Select[Any]:
        item_count = (
            select(func.count(InvoiceItem.id))
            .where(InvoiceItem.tenant_id == Invoice.tenant_id, InvoiceItem.invoice_id == Invoice.id)
            .correlate(Invoice)
            .scalar_subquery()
        )
        return (
            select(Invoice, Party.name, item_count)
            .outerjoin(
                Party, and_(Party.tenant_id == Invoice.tenant_id, Party.id == Invoice.customer_id)
            )
            .where(Invoice.tenant_id == self._tenant_id)
        )

    def get_view(self, invoice_id: int) -> InvoiceRow | None:
        row = self._session.execute(self._view().where(Invoice.id == invoice_id)).one_or_none()
        return InvoiceRow(*row) if row is not None else None

    def search(
        self, criteria: InvoiceFilter, *, page: int, page_size: int
    ) -> tuple[list[InvoiceRow], int]:
        stmt = self._view()
        if criteria.status is not None:
            stmt = stmt.where(Invoice.status == criteria.status)
        if criteria.customer_id is not None:
            stmt = stmt.where(Invoice.customer_id == criteria.customer_id)
        if criteria.date_from is not None:
            stmt = stmt.where(Invoice.invoice_date >= criteria.date_from)
        if criteria.date_to is not None:
            stmt = stmt.where(Invoice.invoice_date <= criteria.date_to)
        if criteria.q:
            pattern = like_contains(criteria.q)
            stmt = stmt.where(
                or_(
                    Invoice.invoice_number.like(pattern, escape="\\"),
                    Invoice.external_invoice_number.like(pattern, escape="\\"),
                    Party.name.like(pattern, escape="\\"),
                )
            )
        rows, total = self._paginate_rows(stmt, Invoice.id.desc(), page=page, page_size=page_size)
        return [InvoiceRow(*row) for row in rows], total

    def items(self, invoice_id: int, *, only_active: bool = True) -> list[InvoiceItem]:
        """Faturanın kalem NESNELERİ (güncellenebilir). `only_active`: serbest bırakılmamışlar."""
        stmt = self._session.query(InvoiceItem).filter(
            InvoiceItem.tenant_id == self._tenant_id, InvoiceItem.invoice_id == invoice_id
        )
        if only_active:
            stmt = stmt.filter(InvoiceItem.is_active == true())
        return list(stmt.order_by(InvoiceItem.id))

    def items_for(self, invoice_id: int) -> list[InvoiceItemRow]:
        stmt = (
            select(InvoiceItem, TransportNote.document_number)
            .join(
                TransportNote,
                and_(
                    TransportNote.tenant_id == InvoiceItem.tenant_id,
                    TransportNote.id == InvoiceItem.transport_note_id,
                ),
            )
            .where(InvoiceItem.tenant_id == self._tenant_id, InvoiceItem.invoice_id == invoice_id)
            .order_by(InvoiceItem.id)
        )
        return [InvoiceItemRow(*row) for row in self._session.execute(stmt).all()]
