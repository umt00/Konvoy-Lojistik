"""Cari hesap servisi (P4): fatura kaynaklı kayıtlar, tahsilat, ters kayıt, açılış bakiyesi, ekstre.

İKİ GRUP metot vardır:
  * `post_invoice_debit` / `post_invoice_reversal`: ÇAĞIRANIN açık transaction'ı içinde çalışır
    (fatura düzenleme/iptali ile AYNI transaction, BR-INV-06/07). Ayrı transaction açılırsa cari
    yazımı hata verdiğinde fatura durumu geri alınamazdı.
  * `record_payment`, `reverse_entry`, `record_opening`, `statement`, `balances`: uç noktaların
    doğrudan çağırdığı, KENDİ transaction'ını açan metotlar.

Kurallar: `ledger_entries` yalnızca eklenir (BR-LED-01); düzeltme = ters kayıt. Bakiye saklanmaz,
hesaplanır (BR-LED-02): Σ borç − Σ alacak, POZİTİF = müşteri borçlu. Fatura borcu
`payable_total`'dır (tevkifat düşülmüş tutar, BR-INV-04).

  D8  `INVOICE` ve `REVERSAL` kayıtları elle ters çevrilemez: fatura borcu yalnızca fatura iptaliyle
      çevrilir, aksi hâlde fatura ISSUED kalıp cari sıfırlanır (tutarsızlık).
  D9  Taraf (+para birimi) başına tek, ters çevrilmemiş `OPENING`; düzeltme = ters kayıt + yeni.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.clock import today_istanbul
from app.core.context import RequestContext
from app.core.db_errors import translate_db_errors
from app.core.envelope import ErrorDetail
from app.core.errors import AppError, ErrorCode
from app.core.money import q_money
from app.core.permissions import Permission
from app.models.invoice import Invoice
from app.models.ledger_entry import LedgerEntry
from app.models.party import Party
from app.repositories.invoice_repository import InvoiceRepository
from app.repositories.ledger_repository import EntryRow, LedgerRepository
from app.repositories.queries.ledger import CURRENCY, LedgerQueries, StatementRow
from app.schemas.ledger import (
    BalanceRow,
    LedgerEntryOut,
    OpeningCreate,
    PaymentCreate,
    StatementLine,
    StatementOut,
)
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


def _bad_state(message: str, rule: str) -> AppError:
    return AppError(
        ErrorCode.INVALID_STATE_TRANSITION, message, [ErrorDetail(field="entry", rule=rule)]
    )


def _money(value: Decimal | int) -> Decimal:
    """ORM nesnesi, yazdığımız `int 0` ya da `Decimal`'i bellekte tutabilir: ikisi de kanonik
    2 ondalığa çevrilir."""
    return q_money(Decimal(value))


def _entry_out(row: EntryRow) -> LedgerEntryOut:
    entry = row.entry
    return LedgerEntryOut(
        id=entry.id,
        party_id=entry.party_id,
        entry_type=entry.entry_type,  # type: ignore[arg-type]
        entry_date=entry.entry_date,
        # Yanıt HER ZAMAN kanonik ölçekte (DECIMAL(18,2)): ORM, yazdığımız bellek değerini (50000)
        # tutabilir; DB'deki 50000.00 ile tutarlı olmalı.
        debit=_money(entry.debit),
        credit=_money(entry.credit),
        currency=entry.currency,
        payment_method=entry.payment_method,  # type: ignore[arg-type]
        document_reference=entry.document_reference,
        description=entry.description,
        invoice_id=entry.invoice_id,
        invoice_number=row.invoice_number,
        reversal_of_id=entry.reversal_of_id,
        reversed=row.reversed,
        created_at=entry.created_at,
    )


def _statement_line(row: StatementRow) -> StatementLine:
    base = _entry_out(EntryRow(row.entry, row.invoice_number, row.reversed))
    return StatementLine(**base.model_dump(), balance=row.balance)


def _invalid(field: str, rule: str, message: str) -> AppError:
    return AppError(ErrorCode.VALIDATION_ERROR, message, [ErrorDetail(field=field, rule=rule)])


class LedgerService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._audit = AuditService(session)

    def post_invoice_debit(self, ctx: RequestContext, invoice: Invoice) -> LedgerEntry:
        """BR-INV-06: düzenlenen faturanın müşteriye BORCU (`entry_date` = fatura tarihi)."""
        return LedgerRepository(self._session, ctx.tenant_id).add(
            LedgerEntry(
                party_id=invoice.customer_id,
                entry_type="INVOICE",
                invoice_id=invoice.id,
                entry_date=invoice.invoice_date,
                debit=invoice.payable_total,
                credit=0,
                currency=invoice.currency,
                description=f"{invoice.invoice_number} numaralı fatura",
                created_by=ctx.user_id,
            )
        )

    def post_invoice_reversal(self, ctx: RequestContext, invoice: Invoice) -> LedgerEntry:
        """BR-INV-07: düzenlenmiş faturanın iptali -> borcu ters çeviren ALACAK (`REVERSAL`).

        `entry_date` iptalin yapıldığı gündür (İstanbul), fatura tarihi değil (D-6): geçmiş dönem
        ekstreleri değişmez, düzeltme iptal günü görünür. Aynı borcu ikinci kez ters çevirmek
        `UX_ledger_entries_reversal` ile DB'de engellidir.
        """
        repo = LedgerRepository(self._session, ctx.tenant_id)
        debit = repo.invoice_debit(invoice.id)
        if debit is None:  # ISSUED faturanın borç kaydı olmak zorunda
            raise AppError(ErrorCode.INTERNAL_ERROR, "Beklenmeyen bir hata oluştu.")
        return repo.add(
            LedgerEntry(
                party_id=debit.party_id,
                entry_type="REVERSAL",
                invoice_id=invoice.id,
                reversal_of_id=debit.id,
                entry_date=today_istanbul(),
                debit=0,
                credit=debit.debit,
                currency=debit.currency,
                description=f"{invoice.invoice_number} numaralı fatura iptali",
                created_by=ctx.user_id,
            )
        )

    # ------------------------------------------------------------------------------- yazma

    def _customer(self, refs: MasterDataRefs, party_id: int, *, lock: bool = False) -> Party:
        """Cari yalnızca MÜŞTERİ rolündeki firmaya tutulur. Pasif müşteri KABUL edilir:
        pasifleştirilen bir müşteri sonradan ödeme yapabilir ya da ters kayıt gerekebilir."""
        party = refs.load_party_for_update(party_id) if lock else refs.load_party(party_id)
        if party is None:
            raise _invalid("party_id", "not_found", "Seçilen firma bulunamadı.")
        if not party.is_customer:
            raise _invalid(
                "party_id",
                "party_role",
                f"'{party.name}' müşteri olarak işaretli değil; cari yalnızca müşteriye tutulur.",
            )
        return party

    @staticmethod
    def _not_in_future(day: date, field: str) -> None:
        if day > today_istanbul():
            raise _invalid(field, "future", "Tarih gelecekte olamaz.")

    def record_payment(self, ctx: RequestContext, data: PaymentCreate) -> LedgerEntryOut:
        """BR-LED-03: müşteriden ALACAK. Kısmi ve fazla tahsilat serbesttir (fazla = negatif
        bakiye, yani müşteri avansı). `invoice_id` yalnız bilgi amaçlıdır; faturayı kapatmaz."""
        require(ctx, Permission.LEDGER_WRITE)
        tenant_id = ctx.tenant_id
        self._not_in_future(data.payment_date, "payment_date")
        with translate_db_errors(), self._session.begin():
            party = self._customer(MasterDataRefs(self._session, tenant_id), data.party_id)
            if data.invoice_id is not None:
                invoice = InvoiceRepository(self._session, tenant_id).get(data.invoice_id)
                if invoice is None:
                    raise _invalid("invoice_id", "not_found", "Seçilen fatura bulunamadı.")
                if invoice.customer_id != party.id:
                    raise _invalid(
                        "invoice_id", "customer_mismatch", "Fatura bu müşteriye ait değil."
                    )
                if invoice.status != "ISSUED":
                    raise _invalid(
                        "invoice_id", "not_issued", "Yalnızca düzenlenmiş faturaya bağlanabilir."
                    )
            repo = LedgerRepository(self._session, tenant_id)
            entry = repo.add(
                LedgerEntry(
                    party_id=party.id,
                    entry_type="PAYMENT",
                    invoice_id=data.invoice_id,
                    entry_date=data.payment_date,
                    debit=0,
                    credit=q_money(data.amount),
                    currency=CURRENCY,
                    payment_method=data.payment_method,
                    document_reference=data.document_reference,
                    description=data.description,
                    created_by=ctx.user_id,
                )
            )
            self._audit.record(
                tenant_id=tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.LEDGER_PAYMENT_RECORDED,
                entity_type=AuditEntity.LEDGER_ENTRY,
                entity_id=entry.id,
                changes=created(
                    {
                        "party_id": party.id,
                        "amount": entry.credit,
                        "payment_date": entry.entry_date,
                        "payment_method": entry.payment_method,
                        "document_reference": entry.document_reference,
                        "invoice_id": entry.invoice_id,
                    }
                ),
            )
            return self._view(repo, entry.id)

    def reverse_entry(self, ctx: RequestContext, entry_id: int, reason: str) -> LedgerEntryOut:
        """BR-LED-01: düzeltme = TERS KAYIT. D8: `INVOICE` ve `REVERSAL` bu uçtan çevrilemez.
        Ters kayıt, tutarı karşı tarafa yazar; `entry_date` düzeltmenin yapıldığı gündür."""
        require(ctx, Permission.LEDGER_WRITE)
        reason_text = reason.strip()
        if not reason_text:
            raise _invalid("reason", "required", "Ters kayıt gerekçesi yazılmalı.")
        tenant_id = ctx.tenant_id
        with translate_db_errors(), self._session.begin():
            repo = LedgerRepository(self._session, tenant_id)
            original = repo.get_for_update(entry_id)
            if original is None:
                raise not_found("Cari kaydı")
            if original.entry_type == "INVOICE":
                raise _bad_state(
                    "Fatura borcu elle ters çevrilemez; faturayı iptal edin (D8).", "D8"
                )
            if original.entry_type == "REVERSAL":
                raise _bad_state("Bir ters kayıt tekrar ters çevrilemez (D8).", "D8")
            if repo.is_reversed(original.id):
                raise _bad_state("Bu cari kayıt zaten ters çevrilmiş.", "already_reversed")
            reversal = repo.add(
                LedgerEntry(
                    party_id=original.party_id,
                    entry_type="REVERSAL",
                    invoice_id=original.invoice_id,
                    reversal_of_id=original.id,
                    entry_date=today_istanbul(),
                    debit=original.credit,
                    credit=original.debit,
                    currency=original.currency,
                    description=f"Ters kayıt: {reason_text}",
                    created_by=ctx.user_id,
                )
            )
            self._audit.record(
                tenant_id=tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.LEDGER_ENTRY_REVERSED,
                entity_type=AuditEntity.LEDGER_ENTRY,
                entity_id=reversal.id,
                changes=detail(
                    original_entry_id=original.id,
                    original_type=original.entry_type,
                    debit=reversal.debit,
                    credit=reversal.credit,
                    reason=reason_text,
                ),
            )
            return self._view(repo, reversal.id)

    def record_opening(self, ctx: RequestContext, data: OpeningCreate) -> LedgerEntryOut:
        """BR-LED-05 / D9. Müşteri satırı KİLİTLENİR: aynı müşteriye aynı anda iki açılış girilemez
        (DB'de "ters çevrilmemiş tek OPENING" filtreli UNIQUE ile ifade edilemez)."""
        require(ctx, Permission.LEDGER_OPENING)
        tenant_id = ctx.tenant_id
        self._not_in_future(data.entry_date, "entry_date")
        with translate_db_errors(), self._session.begin():
            party = self._customer(
                MasterDataRefs(self._session, tenant_id), data.party_id, lock=True
            )
            repo = LedgerRepository(self._session, tenant_id)
            if repo.has_active_opening(party.id, CURRENCY):
                raise _bad_state(
                    "Bu müşteri için açılış bakiyesi zaten var; önce ters çevirin (D9).", "D9"
                )
            is_debit = data.direction == "DEBIT"
            entry = repo.add(
                LedgerEntry(
                    party_id=party.id,
                    entry_type="OPENING",
                    entry_date=data.entry_date,
                    debit=q_money(data.amount) if is_debit else Decimal(0),
                    credit=Decimal(0) if is_debit else q_money(data.amount),
                    currency=CURRENCY,
                    description=data.description or "Açılış bakiyesi",
                    created_by=ctx.user_id,
                )
            )
            self._audit.record(
                tenant_id=tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.LEDGER_OPENING_RECORDED,
                entity_type=AuditEntity.LEDGER_ENTRY,
                entity_id=entry.id,
                changes=created(
                    {
                        "party_id": party.id,
                        "direction": data.direction,
                        "amount": q_money(data.amount),
                        "entry_date": entry.entry_date,
                    }
                ),
            )
            return self._view(repo, entry.id)

    # ------------------------------------------------------------------------------- okuma

    def statement(
        self,
        ctx: RequestContext,
        party_id: int,
        *,
        date_from: date | None,
        date_to: date | None,
        page: int,
        page_size: int,
    ) -> tuple[StatementOut, int]:
        """BR-LED-04: dönem başı devir + hareketler + yürüyen bakiye. Devir, toplamlar ve kapanış
        TÜM dönemi kapsar; yalnız `entries` sayfalanır. Dönüş: (ekstre, toplam satır sayısı)."""
        require(ctx, Permission.LEDGER_READ)
        if date_from is not None and date_to is not None and date_to < date_from:
            raise _invalid("to", "range", "Bitiş tarihi başlangıçtan önce olamaz.")
        with self._session.begin():
            party = MasterDataRefs(self._session, ctx.tenant_id).load_party(party_id)
            if party is None:
                raise not_found("Firma")
            queries = LedgerQueries(self._session, ctx.tenant_id)
            opening = queries.opening_balance(party.id, date_from)
            total_debit, total_credit = queries.period_totals(party.id, date_from, date_to)
            rows, total = queries.statement_rows(
                party.id, date_from, date_to, opening, page=page, page_size=page_size
            )
            statement = StatementOut(
                party_id=party.id,
                party_name=party.name,
                currency=CURRENCY,
                date_from=date_from,
                date_to=date_to,
                opening_balance=opening,
                total_debit=total_debit,
                total_credit=total_credit,
                closing_balance=opening + total_debit - total_credit,
                entries=[_statement_line(row) for row in rows],
            )
            return statement, total

    def balances(
        self, ctx: RequestContext, *, q: str | None, include_zero: bool, page: int, page_size: int
    ) -> tuple[list[BalanceRow], int]:
        """Tüm carilerin bakiyesi (borçlu önce). Varsayılan: bakiyesi SIFIR olanlar listelenmez."""
        require(ctx, Permission.LEDGER_READ)
        with self._session.begin():
            rows, total = LedgerQueries(self._session, ctx.tenant_id).balances(
                q=q, include_zero=include_zero, page=page, page_size=page_size
            )
            return [
                BalanceRow(
                    party_id=r.party_id,
                    party_name=r.party_name,
                    currency=r.currency,
                    total_debit=r.total_debit,
                    total_credit=r.total_credit,
                    balance=r.balance,
                    entry_count=r.entry_count,
                    last_entry_date=r.last_entry_date,
                )
                for r in rows
            ], total

    @staticmethod
    def _view(repo: LedgerRepository, entry_id: int) -> LedgerEntryOut:
        row = repo.view(entry_id)
        if row is None:  # az önce yazdığımız kayıt: olmamalı
            raise not_found("Cari kaydı")
        return _entry_out(row)
