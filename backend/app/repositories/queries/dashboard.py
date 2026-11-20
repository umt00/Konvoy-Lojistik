"""Özet ekranı sorguları (P7). Salt-okunur, her biri TEK SQL, her biri tenant filtreli.

Toplamlar veritabanında hesaplanır; Python yalnız biçimlendirir. Kural kimlikleri:
  * Faturaya hazır = BR-INV-01 (teslim edilmiş ∧ UNBILLED ∧ aktif irsaliye ∧ aktif kalemi yok ∧
    müşteri ve fiyat dolu) ve BR-INV-03 (kalem tutarı) ile AYNI tanım (`pricing.line_for_job`).
  * İptal edilmiş gider ve iptal/taslak fatura HİÇBİR toplama girmez.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, case, exists, false, func, or_, select, true

from app.models.expense import Expense
from app.models.invoice import Invoice
from app.models.invoice_item import InvoiceItem
from app.models.ledger_entry import LedgerEntry
from app.models.party import Party
from app.models.transport_job import TransportJob
from app.models.transport_note import TransportNote
from app.models.vehicle import Vehicle
from app.repositories.base import TenantRepository
from app.repositories.queries.ledger import CURRENCY

TOP_DEBTORS = 5
TOP_VEHICLES = 10


@dataclass(frozen=True, slots=True)
class JobCounts:
    draft: int
    dispatched: int
    delivered_in_period: int
    cancelled_in_period: int


@dataclass(frozen=True, slots=True)
class UnbilledTotals:
    ready_count: int
    ready_total: Decimal
    incomplete_count: int


@dataclass(frozen=True, slots=True)
class DebtorRow:
    party_id: int
    party_name: str
    balance: Decimal


@dataclass(frozen=True, slots=True)
class DebtorTotals:
    top: list[DebtorRow]
    debtor_count: int
    total_receivable: Decimal


@dataclass(frozen=True, slots=True)
class VehicleTotal:
    vehicle_id: int
    plate: str
    total: Decimal
    count: int


def _dec(value: object) -> Decimal:
    return Decimal(str(value if value is not None else 0))


class DashboardQueries(TenantRepository[TransportJob]):
    model = TransportJob

    # ------------------------------------------------------------------------------ işler

    def job_counts(self, delivered_from: datetime, delivered_before: datetime) -> JobCounts:
        """Taslak/yolda: ŞU AN. Teslim/iptal: DÖNEM (UTC sınırları, İstanbul gününden türetilir)."""
        job = TransportJob
        in_window = and_(job.delivered_at >= delivered_from, job.delivered_at < delivered_before)
        cancelled_window = and_(job.updated_at >= delivered_from, job.updated_at < delivered_before)
        row = self._session.execute(
            select(
                func.count(case((job.execution_status == "DRAFT", 1))),
                func.count(case((job.execution_status == "DISPATCHED", 1))),
                func.count(case((and_(job.execution_status == "DELIVERED", in_window), 1))),
                func.count(case((and_(job.execution_status == "CANCELLED", cancelled_window), 1))),
            ).where(job.tenant_id == self._tenant_id)
        ).one()
        return JobCounts(*(int(v) for v in row))

    def unbilled(self) -> UnbilledTotals:
        """Teslim edilmiş, faturaya girmemiş işler: hazır (tam fiyatlı) ve eksik olanlar."""
        job = TransportJob
        quantity = func.coalesce(job.billable_quantity, job.actual_quantity)
        per_trip = job.price_type == "PER_TRIP"
        # BR-INV-03: PER_TRIP -> birim fiyat; PER_UNIT -> ROUND(miktar x birim fiyat, 2).
        line_total = case(
            (per_trip, job.unit_price), else_=func.round(quantity * job.unit_price, 2)
        )
        complete = and_(
            job.customer_id.is_not(None),
            job.unit_price.is_not(None),
            or_(per_trip, and_(quantity > 0, job.unit.is_not(None))),
        )
        already_invoiced = exists().where(
            InvoiceItem.tenant_id == self._tenant_id,
            InvoiceItem.transport_note_id == TransportNote.id,
            InvoiceItem.is_active == true(),  # MSSQL: `= 1` (`IS 1` geçersiz)
        )
        row = self._session.execute(
            select(
                func.count(case((complete, 1))),
                func.coalesce(func.sum(case((complete, line_total))), 0),
                func.count(case((~complete, 1))),
            )
            .select_from(job)
            .join(
                TransportNote,
                and_(
                    TransportNote.tenant_id == job.tenant_id,
                    TransportNote.job_id == job.id,
                    TransportNote.status == "ISSUED",
                ),
            )
            .where(
                job.tenant_id == self._tenant_id,
                job.execution_status == "DELIVERED",
                job.invoicing_status == "UNBILLED",
                ~already_invoiced,
            )
        ).one()
        return UnbilledTotals(int(row[0]), _dec(row[1]), int(row[2]))

    # ------------------------------------------------------------------------------ cari

    def debtors(self) -> DebtorTotals:
        """Bakiyesi POZİTİF müşteriler (borç − alacak). Avans (negatif) listede ve toplamda YOK."""
        balance = func.sum(LedgerEntry.debit - LedgerEntry.credit)
        grouped = (
            select(
                LedgerEntry.party_id.label("party_id"),
                balance.label("balance"),
            )
            .where(LedgerEntry.tenant_id == self._tenant_id, LedgerEntry.currency == CURRENCY)
            .group_by(LedgerEntry.party_id)
            .having(balance > 0)
            .subquery()
        )
        top_rows = self._session.execute(
            select(Party.id, Party.name, grouped.c.balance)
            .join(grouped, grouped.c.party_id == Party.id)
            .where(Party.tenant_id == self._tenant_id)
            .order_by(grouped.c.balance.desc(), Party.name, Party.id)
            .limit(TOP_DEBTORS)
        ).all()
        count, total = self._session.execute(
            select(func.count(), func.coalesce(func.sum(grouped.c.balance), 0))
        ).one()
        return DebtorTotals(
            [DebtorRow(int(r[0]), str(r[1]), _dec(r[2])) for r in top_rows],
            int(count),
            _dec(total),
        )

    # ------------------------------------------------------------------------------ aylık

    def invoiced_by_month(
        self, date_from: date, date_to: date
    ) -> dict[tuple[int, int], tuple[Decimal, int]]:
        """DÜZENLENMİŞ faturaların ara toplamı (KDV HARİÇ). Taslak ve iptal HARİÇ."""
        year, month = func.year(Invoice.invoice_date), func.month(Invoice.invoice_date)
        rows = self._session.execute(
            select(year, month, func.sum(Invoice.subtotal), func.count())
            .where(
                Invoice.tenant_id == self._tenant_id,
                Invoice.status == "ISSUED",
                Invoice.invoice_date >= date_from,
                Invoice.invoice_date <= date_to,
            )
            .group_by(year, month)
        ).all()
        return {(int(r[0]), int(r[1])): (_dec(r[2]), int(r[3])) for r in rows}

    def expenses_by_month(
        self, date_from: date, date_to: date
    ) -> dict[tuple[int, int], tuple[Decimal, int]]:
        """İptal edilmemiş giderler (KDV DAHİL)."""
        year, month = func.year(Expense.expense_date), func.month(Expense.expense_date)
        rows = self._session.execute(
            select(year, month, func.sum(Expense.amount), func.count())
            .where(*self._expense_scope(date_from, date_to))
            .group_by(year, month)
        ).all()
        return {(int(r[0]), int(r[1])): (_dec(r[2]), int(r[3])) for r in rows}

    def vehicle_expenses(self, date_from: date, date_to: date) -> list[VehicleTotal]:
        total = func.sum(Expense.amount)
        rows: Any = self._session.execute(
            select(Expense.vehicle_id, Vehicle.plate_number, total, func.count())
            .join(
                Vehicle,
                and_(Vehicle.tenant_id == Expense.tenant_id, Vehicle.id == Expense.vehicle_id),
            )
            .where(*self._expense_scope(date_from, date_to))
            .group_by(Expense.vehicle_id, Vehicle.plate_number)
            .order_by(total.desc(), Vehicle.plate_number)
            .limit(TOP_VEHICLES)
        ).all()
        return [VehicleTotal(int(r[0]), str(r[1]), _dec(r[2]), int(r[3])) for r in rows]

    def _expense_scope(self, date_from: date, date_to: date) -> list[Any]:
        return [
            Expense.tenant_id == self._tenant_id,
            Expense.is_cancelled == false(),  # MSSQL: `= 0` (`IS 0` geçersiz)
            Expense.expense_date >= date_from,
            Expense.expense_date <= date_to,
        ]
