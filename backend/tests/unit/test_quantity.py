"""Türkçe miktar ayrıştırıcı (BR-JOB-06): '.' binlik, ',' ondalık; belirsizlik onay ister."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.quantity import parse_turkish_quantity

D = Decimal


@pytest.mark.parametrize(
    ("raw", "value", "ambiguous"),
    [
        ("26", D("26"), False),
        ("0", D("0"), False),
        ("27,46", D("27.46"), False),
        ("0,5", D("0.5"), False),
        ("1.234,5", D("1234.5"), False),
        ("1.234.567,89", D("1234567.89"), False),
        # belirsiz: 27.460 -> yirmi yedi bin dört yüz altmış (Türkçe), ama 27,46 olabilir
        ("27.460", D("27460"), True),
        ("1.000", D("1000"), True),
        ("1.234.567", D("1234567"), True),
        # Türkçe'de nokta ondalık olamaz: ondalık sanılır ve ONAY istenir
        ("27.5", D("27.5"), True),
        ("1,234.56", D("1234.56"), True),  # İngilizce biçim
        (" 26 ", D("26"), False),
    ],
)
def test_parses_and_flags_ambiguity(raw: str, value: Decimal, ambiguous: bool) -> None:
    parsed = parse_turkish_quantity(raw)
    assert (parsed.value, parsed.ambiguous) == (value, ambiguous)


@pytest.mark.parametrize(
    "raw", ["", "  ", "abc", "1,2,3", "1..2", ",5", ".5", "12-3", "1 000.5.5", "٣", "26 ton", "--1"]
)
def test_invalid_input_raises(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_turkish_quantity(raw)


def test_no_float_anywhere() -> None:
    assert isinstance(parse_turkish_quantity("27,46").value, Decimal)
    assert parse_turkish_quantity("27,46").value == D("27.46")  # 27.46 float hatası yok


@pytest.mark.parametrize("raw", ["٣,٥", "٣٤.٥٦٧", "1,٥", "١.٠٠٠,٥", "٢٦"])
def test_non_ascii_digits_are_refused_in_every_notation(raw: str) -> None:
    """`Decimal` Arapça-Hint rakamlarını kabul eder; biz yalnız ASCII kabul ederiz (her yazımda)."""
    with pytest.raises(ValueError):
        parse_turkish_quantity(raw)


@pytest.mark.parametrize("raw", ["1,2,3", "1,2,3,4", "0,1,"])
def test_multiple_decimal_commas_are_invalid(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_turkish_quantity(raw)
