"""Fatura hesapları: SAF fonksiyonlar (I/O yok, `float` yok). P4.

Kurallar (spec §3 / PROJECT_SOURCE):
  BR-INV-03  Kalem tutarı. PER_UNIT -> `ROUND((billable ?? actual quantity) x unit_price, 2)`;
             PER_TRIP -> miktar 1, birim `TRIP`, tutar `unit_price`.
  BR-INV-04  Toplamlar. `vat = ROUND(subtotal x vat_rate, 2)`; `withholding = ROUND(vat x
             withholding_rate, 2)` (müşteri tevkifat uygulamıyorsa oran 0); `grand = subtotal +
             vat`; `payable = grand - withholding` (cari borç budur).
  BR-JOB-05  Faturalanacak miktar boşsa fiili miktar kullanılır.

Yuvarlama ADR-13: HER ara sonuç `ROUND_HALF_UP` ile 2 ondalığa yuvarlanır (`core.money.q_money`);
banker's rounding kullanılmaz. Toplam, yuvarlanmış kalem tutarlarının toplamıdır (kalemler ile
fatura toplamı arasında kuruş farkı OLUŞMAZ).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.core.money import q_money, q_qty

TRIP_UNIT = "TRIP"
DESCRIPTION_MAX = 500
_ZERO = Decimal("0.00")

PriceType = Literal["PER_UNIT", "PER_TRIP"]


class PricingError(ValueError):
    """Fiyatlanamayan sefer. `field`, eksik/geçersiz alanı söyler (API `details`)."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True, slots=True)
class LineAmount:
    """Bir fatura kaleminin donmuş değerleri (`invoice_items.ss_*` + `line_total`)."""

    quantity: Decimal
    unit: str
    unit_price: Decimal
    total: Decimal


@dataclass(frozen=True, slots=True)
class InvoiceTotals:
    subtotal: Decimal
    vat_amount: Decimal
    withholding_amount: Decimal
    grand_total: Decimal
    payable_total: Decimal


def line_for_job(
    *,
    price_type: str,
    actual_quantity: Decimal | None,
    billable_quantity: Decimal | None,
    unit: str | None,
    unit_price: Decimal | None,
) -> LineAmount:
    """BR-INV-03 / BR-JOB-05. Eksik/geçersiz veri `PricingError` olur, sessiz varsayım yok."""
    if unit_price is None:
        raise PricingError("unit_price", "Birim fiyat girilmemiş.")
    if unit_price < 0:
        raise PricingError("unit_price", "Birim fiyat negatif olamaz.")
    price = q_money(unit_price)

    if price_type == "PER_TRIP":
        return LineAmount(q_qty(Decimal(1)), TRIP_UNIT, price, price)
    if price_type != "PER_UNIT":
        raise PricingError("price_type", f"Bilinmeyen fiyat türü: {price_type}")

    quantity = billable_quantity if billable_quantity is not None else actual_quantity
    if quantity is None or quantity <= 0:
        raise PricingError("billable_quantity", "Faturalanacak miktar sıfırdan büyük olmalı.")
    if not unit:
        raise PricingError("unit", "Birim girilmemiş.")
    qty = q_qty(quantity)
    if qty <= 0:  # 0.0004 gibi: 3 ondalığa yuvarlanınca sıfırlanan miktar
        raise PricingError("billable_quantity", "Faturalanacak miktar sıfırdan büyük olmalı.")
    return LineAmount(qty, unit, price, q_money(qty * price))


def effective_withholding_rate(withholding_applies: bool, tenant_rate: Decimal) -> Decimal:
    """Müşteri tevkifat uygulamıyorsa oran 0, aksi hâlde şirket varsayılanı (BR-INV-04)."""
    return tenant_rate if withholding_applies else Decimal("0.0000")


def compute_totals(
    line_totals: Iterable[Decimal], vat_rate: Decimal, withholding_rate: Decimal
) -> InvoiceTotals:
    """BR-INV-04. Kalem tutarları zaten 2 ondalıktır; toplam onların toplamıdır."""
    if not (Decimal(0) <= vat_rate <= Decimal(1)):
        raise PricingError("vat_rate", "KDV oranı 0 ile 1 arasında olmalı.")
    if not (Decimal(0) <= withholding_rate <= Decimal(1)):
        raise PricingError("withholding_rate", "Tevkifat oranı 0 ile 1 arasında olmalı.")
    subtotal = q_money(sum((q_money(t) for t in line_totals), _ZERO))
    vat = q_money(subtotal * vat_rate)
    withholding = q_money(vat * withholding_rate)
    grand = subtotal + vat
    return InvoiceTotals(
        subtotal=subtotal,
        vat_amount=vat,
        withholding_amount=withholding,
        grand_total=grand,
        payable_total=grand - withholding,
    )


def item_description(
    document_number: str, origin: str, destination: str, cargo_description: str
) -> str:
    """Kalem açıklaması: "A-000123 · İzmit → Ankara · Çimento" (en çok 500 karakter)."""
    text = f"{document_number} · {origin} → {destination} · {cargo_description}"
    return text if len(text) <= DESCRIPTION_MAX else text[: DESCRIPTION_MAX - 1] + "…"
