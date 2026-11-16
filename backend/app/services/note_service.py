"""İrsaliye düzenleme (issue-note): sistemin çekirdeği (ADR-03, ADR-04, ADR-07). P2b.

Tek transaction içinde: sefer kilidi -> ön koşullar -> koçandan boşluksuz numara -> snapshot ile
belge kaydı -> olay kaydı -> sefer DISPATCHED. Herhangi bir adım hata verirse HEPSİ geri alınır ve
numara da harcanmaz (BR-NOTE-03).

Kilit ve yarış stratejisi (spec §8.1'e eklemeler)
  * `jobs.get_for_update`: aynı seferi aynı anda düzenleyen ikinci istek BEKLER.
  * Idempotency anahtarı kilitten ÖNCE ve kilidin İÇİNDE iki kez kontrol edilir. İkincisi şunun
    için: aynı anahtarla gelen iki paralel istekten ikincisi, birincinin commit'ini bekledikten
    sonra "zaten düzenlendi" hatası değil, MEVCUT belgeyi (200) almalıdır.
  * Kontrol atlanırsa (örn. farklı bağlantılarda tam aynı an), `UX_transport_notes_idempotency`
    ihlali transaction DIŞINDA yakalanır ve mevcut belge yeni bir transaction'da okunup döndürülür.
  * Seferde aktif irsaliye varsa NOTE_ALREADY_ISSUED (durum DRAFT değilse de önce bu), yoksa ve
    durum DRAFT değilse INVALID_STATE_TRANSITION.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import today_istanbul, utc_now_naive
from app.core.context import RequestContext
from app.core.db_errors import parse_db_error, translate_db_errors
from app.core.envelope import ErrorDetail
from app.core.errors import AppError, ErrorCode
from app.core.permissions import Permission
from app.models.note_series import NoteSeries
from app.models.transport_job import TransportJob
from app.models.transport_note import TransportNote, TransportNoteEvent
from app.repositories.note_series_repository import NoteSeriesRepository
from app.repositories.transport_job_repository import TransportJobRepository
from app.repositories.transport_note_repository import NoteEventRepository, TransportNoteRepository
from app.schemas.transport_note import NoteOut, NoteSnapshot
from app.services.audit_service import (
    AuditAction,
    AuditActor,
    AuditEntity,
    AuditService,
    created,
    detail,
)
from app.services.guards import not_found, require
from app.services.master_refs import MasterDataRefs
from app.services.note_snapshot import (
    TEMPLATE_VERSION,
    build_snapshot,
    resolve_dispatch_date,
    validate_required_for_issue,
)
from app.services.numbering import NumberingService

IDEMPOTENCY_CONSTRAINT = "UX_transport_notes_idempotency"

_SNAPSHOT_FIELDS = (
    "carrier_title",
    "carrier_tax_office",
    "carrier_tax_number",
    "carrier_address",
    "shipper_title",
    "shipper_address",
    "shipper_tax_office",
    "shipper_tax_number",
    "shipper_email",
    "shipper_phone",
    "receiver_title",
    "receiver_address",
    "receiver_tax_office",
    "receiver_tax_number",
    "receiver_email",
    "receiver_phone",
    "origin",
    "destination",
    "vehicle_plate",
    "trailer_plate",
    "vehicle_owner_title",
    "driver_name",
    "cargo_description",
    "quantity",
    "unit",
    "product_code",
    "shipper_waybill_ref",
    "dispatch_date",
    "notes",
)


def note_out(note: TransportNote, job_number: str) -> NoteOut:
    """Belge -> API yanıtı. YALNIZCA `ss_*` kolonlarından üretilir (BR-PRINT-01)."""
    snapshot = NoteSnapshot(**{name: getattr(note, f"ss_{name}") for name in _SNAPSHOT_FIELDS})
    return NoteOut(
        id=note.id,
        job_id=note.job_id,
        job_number=job_number,
        status=note.status,  # type: ignore[arg-type]
        document_number=note.document_number,
        series_code=note.series_code,
        sequence_number=note.sequence_number,
        issue_date=note.issue_date,
        issued_at=note.issued_at,
        issued_by=note.issued_by,
        print_count=note.print_count,
        template_version=note.template_version,
        snapshot=snapshot,
    )


def _is_idempotency_conflict(exc: IntegrityError) -> bool:
    violation = parse_db_error(exc)
    return violation is not None and violation.constraint == IDEMPOTENCY_CONSTRAINT


class NoteService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._audit = AuditService(session)
        self._numbers = NumberingService(session)

    # ------------------------------------------------------------------------------ giriş noktası

    def issue_note(
        self,
        ctx: RequestContext,
        job_id: int,
        *,
        series_id: int | None = None,
        dispatch_date: date | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[NoteOut, bool]:
        """İrsaliye düzenler. Dönüş: (belge, yeni_mi). `yeni_mi=False` = idempotent tekrar (200)."""
        require(ctx, Permission.TRANSPORT_WRITE)
        try:
            return self._issue(ctx, job_id, series_id, dispatch_date, idempotency_key)
        except IntegrityError as exc:
            # Çok dar yarış: iki bağlantı aynı anda anahtarı kontrol edip ikisi de INSERT etti.
            # Kazanan commit oldu; biz yeni bir transaction'da onun belgesini okuyup döndürürüz.
            if idempotency_key is not None and _is_idempotency_conflict(exc):
                return self._replay(ctx, job_id, idempotency_key)
            raise

    # ------------------------------------------------------------------------------ iç adımlar

    def _replay(self, ctx: RequestContext, job_id: int, key: str) -> tuple[NoteOut, bool]:
        with self._session.begin():
            existing = self._existing_for_key(ctx, job_id, key)
            if existing is None:  # anahtar var ama belge yok: olmamalı
                raise AppError(ErrorCode.INTERNAL_ERROR, "Beklenmeyen bir hata oluştu.")
            return existing, False

    def _existing_for_key(self, ctx: RequestContext, job_id: int, key: str) -> NoteOut | None:
        """Anahtarın daha önce kullanıldığı belgeyi döndürür (BR-NOTE-06) ya da None.

        Aynı anahtar BAŞKA bir seferle gelirse IDEMPOTENCY_KEY_REUSED (D5, OQ-19): ilk belge
        döndürülmez, çünkü istemci iki farklı işi aynı anahtarla karıştırmıştır.
        """
        note = TransportNoteRepository(self._session, ctx.tenant_id).get_by_idempotency_key(key)
        if note is None:
            return None
        if note.job_id != job_id:
            raise AppError(
                ErrorCode.IDEMPOTENCY_KEY_REUSED,
                "Bu Idempotency-Key başka bir sefer için kullanılmış. Yeni bir anahtar üretin.",
                [ErrorDetail(field="Idempotency-Key", rule="reused")],
            )
        job = TransportJobRepository(self._session, ctx.tenant_id).get(note.job_id)
        return note_out(note, job.job_number if job is not None else "")

    def _resolve_series(self, repo: NoteSeriesRepository, series_id: int | None) -> NoteSeries:
        """BR-NOTE-04: `series_id` yoksa tek aktif seri kullanılır."""
        if series_id is not None:
            series = repo.get(series_id)
            if series is None:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    "Seçilen koçan aralığı bulunamadı.",
                    [ErrorDetail(field="series_id", rule="not_found")],
                )
        else:
            active = repo.list_all(is_active=True)
            if not active:
                raise AppError(
                    ErrorCode.SERIES_EXHAUSTED,
                    "Aktif koçan aralığı yok. Yönetici yeni bir aralık tanımlamalı.",
                )
            if len(active) > 1:
                raise AppError(
                    ErrorCode.SERIES_NOT_SELECTED,
                    "Birden çok aktif koçan var; hangisinden numara alınacağını seçin (series_id).",
                    [ErrorDetail(field="series_id", rule="BR-NOTE-04")],
                )
            series = active[0]
        if not series.is_active or series.next_number > series.end_number:
            raise AppError(
                ErrorCode.SERIES_EXHAUSTED,
                f"{series.series_code} koçanı bitti ya da pasif. Yönetici yeni aralık tanımlamalı.",
            )
        return series

    def _issue(
        self,
        ctx: RequestContext,
        job_id: int,
        series_id: int | None,
        dispatch_date: date | None,
        key: str | None,
    ) -> tuple[NoteOut, bool]:
        with translate_db_errors(), self._session.begin():
            tenant_id = ctx.tenant_id
            notes = TransportNoteRepository(self._session, tenant_id)

            # 1) Idempotency: kilitten ÖNCE (ucuz, kilit beklemeden hızlı tekrar yanıtı)
            if key is not None and (replay := self._existing_for_key(ctx, job_id, key)):
                return replay, False

            # 2) Sefer KİLİDİ: aynı seferi düzenleyen ikinci istek burada bekler
            jobs = TransportJobRepository(self._session, tenant_id)
            job = jobs.get_for_update(job_id)
            if job is None:
                raise not_found("Sefer")

            # 3) Idempotency: kilidin İÇİNDE tekrar (kazanan commit ettiyse mevcut belge dönsün)
            if key is not None and (replay := self._existing_for_key(ctx, job_id, key)):
                return replay, False

            # 4) Durum ön koşulları (BR-NOTE-02)
            if notes.get_active_for_job(job.id) is not None:
                raise AppError(
                    ErrorCode.NOTE_ALREADY_ISSUED, "Bu seferin zaten aktif bir irsaliyesi var."
                )
            if job.execution_status != "DRAFT":
                raise AppError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    f"Yalnızca taslak (DRAFT) sefer için irsaliye düzenlenebilir; "
                    f"bu sefer {job.execution_status}.",
                )

            # 5) Zorunlu alanlar (BR-NOTE-01): TÜM eksikler tek yanıtta
            refs = MasterDataRefs(self._session, tenant_id)
            shipper = refs.load_party(job.shipper_id) if job.shipper_id else None
            receiver = refs.load_party(job.receiver_id) if job.receiver_id else None
            vehicle = refs.load_vehicle(job.vehicle_id) if job.vehicle_id else None
            driver = refs.load_driver(job.driver_id) if job.driver_id else None
            problems = validate_required_for_issue(
                job, shipper=shipper, receiver=receiver, vehicle=vehicle, driver=driver
            )
            if problems:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR, "İrsaliye için zorunlu alanlar eksik.", problems
                )
            carrier = refs.load_carrier()
            if (
                carrier is None
                or shipper is None
                or receiver is None
                or vehicle is None
                or driver is None
            ):
                raise AppError(ErrorCode.INTERNAL_ERROR, "Beklenmeyen bir hata oluştu.")

            # 6) Koçan seçimi ve BOŞLUKSUZ numara (BR-NOTE-03/04, ADR-04)
            series = self._resolve_series(NoteSeriesRepository(self._session, tenant_id), series_id)
            sequence = self._numbers.allocate_note_number(tenant_id, series.id)
            document_number = f"{series.series_code}-{sequence:0{series.number_width}d}"

            # 7) Snapshot ile belge (BR-NOTE-05) + olay + sefer durumu: aynı transaction
            issue_date = today_istanbul()
            snapshot = build_snapshot(
                carrier=carrier,
                job=job,
                shipper=shipper,
                receiver=receiver,
                vehicle=vehicle,
                driver=driver,
                dispatch_date=resolve_dispatch_date(dispatch_date, job.planned_date, issue_date),
            )
            note = notes.add(
                TransportNote(
                    job_id=job.id,
                    series_id=series.id,
                    series_code=series.series_code,
                    sequence_number=sequence,
                    document_number=document_number,
                    issue_date=issue_date,
                    issued_by=ctx.user_id,
                    idempotency_key=key,
                    template_version=TEMPLATE_VERSION,
                    created_by=ctx.user_id,
                    **snapshot,
                )
            )
            NoteEventRepository(self._session, tenant_id).add(
                TransportNoteEvent(note_id=note.id, event_type="ISSUED", user_id=ctx.user_id)
            )
            self._mark_dispatched(job)

            self._audit.record(
                tenant_id=tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.NOTE_ISSUED,
                entity_type=AuditEntity.TRANSPORT_NOTE,
                entity_id=note.id,
                changes={
                    **created(
                        {
                            "document_number": document_number,
                            "job_id": job.id,
                            "series_code": series.series_code,
                            "sequence_number": sequence,
                            "issue_date": issue_date,
                        }
                    ),
                    **detail(job_number=job.job_number),
                },
            )
            return note_out(note, job.job_number), True

    def _mark_dispatched(self, job: TransportJob) -> None:
        job.execution_status = "DISPATCHED"
        job.updated_at = utc_now_naive()
        self._session.flush()
