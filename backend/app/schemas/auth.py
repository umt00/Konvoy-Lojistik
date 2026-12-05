"""Kimlik doğrulama istek/yanıt şemaları (Pydantic v2). OpenAPI/Swagger bunlardan üretilir."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.core.context import Role


class LoginRequest(BaseModel):
    """Parola ile giriş isteği."""

    model_config = ConfigDict(
        extra="forbid",  # bilinmeyen alan 422 (AUTHZ-05)
        json_schema_extra={"example": {"email": "admin@sirket.com", "password": "Parolanız"}},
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


class LoginAuthenticated(BaseModel):
    """Giriş TAMAMLANDI: erişim token'ı verildi (`status = "authenticated"`)."""

    status: Literal["authenticated"] = "authenticated"
    access_token: str = Field(
        description="Korumalı uç noktalarda `Authorization: Bearer ...` olarak gönderilir."
    )
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Token'ın geçerlilik süresi (saniye).")
    user: UserOut


class MfaRequired(BaseModel):
    """Parola doğru; e-postaya gelen kod bekleniyor (`status = "mfa_required"`)."""

    status: Literal["mfa_required"] = "mfa_required"
    challenge_token: str = Field(
        description="Kodla birlikte `POST /auth/mfa/verify`a gönderilen kısa ömürlü bilet. "
        "Erişim token'ı DEĞİLDİR; korumalı uç noktalarda çalışmaz."
    )
    expires_in: int = Field(description="Biletin ve kodun geçerlilik süresi (saniye).")
    masked_email: str = Field(description="Kodun gönderildiği adres, maskeli (k***@gmail.com).")


# `status` alanına bakarak iki yanıt biçiminden birini ayırır; OpenAPI'de de böyle görünür.
LoginData = Annotated[LoginAuthenticated | MfaRequired, Field(discriminator="status")]


class MfaVerifyRequest(BaseModel):
    """E-postaya gelen kodu doğrulama isteği."""

    model_config = ConfigDict(extra="forbid")  # bilinmeyen alan 422 (AUTHZ-05)

    challenge_token: str = Field(
        min_length=1, max_length=2048, description="Giriş yanıtındaki bilet."
    )
    # Yalnızca 6 rakam. Desen hatasında girilen değer yanıta geri yazılmaz.
    code: str = Field(pattern=r"^\d{6}$", description="E-postaya gelen 6 haneli kod.")


class MfaResendRequest(BaseModel):
    """Kodu yeniden gönderme isteği."""

    model_config = ConfigDict(extra="forbid")  # bilinmeyen alan 422 (AUTHZ-05)

    challenge_token: str = Field(
        min_length=1, max_length=2048, description="Giriş yanıtındaki bilet."
    )


class MfaResendData(BaseModel):
    sent: bool = Field(description="Yeni kod gönderildi mi? Bekleme/saatlik sınırda false.")
    retry_after_seconds: int = Field(description="Yeniden istemek için beklenecek süre (saniye).")
