"""Faturalama servisi (P4): hazır liste, taslak, düzenleme, iptal ve resmî numara; okuma.

Hesap kuralı burada tekrarlanmaz: kalem ve toplamlar `pricing` saf fonksiyonlarındadır.

KİLİT SIRASI (genel): fatura -> sefer (artan id) -> irsaliye. `create_draft` henüz var olmayan bir
faturaya yazdığı için fatura kilidi yoktur; seferleri ARTAN id sırasıyla kilitler (toplu fiyat
girişiyle aynı sıra, deadlock önlemi), her sefer kilidinden sonra o seferin irsaliyesini kilitler.

Taslak irsaliyeleri TUTAR: kalemler `is_active=1` yazılır ve filtreli UNIQUE aynı irsaliyenin ikinci
taslağa girmesini DB düzeyinde engeller (BR-INV-05). Taslağı bırakmak için iptal edilir.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from app.core.clock import istanbul_day_end_utc, utc_now_naive
from app.core.context import RequestContext
from app.core.db_errors import translate_db_errors
from app.core.envelope import ErrorDetail
from app.core.errors import AppError, ErrorCode
from app.core.permissions import Permission
from app.models.invoice import Invoice
from app.models.invoice_item import InvoiceItem
from app.models.transport_job import TransportJob
from app.models.transport_note import TransportNote
from app.repositories.invoice_item_repository import InvoiceItemRepository
from app.repositories.invoice_repository import (
    InvoiceFilter,
    InvoiceItemRow,
    InvoiceRepository,
    InvoiceRow,
)
from app.repositories.queries.ready_items import ReadyItemRow, ReadyItemsQuery
from app.repositories.transport_job_repository import TransportJobRepository
from app.repositories.transport_note_repository import TransportNoteRepository
from app.schemas.invoice import (
    InvoiceCreate,
    InvoiceDetail,
    InvoiceItemOut,
    InvoiceSummary,
    ReadyItem,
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
from app.services.ledger_service import LedgerService
from app.services.master_refs import MasterDataRefs
from app.services.numbering import NumberingService
from app.services.pricing import (
    LineAmount,
    PricingError,
    compute_totals,
    effective_withholding_rate,
    item_description,
    line_for_job,
)


def _ready_item(row: ReadyItemRow) -> ReadyItem:
    job, note = row.job, row.note
    missing: list[str] = []
    if job.customer_id is None:
        missing.append("customer_id")
    preview_quantity = preview_unit = preview_total = None
    try:
        line = line_for_job(
            price_type=job.price_type,
            actual_quantity=job.actual_quantity,
            billable_quantity=job.billable_quantity,
            unit=job.unit,
            unit_price=job.unit_price,
        )
        preview_quantity, preview_unit, preview_total = line.quantity, line.unit, line.total
    except PricingError as exc:
        missing.append(exc.field)
    return ReadyItem(
        job_id=job.id,
        job_number=job.job_number,
        note_id=note.id,
        document_number=note.document_number,
        issue_date=note.issue_date,
        delivered_at=job.delivered_at,  # type: ignore[arg-type]  # DELIVERED seferde her zaman dolu
        customer_id=job.customer_id,
        customer_name=row.customer_name,
        shipper_title=note.ss_shipper_title,
        receiver_title=note.ss_receiver_title,
        origin=note.ss_origin,
        destination=note.ss_destination,
        cargo_description=note.ss_cargo_description,
        vehicle_plate=note.ss_vehicle_plate,
        actual_quantity=job.actual_quantity,
        billable_quantity=job.billable_quantity,
        unit=job.unit,  # type: ignore[arg-type]
        price_type=job.price_type,  # type: ignore[arg-type]
        unit_price=job.unit_price,
        row_version=bytes(job.row_version).hex(),
        preview_quantity=preview_quantity,
        preview_unit=preview_unit,
        preview_total=preview_total,
        ready=not missing,
        missing_fields=missing,
    )


def _summary_fields(row: InvoiceRow) -> dict[str, object]:
    invoice = row.invoice
    return {
        "id": invoice.id,
        "invoice_number": invoice.invoice_number,
        "external_invoice_number": invoice.external_invoice_number,
        "customer_id": invoice.customer_id,
        "customer_name": row.customer_name,
        "invoice_date": invoice.invoice_date,
        "status": invoice.status,
        "currency": invoice.currency,
        "subtotal": invoice.subtotal,
        "vat_amount": invoice.vat_amount,
        "withholding_amount": invoice.withholding_amount,
        "grand_total": invoice.grand_total,
        "payable_total": invoice.payable_total,
        "item_count": row.item_count,
        "issued_at": invoice.issued_at,
        "cancelled_at": invoice.cancelled_at,
    }


def _item_out(row: InvoiceItemRow) -> InvoiceItemOut:
    item = row.item
    return InvoiceItemOut(
        id=item.id,
        transport_note_id=item.transport_note_id,
        job_id=item.job_id,
        document_number=row.document_number,
        description=item.ss_description,
        quantity=item.ss_quantity,
        unit=item.ss_unit,
        unit_price=item.ss_unit_price,
        line_total=item.line_total,
        is_active=item.is_active,
    )


def _detail(row: InvoiceRow, items: list[InvoiceItemRow]) -> InvoiceDetail:
    invoice = row.invoice
    return InvoiceDetail(
        **_summary_fields(row),  # type: ignore[arg-type]
        period_start=invoice.period_start,
        period_end=invoice.period_end,
        vat_rate=invoice.vat_rate,
        withholding_rate=invoice.withholding_rate,
        cancel_reason=invoice.cancel_reason,
        created_at=invoice.created_at,
        items=[_item_out(i) for i in items],
    )


def _bad_state(message: str, rule: str) -> AppError:
    return AppError(
        ErrorCode.INVALID_STATE_TRANSITION, message, [ErrorDetail(field="status", rule=rule)]
    )


class InvoiceService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._audit = AuditService(session)
        self._numbers = NumberingService(session)
        self._ledger = LedgerService(session)

    def ready_items(
        self,
        ctx: RequestContext,
        *,
        customer_id: int | None,
        to_date: date | None,
        include_incomplete: bool,
        page: int,
        page_size: int,
        only_incomplete: bool = False,
    ) -> tuple[list[ReadyItem], int]:
        """`to_date`: İstanbul yerel günü; o gün DAHİL teslim edilenler."""
        require(ctx, Permission.INVOICE_READ)
        delivered_before = istanbul_day_end_utc(to_date) if to_date is not None else None
        with self._session.begin():
            rows, total = ReadyItemsQuery(self._session, ctx.tenant_id).search(
                customer_id=customer_id,
                delivered_before=delivered_before,
                include_incomplete=include_incomplete,
                only_incomplete=only_incomplete,
                page=page,
                page_size=page_size,
            )
            return [_ready_item(row) for row in rows], total

    # ------------------------------------------------------------------------------- okuma

    def search(
        self, ctx: RequestContext, criteria: InvoiceFilter, *, page: int, page_size: int
    ) -> tuple[list[InvoiceSummary], int]:
        require(ctx, Permission.INVOICE_READ)
        with self._session.begin():
            rows, total = InvoiceRepository(self._session, ctx.tenant_id).search(
                criteria, page=page, page_size=page_size
            )
            return [InvoiceSummary(**_summary_fields(r)) for r in rows], total  # type: ignore[arg-type]

    def get(self, ctx: RequestContext, invoice_id: int) -> InvoiceDetail:
        require(ctx, Permission.INVOICE_READ)
        with self._session.begin():
            return self._detail(InvoiceRepository(self._session, ctx.tenant_id), invoice_id)

    @staticmethod
    def _detail(repo: InvoiceRepository, invoice_id: int) -> InvoiceDetail:
        row = repo.get_view(invoice_id)
        if row is None:
            raise not_found("Fatura")
        return _detail(row, repo.items_for(invoice_id))

    # ------------------------------------------------------------------------------- taslak

    def create_draft(self, ctx: RequestContext, data: InvoiceCreate) -> InvoiceDetail:
        """BR-INV-01..05, D14. Tek transaction; kalemler irsaliyelerden DONDURULARAK üretilir.

        Hata önceliği: bilinmeyen irsaliye (422) > zaten aktif faturada (409 NOTE_ALREADY_INVOICED)
        > uygun olmayan irsaliye/fiyat eksikliği (422, TÜM eksikler tek yanıtta) > başka müşteri
        (422 CUSTOMER_MISMATCH) > toplam sıfır (422, D14).
        """
        require(ctx, Permission.INVOICE_WRITE)
        tenant_id = ctx.tenant_id
        with translate_db_errors(), self._session.begin():
            refs = MasterDataRefs(self._session, tenant_id)
            customer = refs.party(data.customer_id, field="customer_id", role="customer")
            carrier = refs.load_carrier()
            if carrier is None:
                raise AppError(ErrorCode.INTERNAL_ERROR, "Beklenmeyen bir hata oluştu.")

            notes = TransportNoteRepository(self._session, tenant_id)
            jobs = TransportJobRepository(self._session, tenant_id)

            # 1) Kilitsiz yoklama: irsaliye -> sefer eşlemesi (değişmez, trigger korur)
            probes: dict[int, TransportNote] = {}
            missing: list[ErrorDetail] = []
            for index, note_id in enumerate(data.note_ids):
                probe = notes.get(note_id)
                if probe is None:
                    missing.append(ErrorDetail(field=f"note_ids[{index}]", rule="not_found"))
                else:
                    probes[note_id] = probe
            if missing:
                raise AppError(ErrorCode.VALIDATION_ERROR, "Bazı irsaliyeler bulunamadı.", missing)

            # 2) KİLİT: seferler ARTAN id sırasıyla, her seferden sonra irsaliyesi
            locked_jobs: dict[int, TransportJob] = {}
            locked_notes: dict[int, TransportNote] = {}
            for note_id in sorted(data.note_ids, key=lambda n: (probes[n].job_id, n)):
                job_id = probes[note_id].job_id
                if job_id not in locked_jobs:
                    job = jobs.get_for_update(job_id)
                    if job is None:
                        raise AppError(ErrorCode.INTERNAL_ERROR, "Beklenmeyen bir hata oluştu.")
                    locked_jobs[job_id] = job
                note = notes.get_for_update(note_id)
                if note is None:
                    raise AppError(ErrorCode.INTERNAL_ERROR, "Beklenmeyen bir hata oluştu.")
                locked_notes[note_id] = note

            # 3) Değerlendirme (istek sırasıyla; HEPSİ toplanır)
            invoiced_rows = InvoiceItemRepository(self._session, tenant_id)
            already: list[ErrorDetail] = []
            problems: list[ErrorDetail] = []
            mismatched: list[ErrorDetail] = []
            lines: list[tuple[TransportNote, LineAmount]] = []
            for index, note_id in enumerate(data.note_ids):
                note = locked_notes[note_id]
                job = locked_jobs[note.job_id]
                field = f"note_ids[{index}]"
                if invoiced_rows.has_active_item_for_note(note.id):
                    already.append(ErrorDetail(field=field, rule="BR-INV-05"))
                    continue
                if note.status != "ISSUED":
                    problems.append(ErrorDetail(field=field, rule="not_active"))
                    continue
                if job.execution_status != "DELIVERED" or job.invoicing_status != "UNBILLED":
                    problems.append(ErrorDetail(field=field, rule="not_ready"))
                    continue
                if job.customer_id is None:
                    problems.append(ErrorDetail(field=f"{field}.customer_id", rule="BR-INV-01"))
                    continue
                if job.customer_id != data.customer_id:
                    mismatched.append(ErrorDetail(field=field, rule="BR-INV-02"))
                    continue
                try:
                    line = line_for_job(
                        price_type=job.price_type,
                        actual_quantity=job.actual_quantity,
                        billable_quantity=job.billable_quantity,
                        unit=job.unit,
                        unit_price=job.unit_price,
                    )
                except PricingError as exc:
                    problems.append(ErrorDetail(field=f"{field}.{exc.field}", rule="BR-INV-01"))
                    continue
                lines.append((note, line))
            if already:
                raise AppError(
                    ErrorCode.NOTE_ALREADY_INVOICED,
                    "Bazı irsaliyeler zaten aktif bir faturada.",
                    already,
                )
            if problems:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    "Bazı irsaliyeler faturaya uygun değil.",
                    [*problems, *mismatched],
                )
            if mismatched:
                raise AppError(
                    ErrorCode.CUSTOMER_MISMATCH,
                    "Seçilen irsaliyeler farklı müşterilere ait; bir fatura tek müşteriye kesilir.",
                    mismatched,
                )

            # 4) Oranlar ve toplamlar (BR-INV-04); oranlar faturada SAKLANIR
            vat_rate = carrier.default_vat_rate
            withholding_rate = effective_withholding_rate(
                customer.withholding_applies, carrier.default_withholding_rate
            )
            totals = compute_totals([line.total for _, line in lines], vat_rate, withholding_rate)
            if totals.payable_total <= 0:  # D14: ledger CHECK debit+credit>0 ile uyumlu
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    "Fatura tutarı sıfırdan büyük olmalı.",
                    [ErrorDetail(field="note_ids", rule="D14")],
                )

            # 5) Yazma: numara (yıl = fatura tarihi yılı, D4), fatura, kalemler, audit
            repo = InvoiceRepository(self._session, tenant_id)
            invoice = repo.add(
                Invoice(
                    customer_id=customer.id,
                    invoice_number=self._numbers.next_invoice_number(
                        tenant_id, data.invoice_date.year
                    ),
                    invoice_date=data.invoice_date,
                    period_start=data.period_start,
                    period_end=data.period_end,
                    currency="TRY",
                    subtotal=totals.subtotal,
                    vat_rate=vat_rate,
                    vat_amount=totals.vat_amount,
                    withholding_rate=withholding_rate,
                    withholding_amount=totals.withholding_amount,
                    grand_total=totals.grand_total,
                    payable_total=totals.payable_total,
                    status="DRAFT",
                    created_by=ctx.user_id,
                )
            )
            for note, line in lines:
                repo.add_item(
                    InvoiceItem(
                        invoice_id=invoice.id,
                        transport_note_id=note.id,
                        job_id=note.job_id,
                        ss_description=item_description(
                            note.document_number,
                            note.ss_origin,
                            note.ss_destination,
                            note.ss_cargo_description,
                        ),
                        ss_quantity=line.quantity,
                        ss_unit=line.unit,
                        ss_unit_price=line.unit_price,
                        line_total=line.total,
                        is_active=True,
                        created_by=ctx.user_id,
                    )
                )
            self._audit.record(
                tenant_id=tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.INVOICE_CREATED,
                entity_type=AuditEntity.INVOICE,
                entity_id=invoice.id,
                changes={
                    **created(
                        {
                            "invoice_number": invoice.invoice_number,
                            "customer_id": invoice.customer_id,
                            "invoice_date": invoice.invoice_date,
                            "status": "DRAFT",
                            "subtotal": totals.subtotal,
                            "vat_rate": vat_rate,
                            "vat_amount": totals.vat_amount,
                            "withholding_rate": withholding_rate,
                            "withholding_amount": totals.withholding_amount,
                            "grand_total": totals.grand_total,
                            "payable_total": totals.payable_total,
                        }
                    ),
                    **detail(
                        document_numbers=", ".join(n.document_number for n, _ in lines),
                        item_count=len(lines),
                    ),
                },
            )
            return self._detail(repo, invoice.id)

    # ------------------------------------------------------------------------------- düzenle

    def issue(self, ctx: RequestContext, invoice_id: int) -> InvoiceDetail:
        """BR-INV-06: taslağı DÜZENLER. Tek transaction: toplamları kalemlerden yeniden hesapla
        (idempotent), durum `ISSUED`, seferler `INVOICED`, müşteriye `INVOICE` BORCU.

        Kilit sırası: fatura -> sefer (artan id). İkinci bir düzenleme isteği (çift tık) fatura
        kilidinde bekler, sonra `INVALID_STATE_TRANSITION` alır: borç ASLA iki kez yazılmaz.
        """
        require(ctx, Permission.INVOICE_WRITE)
        tenant_id = ctx.tenant_id
        with translate_db_errors(), self._session.begin():
            repo = InvoiceRepository(self._session, tenant_id)
            invoice = repo.get_for_update(invoice_id)
            if invoice is None:
                raise not_found("Fatura")
            if invoice.status != "DRAFT":
                raise _bad_state(
                    f"Yalnızca taslak fatura düzenlenebilir; bu fatura {invoice.status}.",
                    "BR-INV-06",
                )
            items = repo.items(invoice.id, only_active=True)
            if not items:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    "Faturada kalem yok.",
                    [ErrorDetail(field="items", rule="required")],
                )

            jobs = self._lock_jobs(tenant_id, {item.job_id for item in items})
            stale = [
                ErrorDetail(field=f"job_ids[{job.id}]", rule="not_ready")
                for job in jobs
                if job.execution_status != "DELIVERED" or job.invoicing_status != "UNBILLED"
            ]
            if stale:
                raise AppError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "Bazı seferler artık faturalanabilir durumda değil.",
                    stale,
                )

            totals = compute_totals(
                [item.line_total for item in items], invoice.vat_rate, invoice.withholding_rate
            )
            if totals.payable_total <= 0:  # D14
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    "Fatura tutarı sıfırdan büyük olmalı.",
                    [ErrorDetail(field="payable_total", rule="D14")],
                )

            now = utc_now_naive()
            invoice.subtotal = totals.subtotal
            invoice.vat_amount = totals.vat_amount
            invoice.withholding_amount = totals.withholding_amount
            invoice.grand_total = totals.grand_total
            invoice.payable_total = totals.payable_total
            invoice.status = "ISSUED"
            invoice.issued_at = now
            # Seferlerin invoicing_status'unu veritabanı günceller (migration 022 trigger'ı; tek
            # yazar). Kilitli sefer nesneleri bayatladı: tekrar okunurlarsa yeniden yüklensinler.
            self._session.flush()
            for job in jobs:
                self._session.expire(job)
            debit = self._ledger.post_invoice_debit(ctx, invoice)

            self._audit.record(
                tenant_id=tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.INVOICE_ISSUED,
                entity_type=AuditEntity.INVOICE,
                entity_id=invoice.id,
                changes={
                    **diff({"status": "DRAFT"}, {"status": "ISSUED"}),
                    **detail(
                        invoice_number=invoice.invoice_number,
                        payable_total=totals.payable_total,
                        job_numbers=", ".join(job.job_number for job in jobs),
                        ledger_entry_id=debit.id,
                    ),
                },
            )
            return self._detail(repo, invoice.id)

    # ------------------------------------------------------------------------------- iptal

    def cancel(self, ctx: RequestContext, invoice_id: int, reason: str) -> InvoiceDetail:
        """BR-INV-07/08. TASLAK: kalemler serbest kalır, cari etkisi yok. DÜZENLENMİŞ: kalemler
        serbest, seferler `UNBILLED`, cariye `REVERSAL` ALACAK. İrsaliye ve sefer iptal EDİLMEZ."""
        require(ctx, Permission.INVOICE_WRITE)
        reason_text = reason.strip()
        if not reason_text:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "İptal gerekçesi yazılmalı.",
                [ErrorDetail(field="reason", rule="required")],
            )
        tenant_id = ctx.tenant_id
        with translate_db_errors(), self._session.begin():
            repo = InvoiceRepository(self._session, tenant_id)
            invoice = repo.get_for_update(invoice_id)
            if invoice is None:
                raise not_found("Fatura")
            if invoice.status == "CANCELLED":
                raise _bad_state("Bu fatura zaten iptal edilmiş.", "BR-INV-07")

            was_issued = invoice.status == "ISSUED"
            items = repo.items(invoice.id, only_active=True)
            now = utc_now_naive()
            reversal_id: int | None = None
            job_numbers: list[str] = []
            if was_issued:
                # Kilit kalır: aynı seferi düzenleyen istek bu iptalin bitmesini bekler.
                jobs = self._lock_jobs(tenant_id, {item.job_id for item in items})
                job_numbers = [job.job_number for job in jobs]
                reversal_id = self._ledger.post_invoice_reversal(ctx, invoice).id
            for item in items:
                item.is_active = False  # silinmez: geçmiş görünür, irsaliye yeniden faturalanabilir
            self._session.flush()
            invoice.status = "CANCELLED"
            invoice.cancelled_at = now
            invoice.cancel_reason = reason_text
            # Seferler UNBILLED'e veritabanınca döner (migration 022); bayat nesneleri bırak.
            self._session.flush()
            if was_issued:
                for job in jobs:
                    self._session.expire(job)

            self._audit.record(
                tenant_id=tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.INVOICE_CANCELLED,
                entity_type=AuditEntity.INVOICE,
                entity_id=invoice.id,
                changes={
                    **diff(
                        {"status": "ISSUED" if was_issued else "DRAFT"}, {"status": "CANCELLED"}
                    ),
                    **detail(
                        invoice_number=invoice.invoice_number,
                        reason=reason_text,
                        reversal_entry_id=reversal_id,
                        job_numbers=", ".join(job_numbers) or None,
                    ),
                },
            )
            return self._detail(repo, invoice.id)

    # ------------------------------------------------------------------------- resmî numara

    def set_external_number(
        self, ctx: RequestContext, invoice_id: int, number: str
    ) -> InvoiceDetail:
        """BR-INV-09: yalnızca DÜZENLENMİŞ faturada, tek alan, denetim izli."""
        require(ctx, Permission.INVOICE_WRITE)
        value = number.strip()
        if not value:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "Resmî fatura numarası boş olamaz.",
                [ErrorDetail(field="external_invoice_number", rule="required")],
            )
        with translate_db_errors(), self._session.begin():
            repo = InvoiceRepository(self._session, ctx.tenant_id)
            invoice = repo.get_for_update(invoice_id)
            if invoice is None:
                raise not_found("Fatura")
            if invoice.status != "ISSUED":
                raise _bad_state(
                    "Resmî fatura numarası yalnızca düzenlenmiş faturaya girilir; "
                    f"bu fatura {invoice.status}.",
                    "BR-INV-09",
                )
            before = invoice.external_invoice_number
            if before != value:
                invoice.external_invoice_number = value
                self._session.flush()
                self._audit.record(
                    tenant_id=ctx.tenant_id,
                    actor=AuditActor.of(ctx),
                    action=AuditAction.INVOICE_EXTERNAL_NUMBER_SET,
                    entity_type=AuditEntity.INVOICE,
                    entity_id=invoice.id,
                    changes=diff(
                        {"external_invoice_number": before}, {"external_invoice_number": value}
                    ),
                )
            return self._detail(repo, invoice.id)

    def _lock_jobs(self, tenant_id: int, job_ids: set[int]) -> list[TransportJob]:
        """Seferleri ARTAN id sırasıyla kilitler (taslak ve toplu fiyatla aynı sıra)."""
        repo = TransportJobRepository(self._session, tenant_id)
        locked: list[TransportJob] = []
        for job_id in sorted(job_ids):
            job = repo.get_for_update(job_id)
            if job is None:  # kalemin FK'si var: olmamalı
                raise AppError(ErrorCode.INTERNAL_ERROR, "Beklenmeyen bir hata oluştu.")
            locked.append(job)
        return locked
