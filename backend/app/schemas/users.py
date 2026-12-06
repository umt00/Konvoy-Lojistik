"""Kullanıcı yönetimi, davet ve parola sıfırlama şemaları (Pydantic v2)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from app.core.context import Role

FullName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
# Bağlantı anahtarı 256 bit rastgele (43 karakter). Alt/üst sınır, anlamsız girdiyi erken eler.
LinkToken = Annotated[
    str, Field(min_length=20, max_length=200, description="Bağlantıdaki anahtar.")
]
NewPassword = Annotated[str, Field(min_length=1, max_length=128, description="Yeni parola.")]


class UserInviteRequest(BaseModel):
    """Yöneticinin yeni çalışan davet etme isteği."""

    model_config = ConfigDict(extra="forbid")  # bilinmeyen alan 422 (AUTHZ-05)

    email: EmailStr = Field(description="Davet edilecek kişinin e-postası (giriş adresi olacak).")
    full_name: FullName
    role: Role = Field(
        description="ADMIN, OPERATOR, FINANCE, DISPATCHER (irsaliye hazırlayıcı) ya da VIEWER."
    )


class UserSummary(BaseModel):
    """Şirket kullanıcısının özeti. Parola özeti ASLA yer almaz."""

    id: int
    email: str
    full_name: str
    role: Role
    # active: giriş yapabilir · invited: davet bekliyor (henüz parola belirlemedi) · inactive: pasif
    status: Literal["active", "invited", "inactive"]


class InviteResultData(BaseModel):
    """Davet gönderme/yenileme sonucu."""

    user: UserSummary
    sent: bool = Field(description="Davet e-postası gönderildi mi? Bekleme/saatlik sınırda false.")
    retry_after_seconds: int = Field(description="Yeniden göndermek için beklenecek süre (sn).")


class AcceptInviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # bilinmeyen alan 422 (AUTHZ-05)

    token: LinkToken
    password: NewPassword


class ForgotPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # bilinmeyen alan 422 (AUTHZ-05)

    email: EmailStr


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # bilinmeyen alan 422 (AUTHZ-05)

    token: LinkToken
    password: NewPassword


class PasswordSetData(BaseModel):
    """Parola belirlendi. Sonraki adım: normal giriş (+ e-posta kodu)."""

    status: Literal["password_set"] = "password_set"


class MessageData(BaseModel):
    message: str


class RoleChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # bilinmeyen alan 422 (AUTHZ-05)

    role: Role = Field(description="Yeni rol: ADMIN, OPERATOR, FINANCE, DISPATCHER ya da VIEWER.")
