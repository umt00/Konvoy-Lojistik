"""services/note_snapshot.py birim testleri (veritabanı gerekmez; modeller bellekte kurulur).

Snapshot eşlemesi PROJECT_SOURCE §2b tablosudur. Yapısal testler, yeni bir `ss_*` kolonu eklenip
eşlemeye eklenmezse (ya da API şemasına yansıtılmazsa) KIRILIR.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.models.driver import Driver
from app.models.location import District, Province
from app.models.party import Party
from app.models.tenant import Tenant
from app.models.transport_job import TransportJob
from app.models.transport_note import TransportNote
from app.models.vehicle import Vehicle
from app.schemas.transport_note import NoteSnapshot
from app.services.note_snapshot import (
    MAX_ADDRESS_LENGTH,
    MAX_NOTES_LENGTH,
    build_snapshot,
    compose_notes,
    party_address,
    resolve_dispatch_date,
    validate_required_for_issue,
)

Place = tuple[int, str, int | None, str | None]  # (il kodu, il, ilçe kodu, ilçe)
GEBZE: Place = (41, "Kocaeli", 1338, "Gebze")
DILOVASI: Place = (41, "Kocaeli", 2061, "Dilovası")
YENIMAHALLE: Place = (6, "Ankara", 1723, "Yenimahalle")


def party(
    name: str, address: str | None = "Adres", *, place: Place | None = GEBZE, **extra: object
) -> Party:
    card = Party(name=name, address=address, is_active=True, **extra)
    if place is not None:
        province_code, province_name, district_id, district_name = place
        card.province_code = province_code
        card.province = Province(code=province_code, name=province_name)
        if district_id is not None and district_name is not None:
            card.district_id = district_id
            card.district = District(
                id=district_id, province_code=province_code, name=district_name
            )
    return card


def vehicle(plate: str = "34ABC123", active: bool = True, owner: str | None = None) -> Vehicle:
    return Vehicle(
        plate_number=plate,
        vehicle_type="TRUCK",
        ownership_type="OWNED",
        owner_title=owner,
        is_active=active,
    )


def driver(name: str = "Ali Yılmaz", active: bool = True) -> Driver:
    return Driver(full_name=name, is_active=active)


def ready_job(**overrides: object) -> TransportJob:
    values: dict[str, object] = {
        "customer_id": 1,
        "shipper_id": 2,
        "receiver_id": 3,
        "vehicle_id": 4,
        "driver_id": 5,
        "origin_address": "Dilovası",
        "destination_address": "Ankara",
        "cargo_description": "Çimento",
        "actual_quantity": Decimal("26"),
        "unit": "TON",
    }
    return TransportJob(**{**values, **overrides})


def rules(job: TransportJob, **cards: object) -> dict[str, str]:
    defaults: dict[str, object] = {
        "shipper": party("G"),
        "receiver": party("A"),
        "vehicle": vehicle(),
        "driver": driver(),
    }
    problems = validate_required_for_issue(job, **{**defaults, **cards})  # type: ignore[arg-type]
    return {p.field: p.rule for p in problems}


# ----------------------------------------------------------------------------- BR-NOTE-01


class TestRequiredFields:
    def test_complete_job_has_no_problems(self) -> None:
        assert rules(ready_job()) == {}

    def test_empty_job_reports_every_missing_field_at_once(self) -> None:
        empty = TransportJob()
        problems = validate_required_for_issue(
            empty, shipper=None, receiver=None, vehicle=None, driver=None
        )
        assert {p.field for p in problems} == {
            "customer_id",
            "shipper_id",
            "receiver_id",
            "origin_address",
            "destination_address",
            "vehicle_id",
            "driver_id",
            "cargo_description",
            "actual_quantity",
            "unit",
        }
        assert {p.rule for p in problems} == {"BR-NOTE-01"}

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("customer_id", None),
            ("origin_address", None),
            ("origin_address", "   "),
            ("destination_address", ""),
            ("cargo_description", "  "),
            ("actual_quantity", None),
            ("unit", None),
        ],
    )
    def test_each_required_job_field(self, field: str, value: object) -> None:
        assert rules(ready_job(**{field: value})) == {field: "BR-NOTE-01"}

    @pytest.mark.parametrize("quantity", [Decimal("0"), Decimal("-1"), Decimal("0.000")])
    def test_quantity_must_be_positive(self, quantity: Decimal) -> None:
        assert rules(ready_job(actual_quantity=quantity)) == {
            "actual_quantity": "BR-NOTE-01:positive"
        }

    def test_party_without_address_cannot_be_printed(self) -> None:
        assert rules(ready_job(), shipper=party("G", address=None)) == {
            "shipper_id": "BR-NOTE-01:address"
        }
        assert rules(ready_job(), receiver=party("A", address="  ")) == {
            "receiver_id": "BR-NOTE-01:address"
        }

    def test_party_without_province_and_district_cannot_be_printed(self) -> None:
        problems = validate_required_for_issue(
            ready_job(),
            shipper=party("G", place=None),
            receiver=party("A", place=(6, "Ankara", None, None)),
            vehicle=vehicle(),
            driver=driver(),
        )
        assert [(p.field, p.rule) for p in problems] == [
            ("shipper_id", "BR-NOTE-01:province"),
            ("shipper_id", "BR-NOTE-01:district"),
            ("receiver_id", "BR-NOTE-01:district"),
        ]

    def test_inactive_vehicle_and_driver(self) -> None:
        result = rules(ready_job(), vehicle=vehicle(active=False), driver=driver(active=False))
        assert result == {"vehicle_id": "BR-NOTE-01:inactive", "driver_id": "BR-NOTE-01:inactive"}

    def test_id_set_but_card_missing_counts_as_missing(self) -> None:
        problems = validate_required_for_issue(
            ready_job(), shipper=None, receiver=party("A"), vehicle=vehicle(), driver=driver()
        )
        assert [(p.field, p.rule) for p in problems] == [("shipper_id", "BR-NOTE-01")]

    def test_inactive_shipper_or_receiver_is_allowed(self) -> None:
        """Spec yalnızca araç ve şoförün aktif olmasını ister (BR-NOTE-01)."""
        inactive = party("G")
        inactive.is_active = False
        assert rules(ready_job(), shipper=inactive) == {}


# ----------------------------------------------------------------------------- tarih / not


class TestDispatchDate:
    def test_precedence_requested_then_planned_then_issue_day(self) -> None:
        issue_day, planned, requested = date(2026, 11, 16), date(2026, 11, 20), date(2026, 11, 18)
        assert resolve_dispatch_date(requested, planned, issue_day) == requested
        assert resolve_dispatch_date(None, planned, issue_day) == planned
        assert resolve_dispatch_date(None, None, issue_day) == issue_day


class TestComposeNotes:
    def test_all_parts_in_fixed_order(self) -> None:
        job = ready_job(
            notes="Şantiye 08:00-17:00",
            trailer_plate="34DRS456",
            shipper_waybill_ref="MC-1",
        )
        assert compose_notes(job) == (
            "Şantiye 08:00-17:00 · Yükleme: Dilovası · Dorse: 34DRS456 "
            "· Fabrika sevk irsaliye no: MC-1"
        )

    def test_missing_parts_are_skipped_not_blank(self) -> None:
        assert compose_notes(ready_job()) == "Yükleme: Dilovası"
        assert compose_notes(ready_job(notes="  ", trailer_plate=None)) == "Yükleme: Dilovası"

    def test_nothing_to_say_is_none_not_empty_string(self) -> None:
        assert compose_notes(TransportJob()) is None

    def test_deterministic(self) -> None:
        job = ready_job(notes="x", trailer_plate="34A1", shipper_waybill_ref="r")
        assert compose_notes(job) == compose_notes(job)

    def test_truncated_to_column_length_with_ellipsis(self) -> None:
        long = ready_job(notes="x" * 3000)
        result = compose_notes(long)
        assert result is not None
        assert len(result) == MAX_NOTES_LENGTH
        assert result.endswith("…")

    def test_exactly_at_the_limit_is_untouched(self) -> None:
        origin = "Yükleme: Dilovası"
        note = "n" * (MAX_NOTES_LENGTH - len(origin) - len(" · "))
        result = compose_notes(ready_job(notes=note))
        assert result is not None
        assert len(result) == MAX_NOTES_LENGTH
        assert not result.endswith("…")


# ----------------------------------------------------------------------------- snapshot


def _snapshot() -> dict[str, object]:
    carrier = Tenant(
        title="Konvoy Lojistik Ltd.",
        tax_office="Gebze VD",
        tax_number="1234567890",
        address="Gebze OSB",
    )
    shipper = party(
        "Marmara Çimento",
        address="Dilovası OSB",
        place=DILOVASI,
        tax_office="Dilovası VD",
        tax_number="9876543210",
        email="s@m.example",
        phone="0262",
    )
    receiver = party(
        "Başkent Yapı",
        address="Ostim",
        place=YENIMAHALLE,
        tax_office="Çankaya VD",
        tax_number="1122334455",
        email="d@b.example",
        phone="0312",
    )
    job = ready_job(
        trailer_plate="34DRS456",
        product_code="CMT-1",
        shipper_waybill_ref="MC-1",
        actual_quantity=Decimal("26"),
    )
    return build_snapshot(
        carrier=carrier,
        job=job,
        shipper=shipper,
        receiver=receiver,
        vehicle=vehicle("34ABC123", owner="Yıldız Nakliyat"),
        driver=driver("Ali Yılmaz"),
        dispatch_date=date(2026, 11, 16),
    )


class TestBuildSnapshot:
    def test_every_field_comes_from_its_documented_source(self) -> None:
        snap = _snapshot()
        assert snap == {
            "ss_carrier_title": "Konvoy Lojistik Ltd.",
            "ss_carrier_tax_office": "Gebze VD",
            "ss_carrier_tax_number": "1234567890",
            "ss_carrier_address": "Gebze OSB",
            "ss_shipper_title": "Marmara Çimento",
            "ss_shipper_address": "Dilovası OSB, Dilovası / Kocaeli",
            "ss_shipper_tax_office": "Dilovası VD",
            "ss_shipper_tax_number": "9876543210",
            "ss_shipper_email": "s@m.example",
            "ss_shipper_phone": "0262",
            "ss_receiver_title": "Başkent Yapı",
            "ss_receiver_address": "Ostim, Yenimahalle / Ankara",
            "ss_receiver_tax_office": "Çankaya VD",
            "ss_receiver_tax_number": "1122334455",
            "ss_receiver_email": "d@b.example",
            "ss_receiver_phone": "0312",
            "ss_origin": "Dilovası",
            "ss_destination": "Ankara",
            "ss_vehicle_plate": "34ABC123",
            "ss_trailer_plate": "34DRS456",
            "ss_vehicle_owner_title": "Yıldız Nakliyat",
            "ss_driver_name": "Ali Yılmaz",
            "ss_driver_identity_number": None,
            "ss_cargo_description": "Çimento",
            "ss_quantity": Decimal("26.000"),
            "ss_unit": "TON",
            "ss_product_code": "CMT-1",
            "ss_shipper_waybill_ref": "MC-1",
            "ss_dispatch_date": date(2026, 11, 16),
            "ss_notes": "Yükleme: Dilovası · Dorse: 34DRS456 · Fabrika sevk irsaliye no: MC-1",
        }

    def test_quantity_is_stored_at_column_scale(self) -> None:
        assert str(_snapshot()["ss_quantity"]) == "26.000"

    def test_driver_identity_number_is_never_copied(self) -> None:
        """KVKK / OQ-05: kartta TCKN dolu olsa bile forma/snapshot'a kopyalanmaz."""
        snap = build_snapshot(
            carrier=Tenant(title="T", tax_office="V", tax_number="1234567890", address="A"),
            job=ready_job(),
            shipper=party("G"),
            receiver=party("A"),
            vehicle=vehicle(),
            driver=Driver(full_name="Ali", identity_number="12345678901", is_active=True),
            dispatch_date=date(2026, 1, 1),
        )
        assert snap["ss_driver_identity_number"] is None
        assert "12345678901" not in {str(v) for v in snap.values()}

    def test_snapshot_covers_exactly_the_ss_columns_of_the_table(self) -> None:
        """YAPISAL: yeni bir `ss_*` kolonu eklenip eşlemeye konmazsa belge eksik/NULL kalırdı."""
        table_columns = {
            c.name for c in TransportNote.__table__.columns if c.name.startswith("ss_")
        }
        assert set(_snapshot()) == table_columns

    def test_api_schema_exposes_every_ss_column_except_the_identity_number(self) -> None:
        """YAPISAL: basılan her alan yanıtta da olmalı; kimlik no hiçbir zaman olmamalı."""
        exposed = {f"ss_{name}" for name in NoteSnapshot.model_fields}
        table_columns = {
            c.name for c in TransportNote.__table__.columns if c.name.startswith("ss_")
        }
        assert exposed == table_columns - {"ss_driver_identity_number"}


class TestPartyAddress:
    def test_street_and_place_join_into_one_line(self) -> None:
        assert party_address(party("G", address=" Taşocakları Mevkii ")) == (
            "Taşocakları Mevkii, Gebze / Kocaeli"
        )

    def test_place_alone_when_street_is_blank(self) -> None:
        assert party_address(party("G", address=None)) == "Gebze / Kocaeli"

    def test_province_alone_when_district_is_missing(self) -> None:
        card = party("G", address="Ostim", place=(6, "Ankara", None, None))
        assert party_address(card) == "Ostim, Ankara"

    def test_long_street_is_shortened_so_the_place_always_fits(self) -> None:
        text = party_address(party("G", address="x" * MAX_ADDRESS_LENGTH))
        assert len(text) == MAX_ADDRESS_LENGTH
        assert text.endswith("…, Gebze / Kocaeli")
