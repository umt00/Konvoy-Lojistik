"""Sefer (transport_jobs) iş kuralları (ADR-06). P2a: taslak oluştur, düzenle, kopyala, listele.

Durum geçişleri (irsaliye düzenleme, teslim, iptal) P2b ve P3'tedir; burada `execution_status` ve
`invoicing_status` ASLA genel PATCH ile değişmez (ADR-10).

Kurallar
  BR-JOB-01  Taslak eksik alanla kaydedilebilir.
  BR-JOB-02  `job_number` servis üretir (`S-{yıl}-{6 hane}`), boşluk kabul edilir.
  BR-JOB-03  DRAFT dışında irsaliyeye basılan alanlar kilitlidir; fiyat alanları INVOICED olana
             dek serbesttir; INVOICED seferde finansal alanlar da kilitlenir.
  İyimser kilit: `row_version` iki katmanda doğrulanır. (1) İstemcinin gönderdiği sürüm okunan
  sürümle karşılaştırılır; (2) okuma ile yazma arasına biri girerse UPDATE'in WHERE'i sürümü
  eşleştiremez ve `StaleDataError` -> 409 CONCURRENT_MODIFICATION olur.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.core.clock import utc_now_naive
from app.core.context import RequestContext
from app.core.db_errors import translate_db_errors
from app.core.envelope import ErrorDetail
from app.core.errors import AppError, ErrorCode
from app.core.money import q_money, q_qty
from app.core.permissions import Permission
from app.models.transport_job import TransportJob
from app.repositories.transport_job_repository import JobFilter, JobRow, TransportJobRepository
from app.schemas.transport import JobCreate, JobOut, JobUpdate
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
from app.services.numbering import NumberingService

# İrsaliyeye BASILAN alanlar: sefer DRAFT'tan çıkınca değişmez (BR-JOB-03). `product_code` ve
# `shipper_waybill_ref` de belgeye basıldığı için dahildir.
LOCKED_AFTER_DRAFT = frozenset(
    {
        "shipper_id",
        "receiver_id",
        "origin_address",
        "destination_address",
        "vehicle_id",
        "trailer_plate",
        "driver_id",
        "cargo_description",
        "actual_quantity",
        "unit",
        "product_code",
        "shipper_waybill_ref",
    }
)
# Faturaya giren alanlar: sefer INVOICED olunca kilitlenir (önce fatura iptal edilmeli).
FINANCIAL_FIELDS = frozenset({"customer_id", "price_type", "unit_price", "billable_quantity"})

_VALUE_FIELDS = (
    "customer_id",
    "shipper_id",
    "receiver_id",
    "origin_address",
    "destination_address",
    "vehicle_id",
    "trailer_plate",
    "driver_id",
    "cargo_description",
    "actual_quantity",
    "unit",
    "product_code",
    "price_type",
    "billable_quantity",
    "unit_price",
    "shipper_waybill_ref",
    "planned_date",
    "notes",
)
# "Önceki işten çoğalt": tekrarlayan güzergâhta değişmeyenler kopyalanır; her sevkiyatta değişenler
# (miktarlar, fabrika belge no, tarih, not) kopyalanmaz.
_DUPLICATED_FIELDS = (
    "customer_id",
    "shipper_id",
    "receiver_id",
    "origin_address",
    "destination_address",
    "vehicle_id",
    "trailer_plate",
    "driver_id",
    "cargo_description",
    "unit",
    "product_code",
    "price_type",
    "unit_price",
)


def _values(job: TransportJob) -> dict[str, Any]:
    return {field: getattr(job, field) for field in _VALUE_FIELDS}


def _out(row: JobRow) -> JobOut:
    job = row.job
    values = _values(job)
    # Yanıt HER ZAMAN kanonik ölçekte döner (26 değil 26.000): ORM, yazdığımız bellek değerini
    # tutabilir; veritabanındaki DECIMAL(18,3)/(18,2) ölçeğiyle tutarlı olmalı.
    for field, quantize in (
        ("actual_quantity", q_qty),
        ("billable_quantity", q_qty),
        ("unit_price", q_money),
    ):
        if values[field] is not None:
            values[field] = quantize(values[field])
    return JobOut(
        **values,
        id=job.id,
        job_number=job.job_number,
        execution_status=job.execution_status,  # type: ignore[arg-type]
        invoicing_status=job.invoicing_status,  # type: ignore[arg-type]
        currency=job.currency,
        delivered_at=job.delivered_at,
        cancel_reason=job.cancel_reason,
        created_at=job.created_at,
        updated_at=job.updated_at,
        row_version=bytes(job.row_version).hex(),
        customer_name=row.customer_name,
        shipper_name=row.shipper_name,
        receiver_name=row.receiver_name,
        vehicle_plate=row.vehicle_plate,
        driver_name=row.driver_name,
    )


def _conflict() -> AppError:
    return AppError(
        ErrorCode.CONCURRENT_MODIFICATION,
        "Sefer siz düzenlerken başka biri tarafından değiştirildi. Yenileyip tekrar deneyin.",
        [ErrorDetail(field="row_version", rule="stale")],
    )


@contextmanager
def _conflict_on_stale() -> Iterator[None]:
    """Okuma ile yazma arasına giren değişiklik (UPDATE 0 satır) -> 409."""
    try:
        yield
    except StaleDataError as exc:
        raise _conflict() from exc


def _locked_error(fields: list[str], reason: str) -> AppError:
    return AppError(
        ErrorCode.INVALID_STATE_TRANSITION,
        reason,
        [ErrorDetail(field=field, rule="BR-JOB-03") for field in sorted(fields)],
    )


class TransportService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._audit = AuditService(session)
        self._numbers = NumberingService(session)

    # ------------------------------------------------------------------------------- okuma

    def search(
        self, ctx: RequestContext, criteria: JobFilter, *, page: int, page_size: int
    ) -> tuple[list[JobOut], int]:
        require(ctx, Permission.TRANSPORT_READ)
        with self._session.begin():
            rows, total = TransportJobRepository(self._session, ctx.tenant_id).search(
                criteria, page=page, page_size=page_size
            )
            return [_out(row) for row in rows], total

    def get(self, ctx: RequestContext, job_id: int) -> JobOut:
        require(ctx, Permission.TRANSPORT_READ)
        with self._session.begin():
            row = TransportJobRepository(self._session, ctx.tenant_id).get_view(job_id)
            if row is None:
                raise not_found("Sefer")
            return _out(row)

    # ------------------------------------------------------------------------------- yazma

    def _check_references(
        self, refs: MasterDataRefs, values: dict[str, Any], current: TransportJob | None
    ) -> None:
        """Değişen/yeni kimlikleri doğrular. Değişmeyen (zaten bağlı) kimlik yeniden sorgulanmaz:
        sonradan pasifleşmiş bir araca bağlı taslak, aracı değiştirmeden başka alan için
        düzenlenebilsin."""

        def changed(field: str) -> int | None:
            value = values.get(field)
            if value is None or (current is not None and getattr(current, field) == value):
                return None
            return int(value)

        if (customer := changed("customer_id")) is not None:
            refs.party(customer, field="customer_id", role="customer")
        if (shipper := changed("shipper_id")) is not None:
            refs.party(shipper, field="shipper_id", role="shipper")
        if (receiver := changed("receiver_id")) is not None:
            refs.party(receiver, field="receiver_id", role="receiver")
        if (vehicle := changed("vehicle_id")) is not None:
            refs.vehicle(vehicle)
        if (driver := changed("driver_id")) is not None:
            refs.driver(driver)

    def create_draft(self, ctx: RequestContext, data: JobCreate) -> JobOut:
        """Taslak sefer (BR-JOB-01). Numara bu transaction'da alınır; hata olursa geri alınır."""
        require(ctx, Permission.TRANSPORT_WRITE)
        values = data.model_dump()
        with translate_db_errors(), self._session.begin():
            self._check_references(MasterDataRefs(self._session, ctx.tenant_id), values, None)
            repo = TransportJobRepository(self._session, ctx.tenant_id)
            job = repo.add(
                TransportJob(
                    job_number=self._numbers.next_job_number(ctx.tenant_id),
                    created_by=ctx.user_id,
                    **values,
                )
            )
            self._audit.record(
                tenant_id=ctx.tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.JOB_CREATED,
                entity_type=AuditEntity.TRANSPORT_JOB,
                entity_id=job.id,
                changes=created({"job_number": job.job_number, **_values(job)}),
            )
            return self._view(repo, job.id)

    def update(self, ctx: RequestContext, job_id: int, data: JobUpdate) -> JobOut:
        require(ctx, Permission.TRANSPORT_WRITE)
        supplied = data.model_dump(exclude_unset=True)
        client_version = bytes.fromhex(str(supplied.pop("row_version")))
        with translate_db_errors(), _conflict_on_stale(), self._session.begin():
            repo = TransportJobRepository(self._session, ctx.tenant_id)
            job = repo.get(job_id)
            if job is None:
                raise not_found("Sefer")
            if client_version != bytes(job.row_version):
                raise _conflict()
            if job.execution_status == "CANCELLED":
                raise AppError(
                    ErrorCode.INVALID_STATE_TRANSITION, "İptal edilmiş sefer düzenlenemez."
                )

            # Yalnızca GERÇEKTEN değişen alanlar sayılır: aynı değeri yeniden göndermek kilit
            # hatası vermemeli (formlar tüm alanları geri gönderir).
            changes = {k: v for k, v in supplied.items() if getattr(job, k) != v}

            if job.execution_status != "DRAFT":
                locked = sorted(LOCKED_AFTER_DRAFT & changes.keys())
                if locked:
                    raise _locked_error(
                        locked,
                        "İrsaliye düzenlenmiş seferde bu alanlar değiştirilemez. Gerekirse "
                        "irsaliyeyi iptal edin (sefer taslağa döner).",
                    )
            if job.invoicing_status == "INVOICED":
                financial = sorted(FINANCIAL_FIELDS & changes.keys())
                if financial:
                    raise _locked_error(
                        financial,
                        "Faturalanmış seferde fiyat ve müşteri değiştirilemez. Önce faturayı "
                        "iptal edin.",
                    )

            self._check_references(MasterDataRefs(self._session, ctx.tenant_id), changes, job)

            if not changes:
                return self._view(repo, job.id)  # değişiklik yok: yazma da iz de yok

            before = _values(job)
            for field, value in changes.items():
                setattr(job, field, value)
            job.updated_at = utc_now_naive()
            self._session.flush()
            self._audit.record(
                tenant_id=ctx.tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.JOB_UPDATED,
                entity_type=AuditEntity.TRANSPORT_JOB,
                entity_id=job.id,
                changes=diff(before, _values(job)),
            )
            return self._view(repo, job.id)

    def duplicate(self, ctx: RequestContext, job_id: int) -> JobOut:
        """Önceki işten yeni TASLAK (Should). Yeni numara alır; miktarlar/tarih/not kopyalanmaz.

        Kart başvuruları yeniden doğrulanmaz: pasifleşmiş bir araç kopyada kalabilir; irsaliye
        düzenlenirken zaten kontrol edilir (BR-NOTE-01), taslak o zamana kadar düzeltilebilir.
        """
        require(ctx, Permission.TRANSPORT_WRITE)
        with translate_db_errors(), self._session.begin():
            repo = TransportJobRepository(self._session, ctx.tenant_id)
            source = repo.get(job_id)
            if source is None:
                raise not_found("Sefer")
            copied = {field: getattr(source, field) for field in _DUPLICATED_FIELDS}
            job = repo.add(
                TransportJob(
                    job_number=self._numbers.next_job_number(ctx.tenant_id),
                    created_by=ctx.user_id,
                    **copied,
                )
            )
            self._audit.record(
                tenant_id=ctx.tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.JOB_DUPLICATED,
                entity_type=AuditEntity.TRANSPORT_JOB,
                entity_id=job.id,
                changes={
                    **created({"job_number": job.job_number, **_values(job)}),
                    **detail(source_job_id=source.id),
                },
            )
            return self._view(repo, job.id)

    @staticmethod
    def _view(repo: TransportJobRepository, job_id: int) -> JobOut:
        row = repo.get_view(job_id)
        if row is None:  # az önce yazdığımız kayıt: olmamalı
            raise not_found("Sefer")
        return _out(row)
