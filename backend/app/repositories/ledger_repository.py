"""Cari hareket (ledger_entries) veri erişimi. YALNIZCA EKLEME: güncelleme/silme yoktur (BR-LED-01).

İş kuralı içermez. Tablo trigger'lıdır (004): ORM modeli `implicit_returning=False` kullanır.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_, case, exists, select
from sqlalchemy.orm import aliased

from app.models.invoice import Invoice
from app.models.ledger_entry import LedgerEntry
from app.repositories.base import TenantRepository


@dataclass(frozen=True, slots=True)
class EntryRow:
    entry: LedgerEntry
    invoice_number: str | None
    reversed: bool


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

    def get_for_update(self, entry_id: int) -> LedgerEntry | None:
        """Kaydı KİLİTLEYEREK okur (`UPDLOCK, ROWLOCK`): aynı kaydı ters çeviren iki istek sıraya
        girer. Kayıt değişmez (trigger) ama kilit, "ters çevrilmiş mi" kontrolünü seri yapar."""
        stmt = (
            select(LedgerEntry)
            .where(LedgerEntry.tenant_id == self._tenant_id, LedgerEntry.id == entry_id)
            .with_hint(LedgerEntry, "WITH (UPDLOCK, ROWLOCK)", "mssql")
            .execution_options(populate_existing=True)
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def is_reversed(self, entry_id: int) -> bool:
        return (
            self._session.execute(
                select(LedgerEntry.id).where(
                    LedgerEntry.tenant_id == self._tenant_id, LedgerEntry.reversal_of_id == entry_id
                )
            ).first()
            is not None
        )

    def has_active_opening(self, party_id: int, currency: str) -> bool:
        """D9: ters çevrilmemiş bir `OPENING` kaydı var mı."""
        reversal = aliased(LedgerEntry)
        stmt = select(LedgerEntry.id).where(
            LedgerEntry.tenant_id == self._tenant_id,
            LedgerEntry.party_id == party_id,
            LedgerEntry.currency == currency,
            LedgerEntry.entry_type == "OPENING",
            ~exists().where(
                reversal.tenant_id == LedgerEntry.tenant_id,
                reversal.reversal_of_id == LedgerEntry.id,
            ),
        )
        return self._session.execute(stmt).first() is not None

    def view(self, entry_id: int) -> EntryRow | None:
        reversal = aliased(LedgerEntry)
        flag = case(
            (
                exists().where(
                    reversal.tenant_id == LedgerEntry.tenant_id,
                    reversal.reversal_of_id == LedgerEntry.id,
                ),
                1,
            ),
            else_=0,
        )
        stmt: Any = (
            select(LedgerEntry, Invoice.invoice_number, flag)
            .outerjoin(
                Invoice,
                and_(
                    Invoice.tenant_id == LedgerEntry.tenant_id, Invoice.id == LedgerEntry.invoice_id
                ),
            )
            .where(LedgerEntry.tenant_id == self._tenant_id, LedgerEntry.id == entry_id)
        )
        row = self._session.execute(stmt).one_or_none()
        return EntryRow(row[0], row[1], bool(row[2])) if row is not None else None
