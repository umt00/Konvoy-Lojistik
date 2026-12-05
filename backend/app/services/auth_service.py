"""Kimlik doğrulama iş mantığı (ADR-09). İş kuralları YALNIZCA services katmanında yaşar.

Giriş iki adımlıdır (2FA; `MFA_ENABLED` açıkken):

    ADIM 1  login_with_password(e-posta, parola)  ->  parola doğruysa e-postaya 6 haneli kod gider,
                                                       kullanıcıya "doğrulama bileti" (challenge
                                                       token) verilir. Henüz erişim token'ı YOK.
    ADIM 2  verify_mfa(bilet, kod)                ->  kod doğruysa erişim token'ı verilir.
            resend_mfa(bilet)                     ->  kod gelmediyse yenisi (bekleme + saat sınırı).

Oturum (SES-01/03):
    refresh(token)  ->  geçerli token'ı yenisiyle değiştirir; girişin mutlak üst sınırını
                        (`SESSION_MAX_HOURS`, token'daki `sat`) AŞAMAZ.
    logout(ctx)     ->  kullanıcının "kart sürümünü" artırır: TÜM cihazlardaki oturumlar düşer.
                        Tek cihazdan çıkış bilinçli olarak yok (jti iptal listesi gerekirdi).

MFA kapalıysa ADIM 1 doğrudan erişim token'ı verir (eski davranış).

Sorumluluklar bilinçli olarak ayrıdır:
  * KİMLİK KANITLAMA ("sen kimsin?")  -> parola ve/veya e-posta kodu doğrulaması
  * TOKEN VERME      ("al bu bilet")  -> `issue_token(...)`, TÜM giriş yöntemleri için ortak
Token'daki `amr` claim'i girişin nasıl yapıldığını söyler (["pwd"], ["pwd","otp"]). Başka bir
yöntem eklemek (ör. authenticator uygulaması) yalnızca yeni bir kanıtlama metodu ekler.

Token'ın içindeki bilgiler yalnızca beyandır: her istekte (`resolve_context`) kullanıcı
veritabanından okunur; pasife alınmışsa ya da rolü değişmişse token geçerli olsa bile reddedilir.

Önemli tasarım kuralları:
  * Hatalar aynı yanıtla döner (hesap/kod numaralandırma yapılamasın).
  * Yanlış deneme sayısı KALICI olmalıdır. Hata fırlatmak transaction'ı geri alırdı; bu yüzden
    doğrulama önce sonucu hesaplar, transaction'ı kapatır (commit) ve hatayı SONRA fırlatır.
  * E-posta bu katmanda GÖNDERİLMEZ. Servis gönderilecek postayı (`OutgoingMail`) döndürür;
    api katmanı yanıt döndükten sonra arka planda yollar. Böylece SMTP yavaşlığı ve hatası ne
    transaction'ı ne yanıt süresini etkiler.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy.orm import Session

from app.core.clock import utc_now_naive
from app.core.config import Settings
from app.core.context import RequestContext, Role
from app.core.errors import AppError, ErrorCode
from app.core.mail import OutgoingMail, brand_from, build_login_code_mail
from app.core.request_meta import current_client_ip
from app.core.security import (
    MfaChallengeClaims,
    TokenClaims,
    TokenError,
    create_access_token,
    create_mfa_challenge_token,
    decode_access_token,
    decode_mfa_challenge_token,
    generate_otp_code,
    hash_otp_code,
    verify_dummy_password,
    verify_otp_code,
    verify_password,
)
from app.models.user import User
from app.repositories.login_code_repository import LoginCodeRepository
from app.repositories.user_repository import (
    LoginLookupRepository,
    UserRecord,
    UserRepository,
)
from app.schemas.auth import UserOut
from app.services.audit_service import AuditAction, AuditActor, AuditService, detail
from app.services.login_throttle_service import LoginThrottleService

# Giriş başarısızlığında HER durum için aynı mesaj: "e-posta yok", "parola yanlış", "hesap
# pasif" birbirinden ayırt edilemesin (hesap numaralandırma / user enumeration saldırısı).
INVALID_CREDENTIALS_MESSAGE = "E-posta veya parola hatalı."
INVALID_SESSION_MESSAGE = "Oturum geçersiz veya süresi doldu."
# Doğrulama kodu ve bilet hataları da tek mesajda toplanır: kod yanlış mı, süresi mi doldu, yandı
# mı, hesap mı pasifleşti, dışarıdan ayırt edilemez.
INVALID_CODE_MESSAGE = "Doğrulama kodu geçersiz veya süresi doldu."
INVALID_CHALLENGE_MESSAGE = "Giriş oturumu geçersiz veya süresi doldu. Lütfen yeniden giriş yapın."

SECONDS_PER_HOUR = 3600


class AuthMethod(StrEnum):
    """Giriş yöntemi. Token'daki `amr` claim'ine yazılır (RFC 8176)."""

    PASSWORD = "pwd"
    OTP = "otp"  # e-postaya gelen tek kullanımlık kod


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    """Kimliği kanıtlanmış kullanıcı. `issue_token` yalnızca bunu kabul eder."""

    user_id: int
    tenant_id: int
    role: Role
    email: str
    full_name: str
    token_version: int


@dataclass(frozen=True, slots=True)
class IssuedToken:
    access_token: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class LoginResult:
    """Giriş tamamlandı: erişim token'ı verildi."""

    user: AuthenticatedUser
    token: IssuedToken
    expires_in: int  # saniye


@dataclass(frozen=True, slots=True)
class MfaPending:
    """Parola doğru ama ikinci adım (e-posta kodu) gerekli."""

    challenge_token: str
    expires_in: int  # saniye
    masked_email: str
    # Gönderilecek posta. None ise yeni kod üretilmedi (bekleme/saatlik sınır; önceki kod geçerli).
    mail: OutgoingMail | None


@dataclass(frozen=True, slots=True)
class ResendResult:
    sent: bool
    retry_after_seconds: int
    mail: OutgoingMail | None


@dataclass(frozen=True, slots=True)
class _CodeIssue:
    """`_issue_code` sonucu: gönderilecek posta (ya da sınır nedeniyle None) + bekleme."""

    mail: OutgoingMail | None
    retry_after_seconds: int



def mask_email(email: str) -> str:
    """"kisi@gmail.com" -> "k***@gmail.com". Ekranda kodun nereye gittiğini gösterir."""
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}"


def _invalid_credentials() -> AppError:
    return AppError(ErrorCode.UNAUTHORIZED, INVALID_CREDENTIALS_MESSAGE)


def _rate_limited(retry_after_seconds: int) -> AppError:
    # En yakın dakika: saniye yuvarlaması ("15" ile "16" arasında oynamasın).
    minutes = max(1, (retry_after_seconds + 30) // 60)
    return AppError(
        ErrorCode.RATE_LIMITED,
        f"Çok fazla hatalı giriş denemesi. {minutes} dakika sonra tekrar deneyin.",
        retry_after_seconds=retry_after_seconds,
    )


def _invalid_session() -> AppError:
    return AppError(ErrorCode.UNAUTHORIZED, INVALID_SESSION_MESSAGE)


def _invalid_code() -> AppError:
    return AppError(ErrorCode.UNAUTHORIZED, INVALID_CODE_MESSAGE)


def _invalid_challenge() -> AppError:
    return AppError(ErrorCode.UNAUTHORIZED, INVALID_CHALLENGE_MESSAGE)


class AuthService:
    """Giriş, 2 adımlı doğrulama, token verme ve token'dan istek bağlamı üretme."""

    def __init__(self, session: Session, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._audit = AuditService(session)
        self._throttle = LoginThrottleService(session, settings)

    @property
    def _secret(self) -> str:
        return self._settings.jwt_secret.get_secret_value()

    # ------------------------------------------------------------- ADIM 1: parola

    def login_with_password(self, email: str, password: str) -> LoginResult | MfaPending:
        """E-posta + parola. MFA kapalıysa token verir; açıksa e-posta kodu adımına geçirir."""
        # DB collation büyük/küçük harfe duyarsız olsa da e-postayı biz de normalize ederiz.
        normalized = email.strip().lower()
        now = utc_now_naive()
        mail: OutgoingMail | None = None
        failure_reason: str | None = None
        retry_after = 0

        # Transaction'ı (ADR-07) service açar; hata fırlatılırsa otomatik geri alınır. Bu yüzden
        # başarısız denemenin sayacı ve denetim kaydı, hata transaction KAPANDIKTAN sonra
        # fırlatılarak korunur (yoksa geri alınırlardı).
        with self._session.begin():
            keys = self._throttle.keys(normalized, current_client_ip())
            # Kilit kontrolü Argon2'den ÖNCE (ucuz; CPU'yu sömürmeyi de engeller) ve kayıtlı
            # olsun olmasın aynıdır: kilit davranışı hesabın varlığını sızdırmaz.
            retry_after = self._throttle.retry_after_seconds(keys, now)
            if retry_after:
                failure_reason = "locked"
            else:
                record = LoginLookupRepository(self._session).get_by_email(normalized)
                if record is None:
                    # Kullanıcı yoksa da Argon2 çalıştır: yanıt süresi "var ama parola yanlış"
                    # durumuyla aynı olsun, süre farkından e-posta kayıtlı mı anlaşılmasın.
                    verify_dummy_password(password)
                    self._throttle.record_failure(keys, now)
                    failure_reason = "unknown"
                else:
                    # Önce parolayı doğrula, SONRA pasiflik kontrolü: süre davranışı aynı kalır.
                    password_ok = verify_password(password, record.user.password_hash)
                    usable = self._is_usable(record)
                    if not password_ok or not usable:
                        failure_reason = "wrong_password" if not password_ok else "inactive"
                        locked_now = self._throttle.record_failure(keys, now)
                        actor = AuditActor.of_user(record.user)
                        self._audit.record(
                            tenant_id=record.user.tenant_id,
                            actor=actor,
                            action=AuditAction.LOGIN_FAILED,
                            entity_type="session",
                            entity_id=record.user.id,
                            changes=detail(reason=failure_reason),
                        )
                        if locked_now:
                            self._audit.record(
                                tenant_id=record.user.tenant_id,
                                actor=actor,
                                action=AuditAction.LOGIN_LOCKED,
                                entity_type="session",
                                entity_id=record.user.id,
                                changes=detail(minutes=self._settings.login_lock_minutes),
                            )
                    else:
                        self._throttle.record_success(keys)
                        user = self._to_authenticated(record)
                        if self._settings.mfa_enabled:
                            mail = self._issue_code(record.user, now).mail
                        else:
                            UserRepository(self._session, user.tenant_id).touch_last_login(
                                user.user_id, now
                            )
                            self._audit.record(
                                tenant_id=user.tenant_id,
                                actor=AuditActor.of_user(record.user),
                                action=AuditAction.LOGIN_SUCCEEDED,
                                entity_type="session",
                                entity_id=user.user_id,
                                changes=detail(mfa=False),
                            )
        if failure_reason == "locked":
            raise _rate_limited(retry_after)
        if failure_reason is not None:
            raise _invalid_credentials()

        if not self._settings.mfa_enabled:
            return self._complete_login(user, (AuthMethod.PASSWORD.value,))

        ttl_minutes = self._settings.mfa_code_ttl_minutes
        challenge_token, _ = create_mfa_challenge_token(
            user_id=user.user_id,
            tenant_id=user.tenant_id,
            secret=self._secret,
            expires_minutes=ttl_minutes,
        )
        return MfaPending(
            challenge_token=challenge_token,
            expires_in=ttl_minutes * 60,
            masked_email=mask_email(user.email),
            mail=mail,
        )

    # ------------------------------------------------------------- ADIM 2: e-posta kodu

    def verify_mfa(self, challenge_token: str, code: str) -> LoginResult:
        """Doğrulama bileti + e-posta kodu. Doğruysa erişim token'ı verir; değilse 401."""
        claims = self._decode_challenge(challenge_token)
        now = utc_now_naive()
        authenticated: AuthenticatedUser | None = None

        with self._session.begin():
            record = UserRepository(self._session, claims.tenant_id).get_with_tenant_status(
                claims.user_id
            )
            if record is not None and self._is_usable(record):
                codes = LoginCodeRepository(self._session, claims.tenant_id)
                # Kilitli okuma: aynı kullanıcının paralel denemeleri sıraya girer, sayaç aşılamaz.
                active = codes.get_active_for_update(claims.user_id)
                if active is not None and active.expires_at <= now:
                    codes.consume(active, now)  # süresi dolmuş kodu kapat
                elif active is not None:
                    if verify_otp_code(
                        code,
                        user_id=claims.user_id,
                        secret=self._secret,
                        expected_hash=active.code_hash,
                    ):
                        codes.consume(active, now)  # tek kullanımlık
                        UserRepository(self._session, claims.tenant_id).touch_last_login(
                            claims.user_id, now
                        )
                        authenticated = self._to_authenticated(record)
                    else:
                        codes.register_failed_attempt(
                            active, self._settings.mfa_max_attempts, now
                        )
            if record is not None and self._is_usable(record):
                self._audit.record(
                    tenant_id=claims.tenant_id,
                    actor=AuditActor.of_user(record.user),
                    action=(
                        AuditAction.LOGIN_SUCCEEDED
                        if authenticated is not None
                        else AuditAction.MFA_FAILED
                    ),
                    entity_type="session",
                    entity_id=claims.user_id,
                    changes=detail(mfa=True) if authenticated is not None else None,
                )
        # Transaction burada KAPANDI (commit): yanlış deneme sayacı kalıcı. Hata ancak şimdi.
        if authenticated is None:
            raise _invalid_code()
        return self._complete_login(
            authenticated, (AuthMethod.PASSWORD.value, AuthMethod.OTP.value)
        )

    def resend_mfa(self, challenge_token: str) -> ResendResult:
        """Kod gelmediyse yenisini üretir. Bekleme süresi ya da saatlik sınır varsa üretmez."""
        claims = self._decode_challenge(challenge_token)
        now = utc_now_naive()
        with self._session.begin():
            record = UserRepository(self._session, claims.tenant_id).get_with_tenant_status(
                claims.user_id
            )
            if record is None or not self._is_usable(record):
                raise _invalid_challenge()
            issue = self._issue_code(record.user, now)
        return ResendResult(
            sent=issue.mail is not None,
            retry_after_seconds=issue.retry_after_seconds,
            mail=issue.mail,
        )

    # ------------------------------------------------------------- token verme (ortak)

    def issue_token(
        self,
        user: AuthenticatedUser,
        methods: tuple[str, ...],
        *,
        session_started_at: datetime | None = None,
    ) -> IssuedToken:
        """Kimliği kanıtlanmış kullanıcı için JWT üretir. TÜM giriş yöntemleri bunu kullanır.

        `session_started_at` yalnız yenilemede verilir (ilk girişin anı); yeni girişte boştur.
        """
        access_token, expires_at = create_access_token(
            user_id=user.user_id,
            tenant_id=user.tenant_id,
            role=user.role,
            amr=methods,
            token_version=user.token_version,
            secret=self._secret,
            expires_minutes=self._settings.jwt_expire_minutes,
            session_started_at=session_started_at,
            session_max_minutes=self._settings.session_max_hours * 60,
        )
        return IssuedToken(access_token=access_token, expires_at=expires_at)

    def _complete_login(
        self,
        user: AuthenticatedUser,
        methods: tuple[str, ...],
        *,
        session_started_at: datetime | None = None,
    ) -> LoginResult:
        token = self.issue_token(user, methods, session_started_at=session_started_at)
        expires_in = int((token.expires_at - datetime.now(UTC)).total_seconds())
        return LoginResult(user=user, token=token, expires_in=max(expires_in, 0))

    # ------------------------------------------------------------- oturum: yenileme ve çıkış

    def refresh(self, token: str) -> LoginResult:
        """Geçerli bir erişim token'ını yenisiyle değiştirir (sessiz yenileme).

        Yeni token aynı giriş anını (`sat`) ve aynı giriş yöntemlerini (`amr`) taşır; ömrü
        `JWT_EXPIRE_MINUTES` kadardır ama girişin mutlak üst sınırını aşamaz. Üst sınır dolmuşsa
        ya da token artık geçersizse (çıkış, parola/rol değişimi) aynı 401 döner.
        """
        claims, record = self._verify_session(token)
        session_ends_at = claims.session_started_at + timedelta(
            hours=self._settings.session_max_hours
        )
        if session_ends_at <= datetime.now(UTC):
            raise _invalid_session()
        return self._complete_login(
            self._to_authenticated(record),
            claims.amr,
            session_started_at=claims.session_started_at,
        )

    def logout(self, ctx: RequestContext) -> None:
        """Kullanıcının TÜM açık oturumlarını düşürür (kart sürümü +1) ve iz bırakır."""
        with self._session.begin():
            UserRepository(self._session, ctx.tenant_id).revoke_sessions(ctx.user_id)
            self._audit.record(
                tenant_id=ctx.tenant_id,
                actor=AuditActor.of(ctx),
                action=AuditAction.LOGOUT,
                entity_type="session",
                entity_id=ctx.user_id,
            )

    # ------------------------------------------------------------- her istekte doğrulama

    def resolve_context(self, token: str) -> RequestContext:
        """Token'ı doğrular ve kullanıcıyı veritabanıyla teyit edip istek bağlamını üretir.

        Reddedilen her durumda aynı 401 döner (ayrıntı istemciye verilmez):
        imza/süre hatası, kullanıcı yok, başka şirkete ait, pasif kullanıcı/şirket, rol değişmiş,
        kart sürümü değişmiş (çıkış, parola/rol/aktiflik değişimi), MFA açıkken e-posta kodu
        adımı geçilmemiş token.
        """
        _, record = self._verify_session(token)
        return RequestContext(
            user_id=record.user.id,
            tenant_id=record.user.tenant_id,
            role=Role(record.user.role),
            email=record.user.email,
            full_name=record.user.full_name,
        )

    def _verify_session(self, token: str) -> tuple[TokenClaims, UserRecord]:
        """Token'ı çözer ve veritabanıyla teyit eder. Her istek ve yenileme BURADAN geçer."""
        try:
            claims = decode_access_token(token, secret=self._secret)
        except TokenError as exc:
            raise _invalid_session() from exc

        # MFA sonradan açıldıysa, yalnızca parolayla alınmış eski token'lar da düşer.
        if self._settings.mfa_enabled and AuthMethod.OTP.value not in claims.amr:
            raise _invalid_session()

        with self._session.begin():
            # Tenant'a kilitli sorgu: token'daki tid ile eşleşmeyen kullanıcı hiç bulunmaz.
            record = UserRepository(self._session, claims.tenant_id).get_with_tenant_status(
                claims.user_id
            )
            if record is None or not self._is_usable(record):
                raise _invalid_session()
            if record.user.role != claims.role.value:
                raise _invalid_session()
            if record.user.token_version != claims.token_version:
                raise _invalid_session()
            return claims, record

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

    def _decode_challenge(self, challenge_token: str) -> MfaChallengeClaims:
        try:
            return decode_mfa_challenge_token(challenge_token, secret=self._secret)
        except TokenError as exc:
            raise _invalid_challenge() from exc

    def _issue_code(self, user: User, now: datetime) -> _CodeIssue:
        """Kullanıcı için yeni kod üretir ve kaydeder; sınırlar varsa üretmez.

        Sınırlar (DB tabanlı): iki kod arasında bekleme süresi ve saatte en fazla N kod. Sınır
        nedeniyle kod üretilmezse ÖNCEKİ aktif kod geçerli kalır (kullanıcı eski mailini kullanır).
        Çağıran, açık bir transaction içinde olmalıdır.
        """
        settings = self._settings
        codes = LoginCodeRepository(self._session, user.tenant_id)

        latest = codes.latest_created_at(user.id)
        if latest is not None:
            waited = (now - latest).total_seconds()
            if waited < settings.mfa_resend_cooldown_seconds:
                remaining = settings.mfa_resend_cooldown_seconds - waited
                return _CodeIssue(mail=None, retry_after_seconds=int(remaining) + 1)

        recent = codes.created_since(user.id, now - timedelta(seconds=SECONDS_PER_HOUR))
        if len(recent) >= settings.mfa_max_codes_per_hour:
            # En eski kod saatlik pencereden çıkınca yeniden izin verilir.
            reopens_in = SECONDS_PER_HOUR - (now - recent[0]).total_seconds()
            return _CodeIssue(mail=None, retry_after_seconds=int(reopens_in) + 1)

        code = generate_otp_code()
        codes.invalidate_active(user.id, now)
        codes.create(
            user.id,
            hash_otp_code(code, user_id=user.id, secret=self._secret),
            now,
            now + timedelta(minutes=settings.mfa_code_ttl_minutes),
        )
        mail = build_login_code_mail(
            to=user.email,
            code=code,
            ttl_minutes=settings.mfa_code_ttl_minutes,
            brand=brand_from(settings),
        )
        return _CodeIssue(mail=mail, retry_after_seconds=settings.mfa_resend_cooldown_seconds)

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
            token_version=record.user.token_version,
        )
