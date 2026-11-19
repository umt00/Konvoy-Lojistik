"""Kişisel verinin yapay zekâya GİTMEDEN önce gizlenmesi (BR-AI-04, KVKK).

Gizlenenler (yer tutucu ile değiştirilir; asıl değer hiçbir yere yazılmaz):
  * 11 haneli T.C. kimlik numarası        -> [TCKN]
  * Türkiye telefon numarası              -> [TEL]
  * IBAN (TR...)                          -> [IBAN]    (şartname dışı; gönderilmesi gereksiz)
  * e-posta adresi                        -> [EPOSTA]  (şartname dışı; aynı gerekçe)

Plaka, tonaj ve tarih gibi sefer bilgileri GİZLENMEZ: "34 ABC 123" ve "26 ton" telefon/TCKN desenine
uymaz. Sıra önemlidir: önce TCKN (11 hane), sonra IBAN ve e-posta, en son telefon; böylece 11 haneli
bir kimlik numarası telefon sanılmaz.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# 11 haneli, 0 ile başlamayan sayı; öncesinde/sonrasında rakam, nokta ya da virgül olmayan (böylece
# "12.345.678.901" gibi binlik ayraçlı bir miktarın parçası sanılmaz).
_TCKN = re.compile(r"(?<![\d.,])[1-9]\d{10}(?![\d.,]\d)(?!\d)")
_IBAN = re.compile(r"\bTR\d{2}(?:[\s]?\d{4}){5}[\s]?\d{2}\b", re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
# +90 / 0090 / 90 / 0 önekli ya da öneksiz 10 haneli numara; alan kodu 2-5 ile başlar. Arada boşluk,
# tire, nokta ve parantez olabilir: 0532 123 45 67, +90 (532) 123-45-67, 5321234567, 0212 555 00 11.
_PHONE = re.compile(
    r"(?<![\d.,])\(?(?:(?:\+90|0090|90|0)[\s\-.()]*)?[2-5]\d{2}\)?[\s\-.]*\d{3}[\s\-.]*\d{2}[\s\-.]*\d{2}(?!\d)"
)


@dataclass(frozen=True, slots=True)
class MaskResult:
    text: str
    tckn: int
    phone: int
    iban: int
    email: int

    @property
    def total(self) -> int:
        return self.tckn + self.phone + self.iban + self.email


def mask_personal_data(text: str) -> MaskResult:
    """Metindeki kişisel verileri yer tutucuyla değiştirir. Sayılar döner (değerler DEĞİL)."""
    out, tckn = _TCKN.subn("[TCKN]", text)
    out, iban = _IBAN.subn("[IBAN]", out)
    out, email = _EMAIL.subn("[EPOSTA]", out)
    out, phone = _PHONE.subn("[TEL]", out)
    return MaskResult(out, tckn, phone, iban, email)
