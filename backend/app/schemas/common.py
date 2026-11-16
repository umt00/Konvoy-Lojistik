"""Şemalarda ortak tipler (Pydantic v2).

Boş string `""` isteğe bağlı alanlarda `None` sayılır (formlar boş alanı "" gönderir).
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BeforeValidator, EmailStr, StringConstraints

from app.core.plates import Plate


def _blank_to_none(value: Any) -> Any:
    return None if isinstance(value, str) and not value.strip() else value


def _strip(max_length: int) -> StringConstraints:
    return StringConstraints(strip_whitespace=True, max_length=max_length)


# Zorunlu metin (en az 1 karakter, boşluklar kırpılır)
Title200 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Name150 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]

# İsteğe bağlı metin: "" -> None
Opt30 = Annotated[Annotated[str, _strip(30)] | None, BeforeValidator(_blank_to_none)]
Opt50 = Annotated[Annotated[str, _strip(50)] | None, BeforeValidator(_blank_to_none)]
Opt100 = Annotated[Annotated[str, _strip(100)] | None, BeforeValidator(_blank_to_none)]
Opt200 = Annotated[Annotated[str, _strip(200)] | None, BeforeValidator(_blank_to_none)]
Opt500 = Annotated[Annotated[str, _strip(500)] | None, BeforeValidator(_blank_to_none)]
Opt1000 = Annotated[Annotated[str, _strip(1000)] | None, BeforeValidator(_blank_to_none)]
OptEmail = Annotated[EmailStr | None, BeforeValidator(_blank_to_none)]

# Vergi no: VKN (10) ya da TCKN (11), yalnız rakam (DB CHECK ile aynı kural).
_TAX_PATTERN = StringConstraints(strip_whitespace=True, pattern=r"^(\d{10}|\d{11})$")
OptTaxNumber = Annotated[Annotated[str, _TAX_PATTERN] | None, BeforeValidator(_blank_to_none)]
# Şoför T.C. kimlik no: tam 11 hane
_IDENTITY_PATTERN = StringConstraints(strip_whitespace=True, pattern=r"^\d{11}$")
OptIdentityNumber = Annotated[
    Annotated[str, _IDENTITY_PATTERN] | None, BeforeValidator(_blank_to_none)
]

# İsteğe bağlı plaka: "" -> None, doluysa normalize edilir (BR-JOB-07)
OptPlate = Annotated[Plate | None, BeforeValidator(_blank_to_none)]
