"""İrsaliye düzenleme (issue-note), baskı, iptal ve okuma: sistemin çekirdeği (ADR-03/04/07).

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

P3 (baskı/iptal)
  * KİLİT SIRASI her yerde sefer -> irsaliye (deadlock önlemi). `print_note` yalnızca irsaliyeyi,
    `cancel_note` önce seferi sonra irsaliyeyi kilitler; çevrim oluşamaz.
  * Baskı verisi YALNIZCA `ss_*` kolonlarından üretilir (BR-PRINT-01). Sayaç/olay/audit commit
    olduktan SONRA yanıt döner: tarayıcının yazdır penceresi başarı sayılmaz (BR-PRINT-04, ADR-07).
  * Aynı irsaliyeye paralel iki baskı sayacı KAYBETMEZ: okuma `UPDLOCK` ile yapılır.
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
from app.repositories.invoice_item_repository import InvoiceItemRepository
from app.repositories.note_series_repository import NoteSeriesRepository
from app.repositories.transport_job_repository import TransportJobRepository
from app.repositories.transport_note_repository import (
    NoteEventRepository,
    NoteFilter,
    NoteRow,
    TransportNoteRepository,
)
from app.schemas.transport_note import (
    NoteDetail,
    NoteEventOut,
    NoteOut,
    NoteSnapshot,
    NoteSummary,
    PrintData,
)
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


def _snapshot_of(note: TransportNote) -> NoteSnapshot:
    return NoteSnapshot(**{name: getattr(note, f"ss_{name}") for name in _SNAPSHOT_FIELDS})


def note_out(note: TransportNote, job_number: str) -> NoteOut:
    """Belge -> API yanıtı. YALNIZCA `ss_*` kolonlarından üretilir (BR-PRINT-01)."""
    snapshot = _snapshot_of(note)
    return NoteOut(
        id=note.id,
        job_id=note.job_id,
        job_number=job_number,
        status=note.status,  # type: ignore[arg-type]
        document_number=note.document_number,
        series_code=note.series_code,
        sequence_number=note.sequence_number,
        daily_sequence=note.daily_sequence,
        issue_date=note.issue_date,
        issued_at=note.issued_at,
        issued_by=note.issued_by,
        print_count=note.print_count,
        last_printed_at=note.last_printed_at,
        template_version=note.template_version,
        cancel_reason_code=note.cancel_reason_code,  # type: ignore[arg-type]
        cancel_reason_text=note.cancel_reason_text,
        cancelled_at=note.cancelled_at,
        cancelled_by=note.cancelled_by,
        snapshot=snapshot,
    )


def _summary(row: NoteRow) -> NoteSummary:
    note = row.note
    return NoteSummary(
        id=note.id,
        job_id=note.job_id,
        job_number=row.job_number,
        status=note.status,  # type: ignore[arg-type]
        document_number=note.document_number,
        daily_sequence=note.daily_sequence,
        issue_date=note.issue_date,
        print_count=note.print_count,
        shipper_title=note.ss_shipper_title,
        receiver_title=note.ss_receiver_title,
        vehicle_plate=note.ss_vehicle_plate,
        origin=note.ss_origin,
        destination=note.ss_destination,
        cargo_description=note.ss_cargo_description,
        quantity=note.ss_quantity,
        unit=note.ss_unit,  # type: ignore[arg-type]
        cancel_reason_code=note.cancel_reason_code,  # type: ignore[arg-type]
        cancelled_at=note.cancelled_at,
    )


def _bad_state(message: str, rule: str) -> AppError:
    return AppError(
        ErrorCode.INVALID_STATE_TRANSITION, message, [ErrorDetail(field="status", rule=rule)]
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
            daily_sequence = self._numbers.next_daily_sequence(tenant_id, issue_date)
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
                    daily_sequence=daily_sequence,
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
                            "daily_sequence": daily_sequence,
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

    # ------------------------------------------------------------------------------ P3: okuma

    def search(
        self, ctx: RequestContext, criteria: NoteFilter, *, page: int, page_size: int
    ) -> tuple[list[NoteSummary], int]:
        require(ctx, Permission.TRANSPORT_READ)
        with self._session.begin():
            rows, total = TransportNoteRepository(self._session, ctx.tenant_id).search(
                criteria, page=page, page_size=page_size
            )
            return [_summary(row) for row in rows], total

    def get(self, ctx: RequestContext, note_id: int) -> NoteDetail:
        """Belge + olay geçmişi. Başka şirketin belgesi 404 (BR-SEC-02)."""
        require(ctx, Permission.TRANSPORT_READ)
        with self._session.begin():
            row = TransportNoteRepository(self._session, ctx.tenant_id).get_view(note_id)
            if row is None:
                raise not_found("İrsaliye")
            events = NoteEventRepository(self._session, ctx.tenant_id).for_note(note_id)
            base = note_out(row.note, row.job_number)
            return NoteDetail(
                **base.model_dump(),
                events=[
                    NoteEventOut(
                        id=e.id,
                        event_type=e.event_type,
                        user_id=e.user_id,
                        occurred_at=e.occurred_at,
                        detail=e.detail,
                    )
                    for e in events
                ],
            )

    # ------------------------------------------------------------------------------ P3: baskı

    def print_note(self, ctx: RequestContext, note_id: int) -> PrintData:
        """BR-PRINT-01/02: sayaç +1, olay (PRINTED ilk, sonra REPRINTED), audit; veri `ss_*`'den."""
        require(ctx, Permission.NOTE_PRINT)
        with translate_db_errors(), self._session.begin():
            notes = TransportNoteRepository(self._session, ctx.tenant_id)
            note = notes.get_for_update(note_id)
            if note is None:
                raise not_found("İrsaliye")
            if note.status != "ISSUED":
                raise _bad_state("İptal edilmiş irsaliye basılamaz.", "BR-PRINT-02")

            is_reprint = note.print_count > 0
            printed_at = utc_now_naive()
            before_count = note.print_count
            note.print_count = before_count + 1
            note.last_printed_at = printed_at
            note.last_printed_by = ctx.user_id
            self._session.flush()
            NoteEventRepository(self._session, ctx.tenant_id).add(
                TransportNoteEvent(
                    note_id=note.id,
                    event_type="REPRINTED" if is_reprint else "PRINTED",
                    user_id=ctx.user_id,
                )
            )
            self._audit.record(
                tenant_id=ctx.tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.NOTE_PRINTED,
                entity_type=AuditEntity.TRANSPORT_NOTE,
                entity_id=note.id,
                changes={
                    **diff({"print_count": before_count}, {"print_count": note.print_count}),
                    **detail(document_number=note.document_number, reprint=is_reprint),
                },
            )
            return PrintData(
                note_id=note.id,
                document_number=note.document_number,
                daily_sequence=note.daily_sequence,
                template_version=note.template_version,
                print_count=note.print_count,
                is_reprint=is_reprint,
                printed_at=printed_at,
                snapshot=_snapshot_of(note),
            )

    def confirm_print(self, ctx: RequestContext, note_id: int, print_count: int) -> NoteEventOut:
        """BR-PRINT-04: operatör onayı baskı isteğinden ayrı, tekrar güvenli bir olaydır."""
        require(ctx, Permission.NOTE_PRINT)
        with translate_db_errors(), self._session.begin():
            note = TransportNoteRepository(self._session, ctx.tenant_id).get_for_update(note_id)
            if note is None:
                raise not_found("İrsaliye")
            if note.status != "ISSUED" or note.print_count != print_count or print_count < 1:
                raise _bad_state(
                    "Onaylanacak baskı değişti. İrsaliyeyi yeniden yükleyin.", "BR-PRINT-04"
                )
            events = NoteEventRepository(self._session, ctx.tenant_id)
            event = events.print_confirmation(note_id, print_count)
            if event is None:
                event = events.add(
                    TransportNoteEvent(
                        note_id=note_id,
                        event_type="PRINT_CONFIRMED",
                        user_id=ctx.user_id,
                        detail=str(print_count),
                    )
                )
                self._audit.record(
                    tenant_id=ctx.tenant_id,
                    actor=AuditActor.of(ctx),
                    action=AuditAction.NOTE_PRINT_CONFIRMED,
                    entity_type=AuditEntity.TRANSPORT_NOTE,
                    entity_id=note_id,
                    changes=detail(print_count=print_count),
                )
            return NoteEventOut(
                id=event.id,
                event_type=event.event_type,
                user_id=event.user_id,
                occurred_at=event.occurred_at,
                detail=event.detail,
            )

    # ------------------------------------------------------------------------------ P3: iptal

    def cancel_note(
        self, ctx: RequestContext, note_id: int, reason_code: str, reason_text: str | None
    ) -> NoteOut:
        """BR-NOTE-09/10 + D6. Sefer DRAFT'a döner. Hepsi tek transaction."""
        require(ctx, Permission.NOTE_CANCEL)
        text_value = (reason_text or "").strip() or None
        if reason_code == "OTHER" and text_value is None:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "Gerekçe 'Diğer' ise açıklama yazılmalı.",
                [ErrorDetail(field="reason_text", rule="BR-NOTE-09")],
            )
        with translate_db_errors(), self._session.begin():
            tenant_id = ctx.tenant_id
            notes = TransportNoteRepository(self._session, tenant_id)
            probe = notes.get(note_id)
            if probe is None:
                raise not_found("İrsaliye")
            # Kilit sırası: sefer -> irsaliye.
            job = TransportJobRepository(self._session, tenant_id).get_for_update(probe.job_id)
            note = notes.get_for_update(note_id)
            if job is None or note is None:
                raise AppError(ErrorCode.INTERNAL_ERROR, "Beklenmeyen bir hata oluştu.")
            self.cancel_locked(
                ctx, job, note, reason_code=reason_code, reason_text=text_value, job_to="DRAFT"
            )
            return note_out(note, job.job_number)

    def cancel_locked(
        self,
        ctx: RequestContext,
        job: TransportJob,
        note: TransportNote,
        *,
        reason_code: str,
        reason_text: str | None,
        job_to: str,
    ) -> None:
        """İptalin ortak gövdesi. ÇAĞIRAN, sefer VE irsaliyeyi (bu sırayla) kilitlemiş ve açık bir
        transaction içinde olmalıdır. `cancel_job` da bunu kullanır (`job_to='CANCELLED'`)."""
        if note.status != "ISSUED":
            raise _bad_state("Bu irsaliye zaten iptal edilmiş.", "BR-NOTE-09")
        if job.execution_status == "DELIVERED":  # D6
            raise _bad_state("Teslim edilmiş seferin irsaliyesi iptal edilemez.", "D6")
        if InvoiceItemRepository(self._session, ctx.tenant_id).has_active_item_for_note(note.id):
            raise AppError(  # BR-NOTE-10
                ErrorCode.NOTE_ALREADY_INVOICED,
                "Bu irsaliye aktif bir faturada; önce fatura iptal edilmeli.",
                [ErrorDetail(field="status", rule="BR-NOTE-10")],
            )

        now = utc_now_naive()
        note.status = "CANCELLED"
        note.cancel_reason_code = reason_code
        note.cancel_reason_text = reason_text
        note.cancelled_at = now
        note.cancelled_by = ctx.user_id
        self._session.flush()
        NoteEventRepository(self._session, ctx.tenant_id).add(
            TransportNoteEvent(
                note_id=note.id,
                event_type="CANCELLED",
                user_id=ctx.user_id,
                detail=(f"{reason_code}: {reason_text}" if reason_text else reason_code)[:500],
            )
        )
        job_before = job.execution_status
        job.execution_status = job_to
        if job_to == "CANCELLED":
            job.cancel_reason = reason_text
        job.updated_at = now
        self._session.flush()
        self._audit.record(
            tenant_id=ctx.tenant_id,
            actor=AuditActor.of(ctx),
            action=AuditAction.NOTE_CANCELLED,
            entity_type=AuditEntity.TRANSPORT_NOTE,
            entity_id=note.id,
            changes={
                **diff({"status": "ISSUED"}, {"status": "CANCELLED"}),
                **detail(
                    document_number=note.document_number,
                    reason_code=reason_code,
                    reason_text=reason_text,
                    job_status_before=job_before,
                    job_status_after=job_to,
                ),
            },
        )
