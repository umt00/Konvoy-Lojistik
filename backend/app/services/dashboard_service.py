"""Özet ekranı servisi (P7): tek istekte beş kart; her kart kendi verisinin izniyle korunur.

  jobs               <- transport:read   (herkes: en az bu kart gelir)
  unbilled           <- invoice:read
  debtors            <- ledger:read
  monthly.invoiced   <- invoice:read       monthly.expenses <- expense:read
  vehicle_expenses   <- expense:read

Yeni izin yoktur. İzni olmayan role ilgili alan `null` gelir (bölümün verisi sorgulanMAZ bile).
Dönem: bu ay DAHİL `months` ay; ilk günden bu ayın son gününe kadar (İstanbul takvimi).

Para: fatura tutarı KDV HARİÇ (ara toplam), gider KDV DAHİL. Kâr/zarar HESAPLANMAZ; yanıtta uyarı
notu döner.
"""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.clock import istanbul_day_end_utc, today_istanbul
from app.core.context import RequestContext
from app.core.money import q_money
from app.core.permissions import Permission, permissions_of
from app.repositories.queries.dashboard import DashboardQueries
from app.schemas.dashboard import (
    DashboardSummary,
    Debtor,
    DebtorsCard,
    JobsCard,
    MonthPoint,
    UnbilledCard,
    VehicleExpense,
)
from app.services.guards import require

_ZERO = (Decimal(0), 0)
MONTHLY_NOTE = (
    "Fatura tutarları KDV hariçtir (ara toplam), gider tutarları KDV dahildir; bu yüzden "
    "ikisinin farkı kâr değildir ve hesaplanmaz."
)


def period_of(today: date, months: int) -> tuple[date, date]:
    """Bu ay DAHİL `months` ay: (ilk ayın ilk günü, bu ayın son günü)."""
    index = today.year * 12 + (today.month - 1) - (months - 1)
    first = date(index // 12, index % 12 + 1, 1)
    last = date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])
    return first, last


def month_keys(first: date, months: int) -> list[tuple[int, int]]:
    base = first.year * 12 + (first.month - 1)
    return [((base + i) // 12, (base + i) % 12 + 1) for i in range(months)]


class DashboardService:
    def __init__(self, session: Session) -> None:
        self._session = session

    def summary(self, ctx: RequestContext, months: int) -> DashboardSummary:
        require(ctx, Permission.TRANSPORT_READ)
        allowed = permissions_of(ctx.role)
        date_from, date_to = period_of(today_istanbul(), months)
        # Teslim/iptal sayıları UTC saklanan zaman damgalarına İstanbul gün sınırıyla bakar.
        window_start = istanbul_day_end_utc(date.fromordinal(date_from.toordinal() - 1))
        window_end = istanbul_day_end_utc(date_to)

        with self._session.begin():
            queries = DashboardQueries(self._session, ctx.tenant_id)
            jobs = unbilled = debtors = monthly = vehicles = None

            counts = queries.job_counts(window_start, window_end)
            jobs = JobsCard(
                draft=counts.draft,
                dispatched=counts.dispatched,
                open_total=counts.draft + counts.dispatched,
                delivered_in_period=counts.delivered_in_period,
                cancelled_in_period=counts.cancelled_in_period,
            )
            if Permission.INVOICE_READ in allowed:
                totals = queries.unbilled()
                unbilled = UnbilledCard(
                    ready_count=totals.ready_count,
                    ready_total=q_money(totals.ready_total),
                    incomplete_count=totals.incomplete_count,
                )
            if Permission.LEDGER_READ in allowed:
                owed = queries.debtors()
                debtors = DebtorsCard(
                    top=[
                        Debtor(
                            party_id=d.party_id, party_name=d.party_name, balance=q_money(d.balance)
                        )
                        for d in owed.top
                    ],
                    debtor_count=owed.debtor_count,
                    total_receivable=q_money(owed.total_receivable),
                )

            can_invoices = Permission.INVOICE_READ in allowed
            can_expenses = Permission.EXPENSE_READ in allowed
            if can_invoices or can_expenses:
                invoiced = queries.invoiced_by_month(date_from, date_to) if can_invoices else {}
                spent = queries.expenses_by_month(date_from, date_to) if can_expenses else {}
                monthly = [
                    MonthPoint(
                        month=f"{year:04d}-{month:02d}",
                        invoiced=q_money(invoiced.get((year, month), _ZERO)[0])
                        if can_invoices
                        else None,
                        invoice_count=invoiced.get((year, month), _ZERO)[1]
                        if can_invoices
                        else None,
                        expenses=q_money(spent.get((year, month), _ZERO)[0])
                        if can_expenses
                        else None,
                        expense_count=spent.get((year, month), _ZERO)[1] if can_expenses else None,
                    )
                    for year, month in month_keys(date_from, months)
                ]
            if can_expenses:
                vehicles = [
                    VehicleExpense(
                        vehicle_id=v.vehicle_id,
                        plate=v.plate,
                        total=q_money(v.total),
                        count=v.count,
                    )
                    for v in queries.vehicle_expenses(date_from, date_to)
                ]

        return DashboardSummary(
            months=months,
            date_from=date_from,
            date_to=date_to,
            jobs=jobs,
            unbilled=unbilled,
            debtors=debtors,
            monthly=monthly,
            monthly_note=MONTHLY_NOTE if monthly is not None else None,
            vehicle_expenses=vehicles,
        )
