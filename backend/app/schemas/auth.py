"""Kimlik doğrulama istek/yanıt şemaları (Pydantic v2). OpenAPI/Swagger bunlardan üretilir."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.core.context import Role


class LoginRequest(BaseModel):
    """Parola ile giriş isteği."""

    model_config = ConfigDict(
        json_schema_extra={"example": {"email": "admin@sirket.com", "password": "Parolanız"}}
    )

    email: EmailStr = Field(description="Kayıtlı e-posta adresi.")
    # Üst sınır: çok uzun bir parola Argon2'yi gereksiz yavaşlatıp sunucuyu yormasın (DoS).
    password: str = Field(min_length=1, max_length=128, description="Parola.")


class UserOut(BaseModel):
    """Kullanıcının dışarıya gösterilebilir bilgisi. Parola özeti ASLA yer almaz."""

    id: int
    tenant_id: int
    email: str
    full_name: str
    role: Role


class LoginData(BaseModel):
    """Başarılı girişte dönen veri."""

    access_token: str = Field(
        description="Korumalı uç noktalarda `Authorization: Bearer ...` olarak gönderilir."
    )
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Token'ın geçerlilik süresi (saniye).")
    user: UserOut
