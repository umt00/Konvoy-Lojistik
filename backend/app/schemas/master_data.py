"""Kart (firma, araç, şoför) ve koçan şemaları. İstek/yanıt sözleşmesi (OpenAPI'ye yansır).

GÜVENLİK: istek şemalarında `tenant_id` YOKTUR; şirket yalnızca JWT'den gelir (PROJECT_SOURCE
kural 4). `extra="forbid"` ile fazladan alan (ör. gönderilen `tenant_id`) sessizce yok sayılmaz,
reddedilir.

PATCH semantiği: gönderilmeyen alan DEĞİŞMEZ; açıkça `null` gönderilen (boş olabilen) alan
TEMİZLENİR. Zorunlu alanlara `null` gönderilirse 422.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.plates import Plate
from app.schemas.common import (
    Name150,
    Opt30,
    Opt100,
    Opt200,
    Opt500,
    OptEmail,
    OptIdentityNumber,
    OptPlate,
    OptTaxNumber,
    Title200,
)

# INT sınırı: CHECK next_number <= end_number + 1 taşmasın diye en büyük değerden 1 küçük.
MAX_NUMBER = 2_147_483_646


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _reject_null_for_required(model: BaseModel, required: tuple[str, ...]) -> None:
    for field in required:
        if field in model.model_fields_set and getattr(model, field) is None:
            raise ValueError(f"'{field}' boş (null) olamaz")


# ------------------------------------------------------------------------------ firma

# İl plaka kodu ve NVİ ilçe kodu (migration 024). Varlık ve il-ilçe uyumu serviste denetlenir.
ProvinceCode = Annotated[int, Field(ge=1, le=81)]
DistrictId = Annotated[int, Field(ge=1, le=32767)]


class PartyCreate(_Strict):
    name: Title200
    tax_office: Opt100 = None
    tax_number: OptTaxNumber = None
    address: Opt500 = None
    province_code: ProvinceCode | None = None
    district_id: DistrictId | None = None
    phone: Opt30 = None
    email: OptEmail = None
    is_customer: bool = False
    is_shipper: bool = False
    is_receiver: bool = False
    withholding_applies: bool = True


class PartyUpdate(_Strict):
    name: Title200 | None = None
    tax_office: Opt100 = None
    tax_number: OptTaxNumber = None
    address: Opt500 = None
    province_code: ProvinceCode | None = None
    district_id: DistrictId | None = None
    phone: Opt30 = None
    email: OptEmail = None
    is_customer: bool | None = None
    is_shipper: bool | None = None
    is_receiver: bool | None = None
    withholding_applies: bool | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _required_not_null(self) -> Self:
        _reject_null_for_required(
            self,
            (
                "name",
                "is_customer",
                "is_shipper",
                "is_receiver",
                "withholding_applies",
                "is_active",
            ),
        )
        return self


class PartyOut(BaseModel):
    id: int
    name: str
    tax_office: str | None
    tax_number: str | None
    address: str | None
    province_code: int | None
    province_name: str | None
    district_id: int | None
    district_name: str | None
    phone: str | None
    email: str | None
    is_customer: bool
    is_shipper: bool
    is_receiver: bool
    withholding_applies: bool
    is_active: bool
    created_at: datetime


# ------------------------------------------------------------------------------ araç

VehicleType = Literal["TRUCK", "TRACTOR"]
OwnershipType = Literal["OWNED", "LEASED"]


class VehicleCreate(_Strict):
    plate_number: Plate
    vehicle_type: VehicleType
    ownership_type: OwnershipType
    default_trailer_plate: OptPlate = None
    owner_title: Opt200 = None


class VehicleUpdate(_Strict):
    plate_number: Plate | None = None
    vehicle_type: VehicleType | None = None
    ownership_type: OwnershipType | None = None
    default_trailer_plate: OptPlate = None
    owner_title: Opt200 = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _required_not_null(self) -> Self:
        _reject_null_for_required(
            self, ("plate_number", "vehicle_type", "ownership_type", "is_active")
        )
        return self


class VehicleOut(BaseModel):
    id: int
    plate_number: str
    vehicle_type: VehicleType
    ownership_type: OwnershipType
    default_trailer_plate: str | None
    owner_title: str | None
    is_active: bool
    created_at: datetime


# ------------------------------------------------------------------------------ şoför


class DriverCreate(_Strict):
    full_name: Name150
    identity_number: OptIdentityNumber = Field(
        default=None, description="T.C. kimlik no (11 hane). YALNIZCA yazılır; yanıtta maskelidir."
    )
    phone: Opt30 = None


class DriverUpdate(_Strict):
    full_name: Name150 | None = None
    identity_number: OptIdentityNumber = None
    phone: Opt30 = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _required_not_null(self) -> Self:
        _reject_null_for_required(self, ("full_name", "is_active"))
        return self


class DriverOut(BaseModel):
    id: int
    full_name: str
    identity_number_masked: str | None = Field(
        description="Örn. `*******8901`. Tam numara hiçbir yanıtta dönmez (KVKK)."
    )
    phone: str | None
    is_active: bool
    created_at: datetime


# ------------------------------------------------------------------------------ koçan

SeriesCode = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_upper=True, min_length=1, max_length=10, pattern=r"^[A-Za-z0-9]+$"
    ),
]


class NoteSeriesCreate(_Strict):
    series_code: SeriesCode = Field(description="Seri harfi/kodu (büyük harfe çevrilir), örn. A.")
    start_number: int = Field(ge=1, le=MAX_NUMBER)
    end_number: int = Field(ge=1, le=MAX_NUMBER)
    number_width: int = Field(default=6, ge=1, le=12, description="Sıfır dolgusu: 6 -> 000123.")
    description: Opt200 = None

    @model_validator(mode="after")
    def _range_order(self) -> Self:
        if self.end_number < self.start_number:
            raise ValueError("end_number, start_number'dan küçük olamaz")
        return self


class NoteSeriesOut(BaseModel):
    id: int
    series_code: str
    start_number: int
    end_number: int
    next_number: int = Field(description="Sıradaki kullanılacak numara.")
    number_width: int
    description: str | None
    is_active: bool
    remaining: int = Field(description="Kalan kullanılabilir numara sayısı.")
    exhausted: bool = Field(description="Koçan bitti mi (next_number = end_number + 1).")
    created_at: datetime
