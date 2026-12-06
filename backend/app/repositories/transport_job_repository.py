"""Sefer (transport_jobs) veri erişimi. İş kuralı içermez (ADR-06).

Liste/detay, arayüzün ihtiyacı olan firma/araç/şoför ADLARINI tek sorguda getirir (LEFT JOIN).
Bu, salt-okunur bir projeksiyondur; JOIN'ler `(tenant_id, id)` çiftiyle yapılır, yani başka
şirketin kartına yanlışlıkla bağlanma imkânı yoktur (bileşik FK ile aynı ilke, ADR-05).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import Select, and_, or_, select
from sqlalchemy.orm import aliased

from app.models.driver import Driver
from app.models.party import Party
from app.models.transport_job import TransportJob
from app.models.vehicle import Vehicle
from app.repositories.base import TenantRepository, like_contains


@dataclass(frozen=True, slots=True)
class JobRow:
    """Sefer + bağlı kartların görünen adları."""

    job: TransportJob
    customer_name: str | None
    shipper_name: str | None
    receiver_name: str | None
    vehicle_plate: str | None
    driver_name: str | None


@dataclass(frozen=True, slots=True)
class JobFilter:
    execution_status: str | None = None
    invoicing_status: str | None = None
    customer_id: int | None = None
    planned_from: date | None = None
    planned_to: date | None = None
    q: str | None = None
    delivered_from: datetime | None = None
    delivered_before: datetime | None = None


class TransportJobRepository(TenantRepository[TransportJob]):
    model = TransportJob

    def get(self, job_id: int) -> TransportJob | None:
        return self._session.execute(
            self._select().where(TransportJob.id == job_id)
        ).scalar_one_or_none()

    def get_for_update(self, job_id: int) -> TransportJob | None:
        """Seferi KİLİTLEYEREK okur (`WITH (UPDLOCK, ROWLOCK)`).

        SQLAlchemy'nin `with_for_update()` ifadesi SQL Server'da kilit ÜRETMEZ (ADR-04); ipucu
        açıkça verilir. Aynı seferi aynı anda düzenleyen ikinci istek, birincinin transaction'ı
        bitene kadar burada BEKLER. Kilit commit/rollback ile kalkar.
        """
        stmt = (
            select(TransportJob)
            .where(TransportJob.tenant_id == self._tenant_id, TransportJob.id == job_id)
            .with_hint(TransportJob, "WITH (UPDLOCK, ROWLOCK)", "mssql")
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def add(self, job: TransportJob) -> TransportJob:
        job.tenant_id = self._tenant_id
        self._session.add(job)
        self._session.flush()
        return job

    def _view(self) -> Select[Any]:
        customer, shipper, receiver = aliased(Party), aliased(Party), aliased(Party)

        def join_on(alias: Any, column: Any) -> Any:
            return and_(alias.tenant_id == TransportJob.tenant_id, alias.id == column)

        return (
            select(
                TransportJob,
                customer.name,
                shipper.name,
                receiver.name,
                Vehicle.plate_number,
                Driver.full_name,
            )
            .outerjoin(customer, join_on(customer, TransportJob.customer_id))
            .outerjoin(shipper, join_on(shipper, TransportJob.shipper_id))
            .outerjoin(receiver, join_on(receiver, TransportJob.receiver_id))
            .outerjoin(Vehicle, join_on(Vehicle, TransportJob.vehicle_id))
            .outerjoin(Driver, join_on(Driver, TransportJob.driver_id))
            .where(TransportJob.tenant_id == self._tenant_id)
        )

    def get_view(self, job_id: int) -> JobRow | None:
        row = self._session.execute(self._view().where(TransportJob.id == job_id)).one_or_none()
        return JobRow(*row) if row is not None else None

    def search(self, criteria: JobFilter, *, page: int, page_size: int) -> tuple[list[JobRow], int]:
        stmt = self._view()
        if criteria.execution_status is not None:
            stmt = stmt.where(TransportJob.execution_status == criteria.execution_status)
        if criteria.invoicing_status is not None:
            stmt = stmt.where(TransportJob.invoicing_status == criteria.invoicing_status)
        if criteria.customer_id is not None:
            stmt = stmt.where(TransportJob.customer_id == criteria.customer_id)
        if criteria.planned_from is not None:
            stmt = stmt.where(TransportJob.planned_date >= criteria.planned_from)
        if criteria.planned_to is not None:
            stmt = stmt.where(TransportJob.planned_date <= criteria.planned_to)
        if criteria.delivered_from is not None:
            stmt = stmt.where(TransportJob.delivered_at >= criteria.delivered_from)
        if criteria.delivered_before is not None:
            stmt = stmt.where(TransportJob.delivered_at < criteria.delivered_before)
        if criteria.q:
            pattern = like_contains(criteria.q)
            stmt = stmt.where(
                or_(
                    TransportJob.job_number.like(pattern, escape="\\"),
                    TransportJob.cargo_description.like(pattern, escape="\\"),
                    TransportJob.shipper_waybill_ref.like(pattern, escape="\\"),
                )
            )
        rows, total = self._paginate_rows(
            stmt, TransportJob.id.desc(), page=page, page_size=page_size
        )
        return [JobRow(*row) for row in rows], total
