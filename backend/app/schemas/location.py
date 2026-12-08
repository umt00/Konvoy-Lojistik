"""İl / ilçe listesi yanıtı (firma kartında il ve ilçe seçimi için)."""

from __future__ import annotations

from pydantic import BaseModel


class DistrictOut(BaseModel):
    id: int  # NVİ/MAKS ilçe kodu
    name: str


class ProvinceOut(BaseModel):
    code: int  # plaka kodu
    name: str
    districts: list[DistrictOut]
