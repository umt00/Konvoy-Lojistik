"""Şirket (tenant) profili şemaları.

`code` ve `is_active` istekten DEĞİŞTİRİLEMEZ (kimlik / hesap durumu). Oranlar parametriktir
(BR-INV-04): faturaya kopyalanır, kodda sabit değildir.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.money import Rate
from app.schemas.common import Opt30, Title200

Address500 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
TaxOffice100 = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
# VKN (10) ya da TCKN (11): DB CHECK ile aynı kural
TaxNumber = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^(\d{10}|\d{11})$")]
UnitRate = Annotated[Rate, Field(ge=0, le=1, description="0.2000 = %20")]


class TenantProfile(BaseModel):
    code: str
    title: str
    tax_office: str
    tax_number: str
    address: str
    phone: str | None
    default_vat_rate: Rate
    default_withholding_rate: Rate
    has_logo: bool = Field(description="Logo yüklü mü? Görüntü için `GET /tenant/logo`.")
    logo_updated_at: datetime | None


class TenantUpdate(BaseModel):
    """Gönderilmeyen alan değişmez. Zorunlu alanlara `null` gönderilirse 422."""

    model_config = ConfigDict(extra="forbid")

    title: Title200 | None = None
    tax_office: TaxOffice100 | None = None
    tax_number: TaxNumber | None = None
    address: Address500 | None = None
    phone: Opt30 = None
    default_vat_rate: UnitRate | None = None
    default_withholding_rate: UnitRate | None = None

    @model_validator(mode="after")
    def _required_not_null(self) -> Self:
        for field in (
            "title",
            "tax_office",
            "tax_number",
            "address",
            "default_vat_rate",
            "default_withholding_rate",
        ):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"'{field}' boş (null) olamaz")
        return self
