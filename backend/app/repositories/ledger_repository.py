"""Cari hareket (ledger_entries) veri erişimi. YALNIZCA EKLEME: güncelleme/silme yoktur (BR-LED-01).

İş kuralı içermez. Tablo trigger'lıdır (004): ORM modeli `implicit_returning=False` kullanır.
"""

from __future__ import annotations

from app.models.ledger_entry import LedgerEntry
from app.repositories.base import TenantRepository


class LedgerRepository(TenantRepository[LedgerEntry]):
    model = LedgerEntry

    def add(self, entry: LedgerEntry) -> LedgerEntry:
        entry.tenant_id = self._tenant_id
        self._session.add(entry)
        self._session.flush()
        return entry

    def invoice_debit(self, invoice_id: int) -> LedgerEntry | None:
        """Faturanın `INVOICE` tipli borç kaydı (düzenlenmiş faturada tam olarak bir tane)."""
        return self._session.execute(
            self._select().where(
                LedgerEntry.entry_type == "INVOICE", LedgerEntry.invoice_id == invoice_id
            )
        ).scalar_one_or_none()
