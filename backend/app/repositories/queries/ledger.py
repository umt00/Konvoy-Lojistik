"""Cari ekstre ve bakiye sorguları (BR-LED-02/04). Salt-okunur, tek SQL, tenant filtreli.

Bakiye SAKLANMAZ, hesaplanır. Yürüyen bakiye pencere fonksiyonudur
(`SUM(...) OVER (ORDER BY entry_date, id ROWS UNBOUNDED PRECEDING)`); sayfalama pencere hesabından
SONRA uygulanır, yani sayfa 2'nin bakiyesi sayfa 1'i de kapsar.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, and_, case, exists, func, select
from sqlalchemy.orm import aliased

from app.models.invoice import Invoice
from app.models.ledger_entry import LedgerEntry
from app.models.party import Party
from app.repositories.base import TenantRepository, like_contains

CURRENCY = "TRY"  # MVP: tek para birimi (ADR-13)


@dataclass(frozen=True, slots=True)
class StatementRow:
    entry: LedgerEntry
    invoice_number: str | None
    reversed: bool
    balance: Decimal


@dataclass(frozen=True, slots=True)
class BalanceRowData:
    party_id: int
    party_name: str
    currency: str
    total_debit: Decimal
    total_credit: Decimal
    balance: Decimal
    entry_count: int
    last_entry_date: date | None


class LedgerQueries(TenantRepository[LedgerEntry]):
    model = LedgerEntry

    def _scope(self, party_id: int) -> list[Any]:
        return [
            LedgerEntry.tenant_id == self._tenant_id,
            LedgerEntry.party_id == party_id,
            LedgerEntry.currency == CURRENCY,
        ]

    def opening_balance(self, party_id: int, before: date | None) -> Decimal:
        """`before` tarihinden ÖNCEKİ hareketlerin bakiyesi (devir). `before=None` -> 0."""
        if before is None:
            return Decimal("0.00")
        value = self._session.execute(
            select(func.coalesce(func.sum(LedgerEntry.debit - LedgerEntry.credit), 0)).where(
                *self._scope(party_id), LedgerEntry.entry_date < before
            )
        ).scalar_one()
        return Decimal(str(value))

    def period_totals(
        self, party_id: int, date_from: date | None, date_to: date | None
    ) -> tuple[Decimal, Decimal]:
        stmt = select(
            func.coalesce(func.sum(LedgerEntry.debit), 0),
            func.coalesce(func.sum(LedgerEntry.credit), 0),
        ).where(*self._scope(party_id))
        if date_from is not None:
            stmt = stmt.where(LedgerEntry.entry_date >= date_from)
        if date_to is not None:
            stmt = stmt.where(LedgerEntry.entry_date <= date_to)
        debit, credit = self._session.execute(stmt).one()
        return Decimal(str(debit)), Decimal(str(credit))

    def statement_rows(
        self,
        party_id: int,
        date_from: date | None,
        date_to: date | None,
        opening: Decimal,
        *,
        page: int,
        page_size: int,
    ) -> tuple[list[StatementRow], int]:
        running = func.sum(LedgerEntry.debit - LedgerEntry.credit).over(
            order_by=(LedgerEntry.entry_date, LedgerEntry.id), rows=(None, 0)
        )
        reversal = aliased(LedgerEntry)
        is_reversed = case(
            (
                exists().where(
                    reversal.tenant_id == LedgerEntry.tenant_id,
                    reversal.reversal_of_id == LedgerEntry.id,
                ),
                1,
            ),
            else_=0,
        )
        stmt: Select[Any] = (
            select(
                LedgerEntry,
                Invoice.invoice_number,
                is_reversed.label("is_reversed"),
                (running + opening).label("running_balance"),
            )
            .outerjoin(
                Invoice,
                and_(
                    Invoice.tenant_id == LedgerEntry.tenant_id, Invoice.id == LedgerEntry.invoice_id
                ),
            )
            .where(*self._scope(party_id))
        )
        if date_from is not None:
            stmt = stmt.where(LedgerEntry.entry_date >= date_from)
        if date_to is not None:
            stmt = stmt.where(LedgerEntry.entry_date <= date_to)
        rows, total = self._paginate_rows(
            stmt, LedgerEntry.entry_date, LedgerEntry.id, page=page, page_size=page_size
        )
        return [
            StatementRow(entry, number, bool(flag), Decimal(str(balance)))
            for entry, number, flag, balance in rows
        ], total

    def balances(
        self, *, q: str | None, include_zero: bool, page: int, page_size: int
    ) -> tuple[list[BalanceRowData], int]:
        debit = func.sum(LedgerEntry.debit)
        credit = func.sum(LedgerEntry.credit)
        stmt: Select[Any] = (
            select(
                Party.id.label("party_id"),
                Party.name.label("party_name"),
                LedgerEntry.currency.label("currency"),
                debit.label("total_debit"),
                credit.label("total_credit"),
                (debit - credit).label("balance"),
                func.count(LedgerEntry.id).label("entry_count"),
                func.max(LedgerEntry.entry_date).label("last_entry_date"),
            )
            .join(
                Party,
                and_(Party.tenant_id == LedgerEntry.tenant_id, Party.id == LedgerEntry.party_id),
            )
            .where(LedgerEntry.tenant_id == self._tenant_id)
            .group_by(Party.id, Party.name, LedgerEntry.currency)
        )
        if q:
            stmt = stmt.where(Party.name.like(like_contains(q), escape="\\"))
        if not include_zero:
            stmt = stmt.having((debit - credit) != 0)
        rows, total = self._paginate_rows(
            stmt, (debit - credit).desc(), Party.name, Party.id, page=page, page_size=page_size
        )
        return [
            BalanceRowData(
                int(r.party_id),
                str(r.party_name),
                str(r.currency),
                Decimal(str(r.total_debit)),
                Decimal(str(r.total_credit)),
                Decimal(str(r.balance)),
                int(r.entry_count),
                r.last_entry_date,
            )
            for r in rows
        ], total
