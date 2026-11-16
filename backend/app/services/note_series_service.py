"""Koçan aralıkları (matbu irsaliye defteri, ADR-03). İş kuralları burada (ADR-06).

Kurallar:
  * Aynı seri kodunda aralıklar ÇAKIŞAMAZ; pasif/eski aralıklar da sayılır, çünkü o numaralar
    zaten basılmış belgelerde kullanılmış olabilir (yoksa numara yeniden kullanılır, BR-NOTE-08).
  * Bir seri kodunda aynı anda tek AKTİF aralık olur. Mevcut aktif aralık TÜKENMİŞSE yeni aralık
    eklenirken otomatik pasifleştirilir (D7); tükenmemişse önce elle pasifleştirilmesi istenir.
  * `next_number` burada değişmez; numara tahsisi sp_allocate_note_number ile yapılır (ADR-04).
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.context import RequestContext
from app.core.db_errors import translate_db_errors
from app.core.envelope import ErrorDetail
from app.core.errors import AppError, ErrorCode
from app.core.permissions import Permission
from app.models.note_series import NoteSeries
from app.repositories.note_series_repository import NoteSeriesRepository
from app.schemas.master_data import NoteSeriesCreate, NoteSeriesOut
from app.services.audit_service import (
    AuditAction,
    AuditActor,
    AuditEntity,
    AuditService,
    created,
    detail,
)
from app.services.guards import not_found, require


def _is_exhausted(series: NoteSeries) -> bool:
    return series.next_number > series.end_number


def _out(series: NoteSeries) -> NoteSeriesOut:
    return NoteSeriesOut(
        id=series.id,
        series_code=series.series_code,
        start_number=series.start_number,
        end_number=series.end_number,
        next_number=series.next_number,
        number_width=series.number_width,
        description=series.description,
        is_active=series.is_active,
        remaining=max(0, series.end_number - series.next_number + 1),
        exhausted=_is_exhausted(series),
        created_at=series.created_at,
    )


def _overlap_error(other: NoteSeries) -> AppError:
    return AppError(
        ErrorCode.VALIDATION_ERROR,
        f"Bu aralık mevcut {other.series_code} serisinin {other.start_number}-{other.end_number} "
        "aralığıyla çakışıyor.",
        [ErrorDetail(field="start_number", rule="range_overlap")],
    )


class NoteSeriesService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._audit = AuditService(session)

    def list_all(self, ctx: RequestContext, *, is_active: bool | None) -> list[NoteSeriesOut]:
        require(ctx, Permission.MASTER_READ)
        with self._session.begin():
            rows = NoteSeriesRepository(self._session, ctx.tenant_id).list_all(is_active=is_active)
            return [_out(row) for row in rows]

    def create(self, ctx: RequestContext, data: NoteSeriesCreate) -> NoteSeriesOut:
        require(ctx, Permission.SERIES_MANAGE)
        with translate_db_errors(), self._session.begin():
            repo = NoteSeriesRepository(self._session, ctx.tenant_id)
            # Aynı koddaki TÜM aralıklar kilitli okunur: eşzamanlı iki ekleme birbirini görür.
            existing = repo.lock_ranges_of_code(data.series_code)

            for other in existing:
                if data.start_number <= other.end_number and other.start_number <= data.end_number:
                    raise _overlap_error(other)

            # Çakışma yok; şimdi aktif aralık kuralı (D7). Önce HEPSİ kontrol edilir, sonra
            # değişiklik yapılır: hata durumunda yarım pasifleştirme kalmaz.
            active = [series for series in existing if series.is_active]
            blocking = [series for series in active if not _is_exhausted(series)]
            if blocking:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    f"{data.series_code} serisinde tükenmemiş aktif bir aralık var; "
                    "önce onu pasifleştirin.",
                    [ErrorDetail(field="series_code", rule="active_series_exists")],
                )
            for old in active:  # hepsi tükenmiş
                old.is_active = False
                self._session.flush()
                self._audit.record(
                    tenant_id=ctx.tenant_id,
                    actor=AuditActor.of(ctx),
                    action=AuditAction.SERIES_DEACTIVATED,
                    entity_type=AuditEntity.NOTE_SERIES,
                    entity_id=old.id,
                    changes=detail(reason="exhausted_replaced_by_new_range"),
                )

            series = repo.add(
                NoteSeries(
                    series_code=data.series_code,
                    start_number=data.start_number,
                    end_number=data.end_number,
                    next_number=data.start_number,
                    number_width=data.number_width,
                    description=data.description,
                    is_active=True,
                    created_by=ctx.user_id,
                )
            )
            self._audit.record(
                tenant_id=ctx.tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.SERIES_CREATED,
                entity_type=AuditEntity.NOTE_SERIES,
                entity_id=series.id,
                changes=created(
                    {
                        "series_code": series.series_code,
                        "start_number": series.start_number,
                        "end_number": series.end_number,
                        "number_width": series.number_width,
                    }
                ),
            )
            return _out(series)

    def deactivate(self, ctx: RequestContext, series_id: int) -> NoteSeriesOut:
        require(ctx, Permission.SERIES_MANAGE)
        with self._session.begin():
            series = NoteSeriesRepository(self._session, ctx.tenant_id).get(series_id)
            if series is None:
                raise not_found("Koçan aralığı")
            if not series.is_active:
                raise AppError(ErrorCode.INVALID_STATE_TRANSITION, "Bu aralık zaten pasif.")
            series.is_active = False
            self._session.flush()
            self._audit.record(
                tenant_id=ctx.tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.SERIES_DEACTIVATED,
                entity_type=AuditEntity.NOTE_SERIES,
                entity_id=series.id,
                changes=detail(reason="manual"),
            )
            return _out(series)
