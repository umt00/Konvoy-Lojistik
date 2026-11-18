"""Cari hesap servisi (P4). Bu adımda yalnızca FATURA kaynaklı kayıtlar: borç ve ters kayıt.

Tahsilat, elle ters kayıt, açılış bakiyesi, ekstre ve bakiyeler P4-4'te eklenir.

Bu metotlar ÇAĞIRANIN açık transaction'ı içinde çalışır (fatura düzenleme/iptali ile AYNI
transaction, BR-INV-06/07): ayrı transaction açılırsa cari yazımı hata verdiğinde fatura durumu
geri alınamaz.

Kurallar: `ledger_entries` yalnızca eklenir (BR-LED-01); bakiye saklanmaz, hesaplanır
(BR-LED-02). Fatura borcu `payable_total`'dır (tevkifat düşülmüş tutar, BR-INV-04).
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.clock import today_istanbul
from app.core.context import RequestContext
from app.core.errors import AppError, ErrorCode
from app.models.invoice import Invoice
from app.models.ledger_entry import LedgerEntry
from app.repositories.ledger_repository import LedgerRepository


class LedgerService:
    def __init__(self, session: Session) -> None:
        self._session = session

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
