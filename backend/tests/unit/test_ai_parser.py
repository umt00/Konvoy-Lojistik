"""Taslak üretici (BR-AI-03, BR-JOB-06): eşleştirme, belirsiz miktar ve eksik alan uyarıları."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.ai.extraction import Extraction
from app.ai.parser import Cards, build_draft

CARDS = Cards(
    parties=[
        (1, "Gebze Çimento A.Ş.", False, True, False),  # yalnız gönderen
        (2, "Ankara Yapı Market", False, False, True),  # yalnız alıcı
        (3, "Mavi Müteahhitlik", True, False, False),  # yalnız müşteri
        (4, "Hem Hem Ltd.", True, True, True),
    ],
    vehicles=[(10, "34ABC123"), (11, "06XY456")],
    drivers=[(20, "Ali Yılmaz"), (21, "Veli Demir")],
)


def draft(extraction: Extraction, **kw: object):  # type: ignore[no-untyped-def]
    return build_draft(extraction, CARDS, source="FALLBACK", warnings=kw.get("warnings", []))  # type: ignore[arg-type]


FULL = Extraction(
    customer="Mavi Müteahhitlik",
    shipper="Gebze Çimento",
    receiver="Ankara Yapı Market",
    origin_address="Gebze Çimento",
    destination_address="Ankara Yapı Market",
    vehicle_plate="34 abc 123",
    driver_name="Ali Yılmaz",
    cargo_description="torbalı çimento",
    quantity="26",
    unit="TON",
    planned_date=date(2026, 11, 20),
)


class TestMatching:
    def test_a_complete_extraction_is_matched_to_the_cards(self) -> None:
        result = draft(FULL)
        assert [c.id for c in result.customer] == [3]
        assert [c.id for c in result.shipper] == [1] and [c.id for c in result.receiver] == [2]
        assert [c.id for c in result.vehicle] == [10] and [c.id for c in result.driver] == [20]
        assert result.quantity == Decimal("26.000") and result.unit == "TON"
        assert result.planned_date == date(2026, 11, 20) and result.source == "FALLBACK"
        assert result.warnings == []  # her şey bulundu: uyarı yok

    def test_a_party_registered_with_another_role_warns_instead_of_matching(self) -> None:
        # "Ankara Yapı Market" yalnız alıcı: gönderen sorulursa eşleşmez, kayıtlı olduğu söylenir
        result = draft(Extraction(shipper="Ankara Yapı Market"))
        assert [(c.id, c.score) for c in result.shipper] == [(None, 0.0)]
        assert any("gönderen olarak işaretli değil" in w for w in result.warnings)

    def test_unknown_values_are_marked_new_and_nothing_is_created(self) -> None:
        result = draft(Extraction(shipper="Bilinmeyen Lojistik", vehicle_plate="35 QQQ 999"))
        assert [c.id for c in result.shipper] == [None] and [c.id for c in result.vehicle] == [None]
        assert result.shipper[0].label == "Bilinmeyen Lojistik"
        assert not any("işaretli değil" in w for w in result.warnings)

    def test_a_company_with_every_role_matches_any_role(self) -> None:
        result = draft(Extraction(customer="Hem Hem", shipper="Hem Hem", receiver="Hem Hem"))
        assert [c.id for c in result.customer + result.shipper + result.receiver] == [4, 4, 4]


class TestQuantity:
    def test_an_ambiguous_turkish_quantity_asks_for_confirmation(self) -> None:
        result = draft(Extraction(quantity="27.460", unit="KG"))
        assert result.quantity == Decimal("27460.000")
        assert any("Miktar belirsiz" in w and "27460" in w and "KG" in w for w in result.warnings)

    def test_a_plain_or_decimal_comma_quantity_has_no_ambiguity_warning(self) -> None:
        for raw, value in (("26", "26.000"), ("27,46", "27.460")):
            result = draft(Extraction(quantity=raw, unit="TON"))
            assert result.quantity == Decimal(value)
            assert not any("belirsiz" in w for w in result.warnings)

    def test_a_missing_unit_is_flagged(self) -> None:
        result = draft(Extraction(quantity="26"))
        assert result.unit is None and any("Birim anlaşılamadı" in w for w in result.warnings)

    def test_garbage_zero_and_negative_quantities_are_dropped_with_a_warning(self) -> None:
        for raw in ("çok", "1,2,3", "0", "0,0"):
            result = draft(Extraction(quantity=raw, unit="TON"))
            assert result.quantity is None
            assert any("Miktar" in w for w in result.warnings), raw

    def test_the_quantity_is_rounded_to_three_decimals_like_the_database(self) -> None:
        assert draft(Extraction(quantity="1,23456", unit="TON")).quantity == Decimal("1.235")


class TestWarnings:
    def test_missing_fields_are_listed_once_in_one_sentence(self) -> None:
        result = draft(Extraction())
        (sentence,) = [w for w in result.warnings if w.startswith("Metinde bulunamayan")]
        for label in ("plaka", "miktar", "çıkış/varış yeri", "şoför", "tarih"):
            assert label in sentence

    def test_an_invalid_trailer_plate_is_dropped_with_a_warning(self) -> None:
        result = draft(Extraction(trailer_plate="34 ŞAB 123"))
        assert result.trailer_plate is None and any("Dorse" in w for w in result.warnings)

    def test_a_valid_trailer_plate_is_normalised(self) -> None:
        assert draft(Extraction(trailer_plate="06 xy-456")).trailer_plate == "06XY456"

    def test_caller_warnings_are_kept_first(self) -> None:
        result = draft(Extraction(), warnings=["önceki uyarı"])
        assert result.warnings[0] == "önceki uyarı"

    def test_the_callers_list_is_not_mutated(self) -> None:
        given = ["a"]
        draft(Extraction(), warnings=given)
        assert given == ["a"]

    def test_the_source_is_passed_through(self) -> None:
        assert build_draft(Extraction(), CARDS, source="LLM", warnings=[]).source == "LLM"
