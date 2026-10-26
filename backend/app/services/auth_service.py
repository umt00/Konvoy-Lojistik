"""Kimlik doğrulama iş mantığı (ADR-09). İş kuralları YALNIZCA services katmanında yaşar.

İki ayrı sorumluluk var ve bilinçli olarak ayrı tutuldu:

  1. KİMLİK KANITLAMA ("sen kimsin?")   -> `login_with_password(...)`   (bugün)
                                           `login_with_otp(...)`        (ileride, e-posta kodu)
  2. TOKEN VERME      ("al bu bilet")   -> `issue_token(...)`           (hepsi için ortak)

Giriş yöntemi ne olursa olsun, kimliği kanıtlanan kullanıcı `AuthenticatedUser` olarak
`issue_token`'a verilir ve aynı biçimde bir JWT çıkar. Diğer hiçbir katman (uç noktalar, yetki
kontrolleri, repository'ler) kullanıcının nasıl giriş yaptığını bilmez. Bu yüzden e-posta
koduyla giriş eklemek mevcut kodu DEĞİŞTİRMEZ, yalnızca yeni bir metot ekler.

Token'ın içindeki bilgiler yalnızca beyandır: her istekte (`resolve_context`) kullanıcı
veritabanından okunur; pasife alınmışsa ya da rolü değişmişse token geçerli olsa bile reddedilir.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.context import RequestContext, Role
from app.core.errors import AppError, ErrorCode
from app.core.security import (
    TokenError,
    create_access_token,
    decode_access_token,
    verify_dummy_password,
    verify_password,
)
from app.repositories.user_repository import (
    LoginLookupRepository,
    UserRecord,
    UserRepository,
)
from app.schemas.auth import UserOut

# Giriş başarısızlığında HER durum için aynı mesaj: "e-posta yok", "parola yanlış", "hesap
# pasif" birbirinden ayırt edilemesin (hesap numaralandırma / user enumeration saldırısı).
INVALID_CREDENTIALS_MESSAGE = "E-posta veya parola hatalı."
INVALID_SESSION_MESSAGE = "Oturum geçersiz veya süresi doldu."


class AuthMethod(StrEnum):
    """Giriş yöntemi. Token'daki `amr` claim'ine yazılır (RFC 8176).

    İleride e-posta kodu girişi eklenirken buraya `OTP = "otp"` eklenir.
    """

    PASSWORD = "pwd"


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    """Kimliği kanıtlanmış kullanıcı. `issue_token` yalnızca bunu kabul eder."""

    user_id: int
    tenant_id: int
    role: Role
    email: str
    full_name: str


@dataclass(frozen=True, slots=True)
class IssuedToken:
    access_token: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class LoginResult:
    user: AuthenticatedUser
    token: IssuedToken
    expires_in: int  # saniye


def _utc_now_naive() -> datetime:
    """Şimdi (UTC), saat dilimsiz. DATETIME2 kolonları saat dilimi tutmaz; UTC saklanır (ADR-13)."""
    return datetime.now(UTC).replace(tzinfo=None)


def _invalid_credentials() -> AppError:
    return AppError(ErrorCode.UNAUTHORIZED, INVALID_CREDENTIALS_MESSAGE)


def _invalid_session() -> AppError:
    return AppError(ErrorCode.UNAUTHORIZED, INVALID_SESSION_MESSAGE)


class AuthService:
    """Giriş, token verme ve token'dan istek bağlamı üretme."""

    def __init__(self, session: Session, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    # ------------------------------------------------------------- 1. kimlik kanıtlama

    def login_with_password(self, email: str, password: str) -> LoginResult:
        """E-posta + parola ile giriş. Başarılıysa token verir; değilse 401."""
        # DB collation büyük/küçük harfe duyarsız olsa da e-postayı biz de normalize ederiz.
        normalized = email.strip().lower()

        # Transaction'ı (ADR-07) service açar; hata fırlatılırsa otomatik geri alınır.
        with self._session.begin():
            record = LoginLookupRepository(self._session).get_by_email(normalized)
            if record is None:
                # Kullanıcı yoksa da Argon2 çalıştır: yanıt süresi "var ama parola yanlış"
                # durumuyla aynı olsun, süre farkından e-posta kayıtlı mı anlaşılmasın.
                verify_dummy_password(password)
                raise _invalid_credentials()
            # Önce parolayı doğrula, SONRA pasiflik kontrolü: süre davranışı aynı kalır.
            if not verify_password(password, record.user.password_hash):
                raise _invalid_credentials()
            if not self._is_usable(record):
                raise _invalid_credentials()

            repository = UserRepository(self._session, record.user.tenant_id)
            repository.touch_last_login(record.user.id, _utc_now_naive())
            user = self._to_authenticated(record)

        token = self.issue_token(user, AuthMethod.PASSWORD)
        expires_in = int((token.expires_at - datetime.now(UTC)).total_seconds())
        return LoginResult(user=user, token=token, expires_in=max(expires_in, 0))

    # ------------------------------------------------------------- 2. token verme

    def issue_token(self, user: AuthenticatedUser, method: AuthMethod) -> IssuedToken:
        """Kimliği kanıtlanmış kullanıcı için JWT üretir. TÜM giriş yöntemleri bunu kullanır."""
        access_token, expires_at = create_access_token(
            user_id=user.user_id,
            tenant_id=user.tenant_id,
            role=user.role,
            amr=(method.value,),
            secret=self._settings.jwt_secret.get_secret_value(),
            expires_minutes=self._settings.jwt_expire_minutes,
        )
        return IssuedToken(access_token=access_token, expires_at=expires_at)

    # ------------------------------------------------------------- 3. her istekte doğrulama

    def resolve_context(self, token: str) -> RequestContext:
        """Token'ı doğrular ve kullanıcıyı veritabanıyla teyit edip istek bağlamını üretir.

        Reddedilen her durumda aynı 401 döner (ayrıntı istemciye verilmez):
        imza/süre hatası, kullanıcı yok, başka şirkete ait, pasif kullanıcı/şirket, rol değişmiş.
        """
        try:
            claims = decode_access_token(
                token, secret=self._settings.jwt_secret.get_secret_value()
            )
        except TokenError as exc:
            raise _invalid_session() from exc

        with self._session.begin():
            # Tenant'a kilitli sorgu: token'daki tid ile eşleşmeyen kullanıcı hiç bulunmaz.
            record = UserRepository(self._session, claims.tenant_id).get_with_tenant_status(
                claims.user_id
            )
            if record is None or not self._is_usable(record):
                raise _invalid_session()
            if record.user.role != claims.role.value:
                raise _invalid_session()
            return RequestContext(
                user_id=record.user.id,
                tenant_id=record.user.tenant_id,
                role=Role(record.user.role),
            )

    def get_profile(self, ctx: RequestContext) -> UserOut:
        """Giriş yapmış kullanıcının kendi bilgisi (`/auth/me`)."""
        with self._session.begin():
            record = UserRepository(self._session, ctx.tenant_id).get_with_tenant_status(
                ctx.user_id
            )
            if record is None:
                raise _invalid_session()
            return UserOut(
                id=record.user.id,
                tenant_id=record.user.tenant_id,
                email=record.user.email,
                full_name=record.user.full_name,
                role=Role(record.user.role),
            )

    # ------------------------------------------------------------- yardımcılar

    @staticmethod
    def _is_usable(record: UserRecord) -> bool:
        """Hem kullanıcı hem bağlı olduğu şirket aktif olmalı."""
        return bool(record.user.is_active and record.tenant_active)

    @staticmethod
    def _to_authenticated(record: UserRecord) -> AuthenticatedUser:
        return AuthenticatedUser(
            user_id=record.user.id,
            tenant_id=record.user.tenant_id,
            role=Role(record.user.role),
            email=record.user.email,
            full_name=record.user.full_name,
        )
