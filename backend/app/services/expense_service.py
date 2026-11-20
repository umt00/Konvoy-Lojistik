"""Gider servisi (P5): araca (ve opsiyonel sefere) işlenen masraflar.

  BR-EXP-01  Gider araca bağlıdır; sefer opsiyoneldir. Sefer verilip aracı farklıysa gider YİNE DE
             kaydedilir ve yanıtta `warnings[]` döner (dorse/araç değişimi olabilir).
  BR-EXP-02  Gider hiçbir şekilde fatura ya da müşteri carisine yazılmaz. Bu servis fatura/cari
             tablolarına ve servislerine HİÇ dokunmaz (`test_expenses.py` SQL düzeyinde kanıtlar).
  BR-EXP-03  Silme yok; `is_cancelled = 1`. İptal geri alınmaz; düzeltme = iptal + yeni gider.

Gider düzenlenmez (şartnamede düzenleme ucu yok): hatalı gider iptal edilip yenisi girilir; böylece
her değişiklik denetim izinde görünür. İptal gerekçesi denetim kaydındadır (tabloda kolon yok).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from app.core.clock import today_istanbul
from app.core.context import RequestContext
from app.core.db_errors import translate_db_errors
from app.core.envelope import ErrorDetail
from app.core.errors import AppError, ErrorCode
from app.core.money import q_money
from app.core.permissions import Permission
from app.models.expense import Expense
from app.repositories.expense_repository import ExpenseFilter, ExpenseRepository, ExpenseRow
from app.repositories.transport_job_repository import TransportJobRepository
from app.schemas.expense import ExpenseCreate, ExpenseOut, ExpenseWarning
from app.services.audit_service import (
    AuditAction,
    AuditActor,
    AuditEntity,
    AuditService,
    created,
    detail,
    diff,
)
from app.services.guards import not_found, require
from app.services.master_refs import MasterDataRefs

CURRENCY = "TRY"  # MVP: tek para birimi (ADR-13)


def _invalid(field: str, rule: str, message: str) -> AppError:
    return AppError(ErrorCode.VALIDATION_ERROR, message, [ErrorDetail(field=field, rule=rule)])


def _out(row: ExpenseRow) -> ExpenseOut:
    expense = row.expense
    warnings: list[ExpenseWarning] = []
    # BR-EXP-01: seferin aracı biliniyorsa ve farklıysa UYARI (engel değil). Sefer yoksa ya da
    # seferin aracı henüz atanmamışsa `job_vehicle_id` boştur: uyarı yok.
    if row.job_vehicle_id is not None and row.job_vehicle_id != expense.vehicle_id:
        warnings.append(
            ExpenseWarning(
                code="VEHICLE_MISMATCH",
                field="job_id",
                message=f"{row.job_number} seferi başka araçla yapılmış; gider yine de kaydedildi.",
            )
        )
    return ExpenseOut(
        id=expense.id,
        vehicle_id=expense.vehicle_id,
        vehicle_plate=row.vehicle_plate,
        job_id=expense.job_id,
        job_number=row.job_number,
        expense_type=expense.expense_type,  # type: ignore[arg-type]
        amount=q_money(expense.amount),  # yanıt kanonik ölçekte (DECIMAL(18,2))
        currency=expense.currency,
        expense_date=expense.expense_date,
        document_reference=expense.document_reference,
        description=expense.description,
        is_cancelled=bool(expense.is_cancelled),
        created_at=expense.created_at,
        warnings=warnings,
    )


class ExpenseService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._audit = AuditService(session)

    # ------------------------------------------------------------------------------- okuma

    def search(
        self, ctx: RequestContext, criteria: ExpenseFilter, *, page: int, page_size: int
    ) -> tuple[list[ExpenseOut], int]:
        require(ctx, Permission.EXPENSE_READ)
        if (
            criteria.date_from is not None
            and criteria.date_to is not None
            and criteria.date_to < criteria.date_from
        ):
            raise _invalid("to", "range", "Bitiş tarihi başlangıçtan önce olamaz.")
        with self._session.begin():
            rows, total = ExpenseRepository(self._session, ctx.tenant_id).search(
                criteria, page=page, page_size=page_size
            )
            return [_out(row) for row in rows], total

    def get(self, ctx: RequestContext, expense_id: int) -> ExpenseOut:
        require(ctx, Permission.EXPENSE_READ)
        with self._session.begin():
            row = ExpenseRepository(self._session, ctx.tenant_id).get_view(expense_id)
            if row is None:
                raise not_found("Gider")
            return _out(row)

    # ------------------------------------------------------------------------------- yazma

    def create(self, ctx: RequestContext, data: ExpenseCreate) -> ExpenseOut:
        """BR-EXP-01: araç zorunlu, sefer opsiyonel. Pasif araç KABUL edilir: satılmış ya da devre
        dışı araca ait geç gelen fiş (yakıt ekstresi vb.) yine de kaydedilebilmeli."""
        require(ctx, Permission.EXPENSE_WRITE)
        self._not_in_future(data.expense_date)
        tenant_id = ctx.tenant_id
        with translate_db_errors(), self._session.begin():
            vehicle = MasterDataRefs(self._session, tenant_id).load_vehicle(data.vehicle_id)
            if vehicle is None:
                raise _invalid("vehicle_id", "not_found", "Seçilen araç bulunamadı.")
            if (
                data.job_id is not None
                and TransportJobRepository(self._session, tenant_id).get(data.job_id) is None
            ):
                raise _invalid("job_id", "not_found", "Seçilen sefer bulunamadı.")
            repo = ExpenseRepository(self._session, tenant_id)
            expense = repo.add(
                Expense(
                    vehicle_id=vehicle.id,
                    job_id=data.job_id,
                    expense_type=data.expense_type,
                    amount=q_money(data.amount),
                    currency=CURRENCY,
                    expense_date=data.expense_date,
                    document_reference=data.document_reference,
                    description=data.description,
                    is_cancelled=False,
                    created_by=ctx.user_id,
                )
            )
            self._audit.record(
                tenant_id=tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.EXPENSE_RECORDED,
                entity_type=AuditEntity.EXPENSE,
                entity_id=expense.id,
                changes=created(
                    {
                        "vehicle_id": expense.vehicle_id,
                        "job_id": expense.job_id,
                        "expense_type": expense.expense_type,
                        "amount": expense.amount,
                        "expense_date": expense.expense_date,
                        "document_reference": expense.document_reference,
                    }
                ),
            )
            return self._view(repo, expense.id)

    def cancel(self, ctx: RequestContext, expense_id: int, reason: str) -> ExpenseOut:
        """BR-EXP-03: iptal (silme yok). İptal edilen gider tekrar iptal edilmez, geri açılmaz."""
        require(ctx, Permission.EXPENSE_WRITE)
        reason_text = reason.strip()
        if not reason_text:
            raise _invalid("reason", "required", "İptal gerekçesi yazılmalı.")
        tenant_id = ctx.tenant_id
        with translate_db_errors(), self._session.begin():
            repo = ExpenseRepository(self._session, tenant_id)
            expense = repo.get_for_update(expense_id)
            if expense is None:
                raise not_found("Gider")
            if expense.is_cancelled:
                raise AppError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "Bu gider zaten iptal edilmiş.",
                    [ErrorDetail(field="is_cancelled", rule="BR-EXP-03")],
                )
            expense.is_cancelled = True
            self._session.flush()
            self._audit.record(
                tenant_id=tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.EXPENSE_CANCELLED,
                entity_type=AuditEntity.EXPENSE,
                entity_id=expense.id,
                changes={
                    **diff({"is_cancelled": False}, {"is_cancelled": True}),
                    **detail(
                        reason=reason_text,
                        amount=expense.amount,
                        expense_type=expense.expense_type,
                    ),
                },
            )
            return self._view(repo, expense.id)

    @staticmethod
    def _not_in_future(day: date) -> None:
        if day > today_istanbul():
            raise _invalid("expense_date", "future", "Tarih gelecekte olamaz.")

    @staticmethod
    def _view(repo: ExpenseRepository, expense_id: int) -> ExpenseOut:
        row = repo.get_view(expense_id)
        if row is None:  # az önce yazdığımız kayıt: olmamalı
            raise not_found("Gider")
        return _out(row)
