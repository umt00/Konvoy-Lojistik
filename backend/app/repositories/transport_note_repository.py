"""İrsaliye (transport_notes) ve olay (transport_note_events) veri erişimi. İş kuralı içermez."""

from __future__ import annotations

from app.models.transport_note import TransportNote, TransportNoteEvent
from app.repositories.base import TenantRepository


class TransportNoteRepository(TenantRepository[TransportNote]):
    model = TransportNote

    def get(self, note_id: int) -> TransportNote | None:
        return self._session.execute(
            self._select().where(TransportNote.id == note_id)
        ).scalar_one_or_none()

    def get_by_idempotency_key(self, key: str) -> TransportNote | None:
        """Aynı anahtarla düzenlenmiş belge (BR-NOTE-06). Benzersizlik tenant içindir."""
        return self._session.execute(
            self._select().where(TransportNote.idempotency_key == key)
        ).scalar_one_or_none()

    def get_active_for_job(self, job_id: int) -> TransportNote | None:
        """Seferin AKTİF (ISSUED) irsaliyesi; en fazla bir tane olabilir (filtreli UNIQUE)."""
        return self._session.execute(
            self._select().where(TransportNote.job_id == job_id, TransportNote.status == "ISSUED")
        ).scalar_one_or_none()

    def add(self, note: TransportNote) -> TransportNote:
        note.tenant_id = self._tenant_id
        self._session.add(note)
        self._session.flush()
        return note


class NoteEventRepository(TenantRepository[TransportNoteEvent]):
    model = TransportNoteEvent

    def add(self, event: TransportNoteEvent) -> TransportNoteEvent:
        event.tenant_id = self._tenant_id
        self._session.add(event)
        self._session.flush()
        return event

    def for_note(self, note_id: int) -> list[TransportNoteEvent]:
        stmt = self._select().where(TransportNoteEvent.note_id == note_id)
        return list(
            self._session.execute(
                stmt.order_by(TransportNoteEvent.occurred_at, TransportNoteEvent.id)
            ).scalars()
        )
