"""Sefer (transport_jobs) iş kuralları (ADR-06). P2a: taslak oluştur, düzenle, kopyala, listele.

Durum geçişleri (irsaliye düzenleme P2b; teslim ve iptal P3) ayrı eylem uç noktalarıdır;
`execution_status` ve `invoicing_status` ASLA genel PATCH ile değişmez (ADR-10).

Kurallar
  BR-JOB-01  Taslak eksik alanla kaydedilebilir.
  BR-JOB-02  `job_number` servis üretir (`S-{yıl}-{6 hane}`), boşluk kabul edilir.
  BR-JOB-04  `deliver` yalnızca DISPATCHED seferde; `delivered_at` varsayılan şimdi.
  BR-JOB-03  DRAFT dışında irsaliyeye basılan alanlar kilitlidir; fiyat alanları INVOICED olana
             dek serbesttir; INVOICED seferde finansal alanlar da kilitlenir.
  İyimser kilit: `row_version` iki katmanda doğrulanır. (1) İstemcinin gönderdiği sürüm okunan
  sürümle karşılaştırılır; (2) okuma ile yazma arasına biri girerse UPDATE'in WHERE'i sürümü
  eşleştiremez ve `StaleDataError` -> 409 CONCURRENT_MODIFICATION olur.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.core.clock import today_istanbul, utc_now_naive
from app.core.context import RequestContext
from app.core.db_errors import translate_db_errors
from app.core.envelope import ErrorDetail
from app.core.errors import AppError, ErrorCode
from app.core.money import q_money, q_qty
from app.core.permissions import Permission
from app.models.transport_job import TransportJob
from app.repositories.transport_job_repository import JobFilter, JobRow, TransportJobRepository
from app.repositories.transport_note_repository import TransportNoteRepository
from app.schemas.invoice import BulkPricingItem, BulkPricingResult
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
from app.services.note_service import NoteService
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


_PRICING_FIELDS = ("price_type", "unit_price", "billable_quantity")
DELIVERY_CLOCK_SKEW = timedelta(minutes=5)  # istemci saati hafif ileri olabilir


def _delivery_error(message: str) -> AppError:
    return AppError(
        ErrorCode.VALIDATION_ERROR,
        message,
        [ErrorDetail(field="delivered_at", rule="BR-JOB-04")],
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

    # ------------------------------------------------------------------------------- P4: fiyat

    def bulk_pricing(
        self, ctx: RequestContext, items: list[BulkPricingItem]
    ) -> list[BulkPricingResult]:
        """Toplu fiyat girişi (ay sonu). YALNIZCA fiyat alanları yazılır, hepsi TEK transaction.

        D-3: HEPSİ ya da HİÇBİRİ. Tek bir satır reddedilirse hiçbir sefer değişmez; kısmi başarı,
        kullanıcıya "kaydedildi" izlenimi verirdi. Hata önceliği: bilinmeyen/yinelenen sefer (422)
        > durum (409 INVALID_STATE_TRANSITION) > bayat sürüm (409 CONCURRENT_MODIFICATION);
        aynı kategorideki TÜM satırlar `details[]` içinde döner.
        Seferler artan `id` sırasıyla kilitlenir: ters sıralı iki paralel istek deadlock'a giremez.
        """
        require(ctx, Permission.INVOICE_WRITE)
        duplicates = [
            ErrorDetail(field=f"items[{i}].job_id", rule="duplicate")
            for i, item in enumerate(items)
            if item.job_id in {x.job_id for x in items[:i]}
        ]
        if duplicates:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "Aynı sefer birden çok kez gönderilmiş.", duplicates
            )
        with translate_db_errors(), _conflict_on_stale(), self._session.begin():
            repo = TransportJobRepository(self._session, ctx.tenant_id)
            jobs: dict[int, TransportJob] = {}
            missing: list[ErrorDetail] = []
            blocked: list[ErrorDetail] = []
            stale: list[ErrorDetail] = []
            for index, item in sorted(enumerate(items), key=lambda pair: pair[1].job_id):
                job = repo.get_for_update(item.job_id)
                if job is None:
                    missing.append(ErrorDetail(field=f"items[{index}].job_id", rule="not_found"))
                    continue
                jobs[index] = job
                if job.invoicing_status == "INVOICED" or job.execution_status == "CANCELLED":
                    blocked.append(ErrorDetail(field=f"items[{index}].job_id", rule="BR-JOB-03"))
                elif bytes.fromhex(item.row_version) != bytes(job.row_version):
                    stale.append(ErrorDetail(field=f"items[{index}].row_version", rule="stale"))
            if missing:
                raise AppError(ErrorCode.VALIDATION_ERROR, "Bazı seferler bulunamadı.", missing)
            if blocked:
                raise AppError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "Faturalanmış ya da iptal edilmiş sefere fiyat girilemez.",
                    blocked,
                )
            if stale:
                raise AppError(
                    ErrorCode.CONCURRENT_MODIFICATION,
                    "Bazı seferler siz çalışırken değişti. Yenileyip tekrar deneyin; hiçbiri "
                    "kaydedilmedi.",
                    stale,
                )

            results: dict[int, BulkPricingResult] = {}
            for index, item in sorted(enumerate(items), key=lambda pair: pair[1].job_id):
                job = jobs[index]
                before = {f: getattr(job, f) for f in _PRICING_FIELDS}
                after = {
                    "price_type": item.price_type,
                    "unit_price": q_money(item.unit_price),
                    "billable_quantity": (
                        q_qty(item.billable_quantity)
                        if item.billable_quantity is not None
                        else None
                    ),
                }
                changes = diff(before, after)
                if changes:
                    for field, value in after.items():
                        setattr(job, field, value)
                    job.updated_at = utc_now_naive()
                    self._session.flush()
                    self._audit.record(
                        tenant_id=ctx.tenant_id,
                        actor=AuditActor.of(ctx),
                        action=AuditAction.JOB_PRICING_UPDATED,
                        entity_type=AuditEntity.TRANSPORT_JOB,
                        entity_id=job.id,
                        changes=changes,
                    )
                results[index] = BulkPricingResult(
                    job_id=job.id,
                    job_number=job.job_number,
                    changed=bool(changes),
                    row_version=bytes(job.row_version).hex(),
                )
            return [results[i] for i in range(len(items))]

    # ------------------------------------------------------------------------------- P3: durum

    def deliver(
        self, ctx: RequestContext, job_id: int, delivered_at: datetime | None = None
    ) -> JobOut:
        """BR-JOB-04: yalnızca DISPATCHED. Teslim zamanı gelecekte olamaz ve sevk tarihinden
        önce olamaz (sevk tarihi irsaliyeye basılan `ss_dispatch_date`)."""
        require(ctx, Permission.TRANSPORT_MANAGE)
        now = utc_now_naive()
        moment = now
        if delivered_at is not None:
            moment = delivered_at.astimezone(UTC).replace(tzinfo=None, microsecond=0)
        with translate_db_errors(), _conflict_on_stale(), self._session.begin():
            repo = TransportJobRepository(self._session, ctx.tenant_id)
            job = repo.get_for_update(job_id)
            if job is None:
                raise not_found("Sefer")
            if job.execution_status != "DISPATCHED":
                raise AppError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "Yalnızca irsaliyesi düzenlenmiş (DISPATCHED) sefer teslim edilebilir; "
                    f"bu sefer {job.execution_status}.",
                    [ErrorDetail(field="execution_status", rule="BR-JOB-04")],
                )
            if moment > now + DELIVERY_CLOCK_SKEW:
                raise _delivery_error("Teslim zamanı gelecekte olamaz.")
            note = TransportNoteRepository(self._session, ctx.tenant_id).get_active_for_job(job.id)
            floor = note.ss_dispatch_date or note.issue_date if note is not None else None
            if floor is not None and today_istanbul(moment.replace(tzinfo=UTC)) < floor:
                raise _delivery_error("Teslim tarihi sevk tarihinden önce olamaz.")

            before = {"execution_status": job.execution_status, "delivered_at": job.delivered_at}
            job.execution_status = "DELIVERED"
            job.delivered_at = moment
            job.updated_at = now
            self._session.flush()
            self._audit.record(
                tenant_id=ctx.tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.JOB_DELIVERED,
                entity_type=AuditEntity.TRANSPORT_JOB,
                entity_id=job.id,
                changes=diff(
                    before,
                    {"execution_status": "DELIVERED", "delivered_at": job.delivered_at},
                ),
            )
            return self._view(repo, job.id)

    def cancel(self, ctx: RequestContext, job_id: int, reason: str) -> JobOut:
        """DRAFT -> CANCELLED. DISPATCHED -> aktif irsaliye AYNI transaction'da `JOB_CANCELLED`
        ile iptal edilir. DELIVERED ve faturalanmış sefer iptal edilemez."""
        require(ctx, Permission.TRANSPORT_MANAGE)
        reason_text = reason.strip()
        if not reason_text:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "İptal gerekçesi yazılmalı.",
                [ErrorDetail(field="reason", rule="required")],
            )
        with translate_db_errors(), _conflict_on_stale(), self._session.begin():
            repo = TransportJobRepository(self._session, ctx.tenant_id)
            job = repo.get_for_update(job_id)  # kilit sırası: sefer -> irsaliye
            if job is None:
                raise not_found("Sefer")
            if job.invoicing_status == "INVOICED":
                raise AppError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "Faturalanmış sefer iptal edilemez. Önce faturayı iptal edin.",
                    [ErrorDetail(field="invoicing_status", rule="BR-JOB-03")],
                )
            if job.execution_status not in ("DRAFT", "DISPATCHED"):
                raise AppError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    f"{job.execution_status} durumundaki sefer iptal edilemez.",
                    [ErrorDetail(field="execution_status", rule="D6")],
                )

            before = job.execution_status
            if before == "DISPATCHED":
                notes = TransportNoteRepository(self._session, ctx.tenant_id)
                active = notes.get_active_for_job(job.id)
                locked = notes.get_for_update(active.id) if active is not None else None
                if locked is None:  # DISPATCHED seferin aktif irsaliyesi olmalı
                    raise AppError(ErrorCode.INTERNAL_ERROR, "Beklenmeyen bir hata oluştu.")
                NoteService(self._session).cancel_locked(
                    ctx,
                    job,
                    locked,
                    reason_code="JOB_CANCELLED",
                    reason_text=reason_text,
                    job_to="CANCELLED",
                )
            else:
                job.execution_status = "CANCELLED"
                job.cancel_reason = reason_text
                job.updated_at = utc_now_naive()
                self._session.flush()
            self._audit.record(
                tenant_id=ctx.tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.JOB_CANCELLED,
                entity_type=AuditEntity.TRANSPORT_JOB,
                entity_id=job.id,
                changes={
                    **diff({"execution_status": before}, {"execution_status": "CANCELLED"}),
                    **detail(reason=reason_text),
                },
            )
            return self._view(repo, job.id)

    @staticmethod
    def _view(repo: TransportJobRepository, job_id: int) -> JobOut:
        row = repo.get_view(job_id)
        if row is None:  # az önce yazdığımız kayıt: olmamalı
            raise not_found("Sefer")
        return _out(row)
