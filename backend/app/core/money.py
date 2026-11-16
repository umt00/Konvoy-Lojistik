"""Para, miktar ve oran tipleri (ADR-13, PROJECT_SOURCE kural 3).

KURAL: Para ve miktar için ASLA `float` hesabı yapılmaz. Burada:
  - `q_money / q_qty / q_rate`: `ROUND_HALF_UP` ile sabit ondalığa yuvarlar (hesap sonuçları).
  - `Money / Quantity / Rate`: API giriş/çıkış tipleri. Girişte FAZLA ondalık REDDEDİLİR
    (sessizce yuvarlanmaz): 10.005 TL gönderen istemci hata alır.

JSON'dan gelen `15000.50` gibi sayılar Python'da `float` olarak çözülür; bunlar ikili kesirle
değil, **yazıldığı haliyle** (`repr`) Decimal'e çevrilir: 0.1 -> Decimal("0.1"), 0.10000000000000001
DEĞİL. En güvenli istemci davranışı yine de değeri string göndermektir ("15000.50").
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any

from pydantic import BeforeValidator, Field

MONEY_PLACES = Decimal("0.01")
QTY_PLACES = Decimal("0.001")
RATE_PLACES = Decimal("0.0001")


def _quantize(value: Decimal, places: Decimal) -> Decimal:
    if not value.is_finite():
        raise ValueError("Sonlu bir sayı bekleniyor (NaN/Infinity kabul edilmez)")
    return value.quantize(places, rounding=ROUND_HALF_UP)


def q_money(value: Decimal) -> Decimal:
    """Para: 2 ondalık, ROUND_HALF_UP (ADR-13)."""
    return _quantize(value, MONEY_PLACES)


def q_qty(value: Decimal) -> Decimal:
    """Miktar: 3 ondalık, ROUND_HALF_UP."""
    return _quantize(value, QTY_PLACES)


def q_rate(value: Decimal) -> Decimal:
    """Oran: 4 ondalık (0.2000 = %20), ROUND_HALF_UP."""
    return _quantize(value, RATE_PLACES)


def _to_decimal(value: Any) -> Any:
    """float -> yazıldığı haliyle Decimal. bool ve diğer tipler olduğu gibi (pydantic reddeder)."""
    if isinstance(value, bool):
        raise ValueError("Sayısal değer bekleniyor")
    if isinstance(value, float):
        return Decimal(repr(value))
    return value


# DECIMAL(18,2) / (18,3) / (5,4) ile birebir: toplam hane ve ondalık sınırı DB ile aynı.
Money = Annotated[Decimal, BeforeValidator(_to_decimal), Field(max_digits=18, decimal_places=2)]
Quantity = Annotated[Decimal, BeforeValidator(_to_decimal), Field(max_digits=18, decimal_places=3)]
Rate = Annotated[Decimal, BeforeValidator(_to_decimal), Field(max_digits=5, decimal_places=4)]

PositiveMoney = Annotated[
    Decimal, BeforeValidator(_to_decimal), Field(gt=0, max_digits=18, decimal_places=2)
]
PositiveQuantity = Annotated[
    Decimal, BeforeValidator(_to_decimal), Field(gt=0, max_digits=18, decimal_places=3)
]
NonNegativeMoney = Annotated[
    Decimal, BeforeValidator(_to_decimal), Field(ge=0, max_digits=18, decimal_places=2)
]
