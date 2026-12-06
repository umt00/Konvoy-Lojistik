"""Fatura kalemleri için SALT-OKUNUR sorgu (P3). Fatura modülü (P4) gelince genişler.

`invoice_items` tablosu 001'den beri vardır; ORM modeli P4'te yazılır. İrsaliye iptali yalnızca
"bu irsaliye aktif bir fatura kaleminde mi?" sorusunu sorar (BR-NOTE-10).
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.tenant_scope import bind_tenant


class InvoiceItemRepository:
    def __init__(self, session: Session, tenant_id: int) -> None:
        bind_tenant(session, tenant_id)  # RLS etiketi (bkz. repositories/base.py)
        self._session = session
        self._tenant_id = tenant_id

    def has_active_item_for_note(self, note_id: int) -> bool:
        found = self._session.execute(
            text(
                "SELECT TOP 1 1 FROM dbo.invoice_items "
                "WHERE tenant_id = :tenant AND transport_note_id = :note AND is_active = 1"
            ),
            {"tenant": self._tenant_id, "note": note_id},
        ).first()
        return found is not None
