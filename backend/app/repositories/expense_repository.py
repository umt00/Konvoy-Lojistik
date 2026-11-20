"""Gider (expenses) veri erişimi. İş kuralı içermez (ADR-06).

Gider fatura/cari tablolarına HİÇ dokunmaz (BR-EXP-02); bu modül onları import etmez.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import Select, and_, false, select

from app.models.expense import Expense
from app.models.transport_job import TransportJob
from app.models.vehicle import Vehicle
from app.repositories.base import TenantRepository


@dataclass(frozen=True, slots=True)
class ExpenseRow:
    expense: Expense
    vehicle_plate: str
    job_number: str | None
    job_vehicle_id: int | None


@dataclass(frozen=True, slots=True)
class ExpenseFilter:
    vehicle_id: int | None = None
    job_id: int | None = None
    date_from: date | None = None
    date_to: date | None = None
    include_cancelled: bool = False


class ExpenseRepository(TenantRepository[Expense]):
    model = Expense

    def add(self, expense: Expense) -> Expense:
        expense.tenant_id = self._tenant_id
        self._session.add(expense)
        self._session.flush()
        return expense

    def get_for_update(self, expense_id: int) -> Expense | None:
        """Gideri KİLİTLEYEREK okur (`UPDLOCK, ROWLOCK`): aynı gideri iptal eden iki istek
        sıraya girer."""
        stmt = (
            select(Expense)
            .where(Expense.tenant_id == self._tenant_id, Expense.id == expense_id)
            .with_hint(Expense, "WITH (UPDLOCK, ROWLOCK)", "mssql")
            .execution_options(populate_existing=True)
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def _view(self) -> Select[Any]:
        return (
            select(Expense, Vehicle.plate_number, TransportJob.job_number, TransportJob.vehicle_id)
            .join(
                Vehicle,
                and_(Vehicle.tenant_id == Expense.tenant_id, Vehicle.id == Expense.vehicle_id),
            )
            .outerjoin(
                TransportJob,
                and_(
                    TransportJob.tenant_id == Expense.tenant_id, TransportJob.id == Expense.job_id
                ),
            )
            .where(Expense.tenant_id == self._tenant_id)
        )

    def get_view(self, expense_id: int) -> ExpenseRow | None:
        row = self._session.execute(self._view().where(Expense.id == expense_id)).one_or_none()
        return ExpenseRow(*row) if row is not None else None

    def search(
        self, criteria: ExpenseFilter, *, page: int, page_size: int
    ) -> tuple[list[ExpenseRow], int]:
        stmt = self._view()
        if not criteria.include_cancelled:
            stmt = stmt.where(Expense.is_cancelled == false())  # MSSQL: `= 0` (`IS 0` geçersiz)
        if criteria.vehicle_id is not None:
            stmt = stmt.where(Expense.vehicle_id == criteria.vehicle_id)
        if criteria.job_id is not None:
            stmt = stmt.where(Expense.job_id == criteria.job_id)
        if criteria.date_from is not None:
            stmt = stmt.where(Expense.expense_date >= criteria.date_from)
        if criteria.date_to is not None:
            stmt = stmt.where(Expense.expense_date <= criteria.date_to)
        rows, total = self._paginate_rows(
            stmt, Expense.expense_date.desc(), Expense.id.desc(), page=page, page_size=page_size
        )
        return [ExpenseRow(*row) for row in rows], total
