"""core/money.py, core/plates.py ve core/clock.py birim testleri (veritabanı gerekmez)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import BaseModel, ValidationError

from app.core.clock import today_istanbul, utc_now_naive
from app.core.money import (
    Money,
    PositiveQuantity,
    Quantity,
    Rate,
    q_money,
    q_qty,
    q_rate,
)
from app.core.plates import MAX_PLATE_LENGTH, Plate, PlateError, normalize_plate

# ----------------------------------------------------------------------------- yuvarlama


class TestRounding:
    def test_half_up_not_bankers_rounding(self) -> None:
        # Python'un varsayılan yuvarlaması 'banker's' (yarıya en yakın çift): 2.675 -> 2.68 ama
        # 0.125 -> 0.12. ADR-13 ROUND_HALF_UP ister: her zaman yukarı.
        assert q_money(Decimal("0.125")) == Decimal("0.13")
        assert q_money(Decimal("2.675")) == Decimal("2.68")
        assert q_money(Decimal("10.005")) == Decimal("10.01")

    def test_quantize_places(self) -> None:
        assert str(q_money(Decimal("5"))) == "5.00"
        assert str(q_qty(Decimal("27.46"))) == "27.460"
        assert str(q_rate(Decimal("0.2"))) == "0.2000"

    def test_vat_and_withholding_example_at14(self) -> None:
        """AT-14 sayıları: 100.000 -> KDV %20 = 20.000 -> tevkifat 2/10 = 4.000 -> 116.000."""
        subtotal = Decimal("100000")
        vat = q_money(subtotal * Decimal("0.2000"))
        withholding = q_money(vat * Decimal("0.2000"))
        assert (vat, withholding) == (Decimal("20000.00"), Decimal("4000.00"))
        assert subtotal + vat - withholding == Decimal("116000.00")

    @pytest.mark.parametrize("bad", [Decimal("NaN"), Decimal("Infinity")])
    def test_non_finite_rejected(self, bad: Decimal) -> None:
        with pytest.raises(ValueError):
            q_money(bad)


class _Payload(BaseModel):
    amount: Money
    qty: Quantity | None = None
    rate: Rate | None = None


class TestPydanticTypes:
    def test_string_is_exact(self) -> None:
        assert _Payload(amount="15000.50").amount == Decimal("15000.50")  # type: ignore[arg-type]

    def test_json_float_is_taken_as_written_not_as_binary_fraction(self) -> None:
        # 0.1 ikili kesirde 0.1000000000000000055...; repr ile 0.1 olarak okunmalı.
        parsed = _Payload.model_validate_json('{"amount": 0.1}')
        assert parsed.amount == Decimal("0.1")

    def test_too_many_decimals_rejected_not_rounded(self) -> None:
        with pytest.raises(ValidationError):
            _Payload(amount="10.005")  # type: ignore[arg-type]

    def test_too_many_digits_rejected(self) -> None:
        with pytest.raises(ValidationError):  # DECIMAL(18,2): en çok 16 tam hane
            _Payload(amount="12345678901234567.00")  # type: ignore[arg-type]

    def test_bool_rejected(self) -> None:
        with pytest.raises(ValidationError):
            _Payload(amount=True)  # type: ignore[arg-type]

    def test_quantity_three_decimals_and_rate_four(self) -> None:
        payload = _Payload(amount="1", qty="27.460", rate="0.2000")  # type: ignore[arg-type]
        assert payload.qty == Decimal("27.460")
        assert payload.rate == Decimal("0.2000")
        with pytest.raises(ValidationError):
            _Payload(amount="1", qty="1.0001")  # type: ignore[arg-type]

    def test_positive_quantity_rejects_zero_and_negative(self) -> None:
        class Q(BaseModel):
            q: PositiveQuantity

        assert Q(q="18").q == Decimal("18")  # type: ignore[arg-type]
        for bad in ("0", "-1"):
            with pytest.raises(ValidationError):
                Q(q=bad)  # type: ignore[arg-type]

    def test_turkish_thousand_separator_is_not_guessed(self) -> None:
        """BR-JOB-06: '27.460' API'de ondalıktır (27,46 ton). Türkçe yorum ARAYÜZÜN işidir."""

        class Q(BaseModel):
            q: Quantity

        assert Q(q="27.460").q == Decimal("27.460")  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            Q(q="27,46")  # type: ignore[arg-type]  # virgül API'de geçersiz


# ----------------------------------------------------------------------------- plaka


class TestPlates:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("34 abc 123", "34ABC123"),
            ("34-ABC-123", "34ABC123"),
            ("  06 ab 1234  ", "06AB1234"),
            ("34.ABC.123", "34ABC123"),
            ("34ABC123", "34ABC123"),
        ],
    )
    def test_normalizes(self, raw: str, expected: str) -> None:
        assert normalize_plate(raw) == expected

    @pytest.mark.parametrize("raw", ["34 ŞAB 123", "34 abı 123", "34 İAB 123", "34 ÇAB 12", "34Ü1"])
    def test_turkish_characters_rejected_not_converted(self, raw: str) -> None:
        # 'ı'.upper() == 'I': sessiz dönüşüm başka bir plakayla çakışma yaratırdı.
        with pytest.raises(PlateError):
            normalize_plate(raw)

    @pytest.mark.parametrize("raw", ["", "   ", "---", "34/ABC/123", "34_ABC", "34ABC#1"])
    def test_empty_and_symbols_rejected(self, raw: str) -> None:
        with pytest.raises(PlateError):
            normalize_plate(raw)

    def test_length_limit_matches_column(self) -> None:
        assert normalize_plate("A" * MAX_PLATE_LENGTH) == "A" * MAX_PLATE_LENGTH
        with pytest.raises(PlateError):
            normalize_plate("A" * (MAX_PLATE_LENGTH + 1))

    def test_pydantic_type_normalizes_and_rejects(self) -> None:
        class V(BaseModel):
            plate: Plate

        assert V(plate=" 34 abc 123 ").plate == "34ABC123"
        with pytest.raises(ValidationError):
            V(plate="34 ŞAB 123")


# ----------------------------------------------------------------------------- saat


class TestClock:
    def test_utc_now_naive_has_no_tzinfo(self) -> None:
        assert utc_now_naive().tzinfo is None

    def test_istanbul_date_differs_from_utc_date_late_evening(self) -> None:
        # 14 Kasım 22:30 UTC = 15 Kasım 01:30 İstanbul (UTC+3): iş tarihi bir gün İLERİDE.
        moment = datetime(2026, 11, 14, 22, 30, tzinfo=UTC)
        assert moment.date().isoformat() == "2026-11-14"
        assert today_istanbul(moment).isoformat() == "2026-11-15"

    def test_istanbul_date_same_day_midday(self) -> None:
        assert today_istanbul(datetime(2026, 11, 14, 9, 0, tzinfo=UTC)).isoformat() == "2026-11-14"

    def test_naive_datetime_rejected(self) -> None:
        with pytest.raises(ValueError):
            today_istanbul(datetime(2026, 11, 14, 9, 0))  # noqa: DTZ001 (kasıtlı: tz'siz)
