"""PricingService (saf fonksiyonlar): AT-10, AT-11, AT-14 sayıları, yuvarlama, hata durumları.

Veritabanı gerekmez. Kural kimlikleri test adlarında: BR-INV-03, BR-INV-04, BR-JOB-05.
"""

from __future__ import annotations

import random
from decimal import Decimal

import pytest

from app.services.pricing import (
    DESCRIPTION_MAX,
    LineAmount,
    PricingError,
    compute_totals,
    effective_withholding_rate,
    item_description,
    line_for_job,
)

D = Decimal


def unit_line(**kw: object) -> LineAmount:
    base: dict[str, object] = {
        "price_type": "PER_UNIT",
        "actual_quantity": D("18"),
        "billable_quantity": None,
        "unit": "TON",
        "unit_price": D("100"),
    }
    base.update(kw)
    return line_for_job(**base)  # type: ignore[arg-type]


# ------------------------------------------------------------------------------ BR-INV-03


class TestLine:
    def test_at10_billable_quantity_wins_over_actual(self) -> None:
        """AT-10: fiili 18 TON, faturalanacak 25 -> kalem 25 x birim fiyat (BR-JOB-05)."""
        line = unit_line(billable_quantity=D("25"), unit_price=D("100"))
        assert (line.quantity, line.unit, line.unit_price, line.total) == (
            D("25.000"),
            "TON",
            D("100.00"),
            D("2500.00"),
        )

    def test_actual_quantity_is_used_when_billable_is_empty(self) -> None:
        line = unit_line(billable_quantity=None)
        assert (line.quantity, line.total) == (D("18.000"), D("1800.00"))

    def test_at11_per_trip_is_one_trip_at_the_trip_price(self) -> None:
        """AT-11: PER_TRIP 15.000 TL -> 1 TRIP x 15.000; miktar alanları yok sayılır."""
        line = line_for_job(
            price_type="PER_TRIP",
            actual_quantity=D("18"),
            billable_quantity=D("25"),
            unit="TON",
            unit_price=D("15000"),
        )
        assert (line.quantity, line.unit, line.unit_price, line.total) == (
            D("1.000"),
            "TRIP",
            D("15000.00"),
            D("15000.00"),
        )

    def test_per_trip_needs_no_quantity_or_unit(self) -> None:
        line = line_for_job(
            price_type="PER_TRIP",
            actual_quantity=None,
            billable_quantity=None,
            unit=None,
            unit_price=D("1"),
        )
        assert line.total == D("1.00")

    def test_round_half_up_not_bankers(self) -> None:
        """1.005 x 1.00 = 1.005 -> 1.01 (banker's rounding 1.00 verirdi)."""
        assert unit_line(actual_quantity=D("1.005"), unit_price=D("1")).total == D("1.01")
        assert unit_line(actual_quantity=D("2.5"), unit_price=D("0.01")).total == D("0.03")  # 0.025
        assert unit_line(actual_quantity=D("0.5"), unit_price=D("0.01")).total == D("0.01")  # 0.005

    def test_total_uses_the_rounded_quantity(self) -> None:
        """Miktar 3 ondalığa yuvarlanır; toplam yuvarlanmış miktarla hesaplanır."""
        line = unit_line(actual_quantity=D("1.0004"), unit_price=D("10"))
        assert (line.quantity, line.total) == (D("1.000"), D("10.00"))

    def test_zero_price_is_allowed_at_line_level(self) -> None:
        """Kalem 0 olabilir; D14 (`payable > 0`) FATURA düzeyinde zorlanır."""
        assert unit_line(unit_price=D("0")).total == D("0.00")

    @pytest.mark.parametrize(
        ("overrides", "field"),
        [
            ({"unit_price": None}, "unit_price"),
            ({"unit_price": D("-1")}, "unit_price"),
            ({"actual_quantity": None, "billable_quantity": None}, "billable_quantity"),
            ({"actual_quantity": D("0")}, "billable_quantity"),
            ({"billable_quantity": D("0")}, "billable_quantity"),  # 0 BOŞ değildir: fiiliye düşmez
            ({"billable_quantity": D("-3")}, "billable_quantity"),
            ({"actual_quantity": D("0.0004")}, "billable_quantity"),  # yuvarlanınca 0
            ({"unit": None}, "unit"),
            ({"unit": ""}, "unit"),
            ({"price_type": "PER_HOUR"}, "price_type"),
        ],
    )
    def test_invalid_input_raises_with_the_offending_field(
        self, overrides: dict[str, object], field: str
    ) -> None:
        with pytest.raises(PricingError) as caught:
            unit_line(**overrides)
        assert caught.value.field == field

    def test_no_float_anywhere(self) -> None:
        line = unit_line(billable_quantity=D("25.5"), unit_price=D("99.99"))
        for value in (line.quantity, line.unit_price, line.total):
            assert isinstance(value, Decimal)


# ------------------------------------------------------------------------------ BR-INV-04


class TestTotals:
    def test_at14_vat_and_withholding(self) -> None:
        """AT-14: 100.000 + KDV %20 = 20.000; tevkifat 2/10 = 4.000; ödenecek 116.000."""
        totals = compute_totals([D("100000.00")], D("0.2000"), D("0.2000"))
        assert totals.subtotal == D("100000.00")
        assert totals.vat_amount == D("20000.00")
        assert totals.withholding_amount == D("4000.00")
        assert totals.grand_total == D("120000.00")
        assert totals.payable_total == D("116000.00")

    def test_no_withholding_means_payable_equals_grand_total(self) -> None:
        totals = compute_totals([D("100.00")], D("0.2000"), D("0.0000"))
        assert (totals.withholding_amount, totals.payable_total) == (D("0.00"), D("120.00"))

    def test_subtotal_is_the_sum_of_rounded_lines(self) -> None:
        """Kalem toplamı ile fatura toplamı arasında kuruş farkı oluşmaz."""
        lines = [D("0.01"), D("0.02"), D("0.03")]
        assert compute_totals(lines, D("0"), D("0")).subtotal == D("0.06")

    def test_vat_rounding_is_half_up(self) -> None:
        # 0.25 x 0.2 = 0.05 ; 0.025 -> 0.03 (yarım yukarı)
        assert compute_totals([D("0.25")], D("0.1"), D("0")).vat_amount == D("0.03")
        # tevkifat KDV'nin yuvarlanmış tutarı üzerinden: 0.13 x 0.2 = 0.026 -> 0.03
        totals = compute_totals([D("0.65")], D("0.2"), D("0.2"))
        assert (totals.vat_amount, totals.withholding_amount) == (D("0.13"), D("0.03"))

    def test_empty_invoice_totals_are_zero(self) -> None:
        totals = compute_totals([], D("0.2"), D("0.2"))
        assert totals.payable_total == D("0.00")

    @pytest.mark.parametrize(
        ("vat", "wh"), [(D("-0.01"), D("0")), (D("1.01"), D("0")), (D("0.2"), D("1.5"))]
    )
    def test_rates_must_be_between_zero_and_one(self, vat: Decimal, wh: Decimal) -> None:
        with pytest.raises(PricingError):
            compute_totals([D("1")], vat, wh)

    def test_identities_hold_for_random_invoices(self) -> None:
        """Tohumlu rastgele: grand = subtotal + vat; payable = grand - withholding; hepsi 2 ondalık,
        Decimal; tevkifat hiçbir zaman KDV'yi aşmaz."""
        rng = random.Random(20261116)
        for _ in range(500):
            lines = [D(rng.randint(0, 10_000_000)) / D(100) for _ in range(rng.randint(1, 8))]
            vat = D(rng.choice(["0", "0.01", "0.1", "0.18", "0.2"]))
            wh = D(rng.choice(["0", "0.2", "0.5", "0.9"]))
            t = compute_totals(lines, vat, wh)
            assert t.grand_total == t.subtotal + t.vat_amount
            assert t.payable_total == t.grand_total - t.withholding_amount
            assert t.withholding_amount <= t.vat_amount
            assert t.payable_total >= 0
            for value in (t.subtotal, t.vat_amount, t.withholding_amount, t.payable_total):
                assert isinstance(value, Decimal) and value == value.quantize(D("0.01"))


class TestWithholdingRate:
    def test_customer_without_withholding_gets_zero(self) -> None:
        assert effective_withholding_rate(False, D("0.2000")) == D("0.0000")

    def test_customer_with_withholding_gets_the_tenant_default(self) -> None:
        assert effective_withholding_rate(True, D("0.2000")) == D("0.2000")


# ------------------------------------------------------------------------------ açıklama


class TestDescription:
    def test_format(self) -> None:
        assert (
            item_description("A-000123", "İzmit", "Ankara", "Çimento")
            == "A-000123 · İzmit → Ankara · Çimento"
        )

    def test_truncated_to_the_column_limit(self) -> None:
        text = item_description("A-000123", "x" * 500, "y" * 500, "z" * 500)
        assert len(text) == DESCRIPTION_MAX and text.endswith("…")
        assert text.startswith("A-000123 · ")
