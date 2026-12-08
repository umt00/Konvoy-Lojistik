"""İrsaliye snapshot'ı ve düzenleme ön koşulları: SAF fonksiyonlar (DB yok, birim testlenebilir).

Belgeye basılan her değer düzenleme anında kartlardan `ss_*` kolonlarına KOPYALANIR (BR-NOTE-05);
sonradan kart değişse de belge değişmez. Eşleme PROJECT_SOURCE §2b tablosunu birebir izler.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from app.core.envelope import ErrorDetail
from app.core.money import q_qty
from app.models.driver import Driver
from app.models.party import Party
from app.models.tenant import Tenant
from app.models.transport_job import TransportJob
from app.models.vehicle import Vehicle

TEMPLATE_VERSION = "matbu-v1"
MAX_NOTES_LENGTH = 1000  # ss_notes NVARCHAR(1000)
MAX_ADDRESS_LENGTH = 500  # ss_shipper_address / ss_receiver_address NVARCHAR(500)
RULE = "BR-NOTE-01"


def _blank(value: str | None) -> bool:
    return value is None or not value.strip()


def validate_required_for_issue(
    job: TransportJob,
    *,
    shipper: Party | None,
    receiver: Party | None,
    vehicle: Vehicle | None,
    driver: Driver | None,
) -> list[ErrorDetail]:
    """BR-NOTE-01: düzenleme öncesi zorunlu alanlar. TÜM eksikler tek seferde döner."""
    errors: list[ErrorDetail] = []

    def add(field: str, rule: str = RULE) -> None:
        errors.append(ErrorDetail(field=field, rule=rule))

    if job.customer_id is None:
        add("customer_id")

    for field, party in (("shipper_id", shipper), ("receiver_id", receiver)):
        if getattr(job, field) is None or party is None:
            add(field)
        else:  # firma kartında adres, il ya da ilçe eksik: forma basılamaz
            if _blank(party.address):
                add(field, f"{RULE}:address")
            if party.province_code is None:
                add(field, f"{RULE}:province")
            if party.district_id is None:
                add(field, f"{RULE}:district")

    if _blank(job.origin_address):
        add("origin_address")
    if _blank(job.destination_address):
        add("destination_address")

    for field, card, active in (
        ("vehicle_id", vehicle, vehicle is not None and vehicle.is_active),
        ("driver_id", driver, driver is not None and driver.is_active),
    ):
        if getattr(job, field) is None or card is None:
            add(field)
        elif not active:
            add(field, f"{RULE}:inactive")

    if _blank(job.cargo_description):
        add("cargo_description")
    if job.actual_quantity is None:
        add("actual_quantity")
    elif job.actual_quantity <= Decimal(0):
        add("actual_quantity", f"{RULE}:positive")
    if job.unit is None:
        add("unit")
    return errors


def resolve_dispatch_date(requested: date | None, planned: date | None, issue_date: date) -> date:
    """Fiili Sevk Tarihi: istekteki `dispatch_date` ?? sefer `planned_date` ?? düzenleme günü."""
    return requested or planned or issue_date


def compose_notes(job: TransportJob) -> str | None:
    """Notlar kutusunun metni (deterministik): sefer notu, yükleme yeri, dorse, fabrika belge no.

    Şablonda ayrı alanı olmayan ama belgede görünmesi gereken bilgiler buraya birleşir. Sonuç
    `ss_notes` olarak DONAR. 1000 karakteri aşarsa kesilir ("…").
    """
    parts: list[str] = []
    if not _blank(job.notes):
        parts.append(str(job.notes).strip())
    if not _blank(job.origin_address):
        parts.append(f"Yükleme: {str(job.origin_address).strip()}")
    if not _blank(job.trailer_plate):
        parts.append(f"Dorse: {job.trailer_plate}")
    if not _blank(job.shipper_waybill_ref):
        parts.append(f"Fabrika sevk irsaliye no: {str(job.shipper_waybill_ref).strip()}")
    if not parts:
        return None
    text = " · ".join(parts)
    return text if len(text) <= MAX_NOTES_LENGTH else text[: MAX_NOTES_LENGTH - 1] + "…"


def party_address(party: Party) -> str:
    """Belgeye basılan firma adresi: "Taşocakları Mevkii No:5, Gebze / Kocaeli".

    Kartta il ve ilçe ayrı (listeden) tutulur; belgede tek satır olarak birleşir ve DONAR.
    """
    street = (party.address or "").strip()
    place = party.place or ""
    room = MAX_ADDRESS_LENGTH - (len(place) + 2 if place and street else len(place))
    if len(street) > room:  # adres 500'e yakınsa il/ilçe sığsın diye sokak kısmı kısalır
        street = street[: room - 1] + "…"
    return ", ".join(part for part in (street, place) if part)


def build_snapshot(
    *,
    carrier: Tenant,
    job: TransportJob,
    shipper: Party,
    receiver: Party,
    vehicle: Vehicle,
    driver: Driver,
    dispatch_date: date,
) -> dict[str, Any]:
    """`transport_notes.ss_*` değerleri. Ön koşullar (BR-NOTE-01) önceden doğrulanmış olmalı."""
    assert job.actual_quantity is not None and job.unit is not None  # BR-NOTE-01 sonrası
    return {
        "ss_carrier_title": carrier.title,
        "ss_carrier_tax_office": carrier.tax_office,
        "ss_carrier_tax_number": carrier.tax_number,
        "ss_carrier_address": carrier.address,
        "ss_shipper_title": shipper.name,
        "ss_shipper_address": party_address(shipper),
        "ss_shipper_tax_office": shipper.tax_office,
        "ss_shipper_tax_number": shipper.tax_number,
        "ss_shipper_email": shipper.email,
        "ss_shipper_phone": shipper.phone,
        "ss_receiver_title": receiver.name,
        "ss_receiver_address": party_address(receiver),
        "ss_receiver_tax_office": receiver.tax_office,
        "ss_receiver_tax_number": receiver.tax_number,
        "ss_receiver_email": receiver.email,
        "ss_receiver_phone": receiver.phone,
        "ss_origin": job.origin_address,
        "ss_destination": job.destination_address,
        "ss_vehicle_plate": vehicle.plate_number,
        "ss_trailer_plate": job.trailer_plate,
        "ss_vehicle_owner_title": vehicle.owner_title,
        "ss_driver_name": driver.full_name,
        "ss_driver_identity_number": None,  # KVKK, OQ-05: forma basılmaz
        "ss_cargo_description": job.cargo_description,
        "ss_quantity": q_qty(job.actual_quantity),
        "ss_unit": job.unit,
        "ss_product_code": job.product_code,
        "ss_shipper_waybill_ref": job.shipper_waybill_ref,
        "ss_dispatch_date": dispatch_date,
        "ss_notes": compose_notes(job),
    }
