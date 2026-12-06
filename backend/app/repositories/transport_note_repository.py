"""İrsaliye (transport_notes) ve olay (transport_note_events) veri erişimi. İş kuralı içermez."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import Select, or_, select

from app.core.plates import PlateError, normalize_plate
from app.models.transport_job import TransportJob
from app.models.transport_note import TransportNote, TransportNoteEvent
from app.repositories.base import TenantRepository, like_contains


@dataclass(frozen=True, slots=True)
class NoteRow:
    """İrsaliye + seferin numarası (liste/detay için salt-okunur projeksiyon)."""

    note: TransportNote
    job_number: str


@dataclass(frozen=True, slots=True)
class NoteFilter:
    status: str | None = None
    issued_from: date | None = None
    issued_to: date | None = None
    q: str | None = None
    job_id: int | None = None


class TransportNoteRepository(TenantRepository[TransportNote]):
    model = TransportNote

    def get(self, note_id: int) -> TransportNote | None:
        return self._session.execute(
            self._select().where(TransportNote.id == note_id)
        ).scalar_one_or_none()

    def get_for_update(self, note_id: int) -> TransportNote | None:
        """İrsaliyeyi KİLİTLEYEREK okur (`WITH (UPDLOCK, ROWLOCK)`, ADR-04).

        `populate_existing`: aynı Session'da daha önce kilitsiz yüklenmiş nesne varsa, kilitten
        SONRAKİ güncel değerlerle yenilenir (kilitsiz okunan bayat değere güvenilmez).
        Kilit sırası HER ZAMAN sefer -> irsaliyedir (deadlock önlemi).
        """
        stmt = (
            select(TransportNote)
            .where(TransportNote.tenant_id == self._tenant_id, TransportNote.id == note_id)
            .with_hint(TransportNote, "WITH (UPDLOCK, ROWLOCK)", "mssql")
            .execution_options(populate_existing=True)
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def get_view(self, note_id: int) -> NoteRow | None:
        row = self._session.execute(self._view().where(TransportNote.id == note_id)).one_or_none()
        return NoteRow(*row) if row is not None else None

    def _view(self) -> Select[Any]:
        return (
            select(TransportNote, TransportJob.job_number)
            .join(
                TransportJob,
                (TransportJob.tenant_id == TransportNote.tenant_id)
                & (TransportJob.id == TransportNote.job_id),
            )
            .where(TransportNote.tenant_id == self._tenant_id)
        )

    def search(
        self, criteria: NoteFilter, *, page: int, page_size: int
    ) -> tuple[list[NoteRow], int]:
        stmt = self._view()
        if criteria.status is not None:
            stmt = stmt.where(TransportNote.status == criteria.status)
        if criteria.issued_from is not None:
            stmt = stmt.where(TransportNote.issue_date >= criteria.issued_from)
        if criteria.issued_to is not None:
            stmt = stmt.where(TransportNote.issue_date <= criteria.issued_to)
        if criteria.job_id is not None:
            stmt = stmt.where(TransportNote.job_id == criteria.job_id)
        if criteria.q:
            pattern = like_contains(criteria.q)
            conditions = [
                TransportNote.document_number.like(pattern, escape="\\"),
                TransportNote.ss_shipper_title.like(pattern, escape="\\"),
                TransportNote.ss_receiver_title.like(pattern, escape="\\"),
                TransportJob.job_number.like(pattern, escape="\\"),
            ]
            # Plaka kayıtta normalize saklanır; "34 abc-123" araması da bulmalı.
            with suppress(PlateError):
                conditions.append(
                    TransportNote.ss_vehicle_plate.like(
                        like_contains(normalize_plate(criteria.q)), escape="\\"
                    )
                )
            stmt = stmt.where(or_(*conditions))
        rows, total = self._paginate_rows(
            stmt, TransportNote.id.desc(), page=page, page_size=page_size
        )
        return [NoteRow(*row) for row in rows], total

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

    def print_confirmation(self, note_id: int, print_count: int) -> TransportNoteEvent | None:
        stmt = self._select().where(
            TransportNoteEvent.note_id == note_id,
            TransportNoteEvent.event_type == "PRINT_CONFIRMED",
            TransportNoteEvent.detail == str(print_count),
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def for_note(self, note_id: int) -> list[TransportNoteEvent]:
        stmt = self._select().where(TransportNoteEvent.note_id == note_id)
        return list(
            self._session.execute(
                stmt.order_by(TransportNoteEvent.occurred_at, TransportNoteEvent.id)
            ).scalars()
        )
