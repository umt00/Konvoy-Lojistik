"""Kullanıcı yönetimi: davet, parola belirleme, parola sıfırlama (iş kuralları burada).

Temel fikir: YÖNETİCİ HİÇBİR ZAMAN BAŞKASININ PAROLASINI BİLMEZ. Yönetici e-posta + rol girer;
kişiye
tek kullanımlık bir bağlantı gider; kişi KENDİ parolasını belirler. Parola sıfırlama aynı
mekanizmayı
kullanır. Giriş sonrası 2 adımlı doğrulama (e-posta kodu) AuthService'te aynen sürer.

Güvenlik kuralları:
  * Bağlantı anahtarı 256 bit rastgele, tek kullanımlık, kısa ömürlü; veritabanında yalnızca HMAC
  özeti.
  * "Parolamı unuttum" HER ZAMAN aynı yanıtı verir (hesap var mı yok mu belli olmaz).
  * Yanlış/süresi dolmuş/kullanılmış bağlantıların hepsi aynı hatayı verir.
  * Davet edilen e-posta kullanılıyorsa (aynı ya da başka şirkette) AYNI genel hata döner.
  * Parola kuralı (core/password_policy.py) bağlantıyı TÜKETMEDEN önce denetlenir: kullanıcı tekrar
  dener.
  * E-posta bu katmanda GÖNDERİLMEZ; servis gönderilecek postayı döndürür (api katmanı yanıttan
  sonra yollar).
  * Pasifleştirme: kendini ve şirketin SON yöneticisini kapatamaz; bekleyen bağlantılar iptal olur.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import utc_now_naive
from app.core.config import Settings
from app.core.context import RequestContext, Role
from app.core.envelope import ErrorDetail
from app.core.errors import AppError, ErrorCode
from app.core.mail import OutgoingMail, brand_from, build_invite_mail, build_reset_mail
from app.core.password_policy import check_password_policy
from app.core.permissions import Permission, permissions_of
from app.core.security import generate_account_token, hash_account_token, hash_password
from app.models.account_token import PURPOSE_INVITE, PURPOSE_PASSWORD_RESET, AccountToken
from app.models.user import User
from app.repositories.account_token_repository import (
    AccountTokenLookupRepository,
    AccountTokenRepository,
)
from app.repositories.login_code_repository import LoginCodeRepository
from app.repositories.user_repository import LoginLookupRepository, UserRepository
from app.schemas.users import UserSummary
from app.services.audit_service import (
    AuditAction,
    AuditActor,
    AuditService,
    created,
    diff,
)
from app.services.login_throttle_service import LoginThrottleService

SECONDS_PER_HOUR = 3600
EMAIL_UNAVAILABLE_MESSAGE = "Bu e-posta adresi kullanılamıyor."
INVALID_LINK_MESSAGE = (
    "Bağlantı geçersiz, kullanılmış ya da süresi dolmuş. Yeni bir bağlantı isteyin."
)
NO_PENDING_INVITE_MESSAGE = "Bu kullanıcı için bekleyen bir davet yok."
FORBIDDEN_MESSAGE = "Bu işlem için yetkiniz yok."


@dataclass(frozen=True, slots=True)
class InviteOutcome:
    """Davet gönderme/yenileme sonucu. `mail` None ise sınır nedeniyle yeni davet üretilmedi."""

    user: UserSummary
    mail: OutgoingMail | None
    retry_after_seconds: int


@dataclass(frozen=True, slots=True)
class _TokenIssue:
    token: str | None  # None: bekleme/saatlik sınır nedeniyle üretilmedi
    retry_after_seconds: int


def _email_unavailable() -> AppError:
    detail = ErrorDetail(field="email", rule="unavailable")
    return AppError(ErrorCode.VALIDATION_ERROR, EMAIL_UNAVAILABLE_MESSAGE, [detail])


def _invalid_link() -> AppError:
    detail = ErrorDetail(field="token", rule="invalid_link")
    return AppError(ErrorCode.VALIDATION_ERROR, INVALID_LINK_MESSAGE, [detail])


def _not_found() -> AppError:
    return AppError(ErrorCode.NOT_FOUND, "Kullanıcı bulunamadı.")


class UserService:
    """Davet, kullanıcı listesi/durumu, parola belirleme ve sıfırlama."""

    def __init__(self, session: Session, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._audit = AuditService(session)
        self._throttle = LoginThrottleService(session, settings)

    @property
    def _secret(self) -> str:
        return self._settings.jwt_secret.get_secret_value()

    # ------------------------------------------------------------- yönetici işlemleri

    def invite_user(
        self, ctx: RequestContext, *, email: str, full_name: str, role: Role
    ) -> InviteOutcome:
        """Şirkete yeni çalışan ekler (pasif) ve davet e-postasını hazırlar."""
        self._require_manage(ctx)
        now = utc_now_naive()
        with self._session.begin():
            user, mail = self.create_invitation(
                tenant_id=ctx.tenant_id,
                email=email,
                full_name=full_name,
                role=role,
                created_by=ctx.user_id,
                now=now,
                actor=AuditActor.of(ctx),
            )
            summary = self._summary(user, pending_invite=True)
        return InviteOutcome(summary, mail, self._settings.account_token_cooldown_seconds)

    def create_invitation(
        self,
        *,
        tenant_id: int,
        email: str,
        full_name: str,
        role: Role,
        created_by: int | None,
        now: datetime,
        actor: AuditActor | None = None,
    ) -> tuple[User, OutgoingMail]:
        """Pasif kullanıcıyı ve davet anahtarını yazar. AÇIK BİR TRANSACTION içinde çağrılmalıdır.

        Hem yönetici akışı hem de komut satırı aracı (scripts/create_admin.py) bunu kullanır.
        `actor` boşsa (komut satırı) denetim kaydında aktör "sistem" olarak görünür.
        """
        normalized = email.strip().lower()
        if LoginLookupRepository(self._session).get_by_email(normalized) is not None:
            raise _email_unavailable()
        users = UserRepository(self._session, tenant_id)
        self._ensure_capacity(users, role=role, new_seat=True)
        try:
            user = users.create(
                email=normalized,
                full_name=full_name.strip(),
                role=role.value,
                # Kullanılamaz rastgele parola: kişi kendi parolasını belirleyene kadar kimse
                # giremez.
                password_hash=hash_password(secrets.token_urlsafe(32)),
                is_active=False,
                created_by=created_by,
            )
        except IntegrityError as exc:  # iki yönetici aynı anda aynı e-postayı davet etti
            raise _email_unavailable() from exc
        issue = self._issue_token(user, PURPOSE_INVITE, now, created_by, enforce_limits=False)
        assert issue.token is not None  # sınırsız üretimde her zaman vardır
        self._audit.record(
            tenant_id=tenant_id,
            actor=actor,
            action=AuditAction.USER_INVITED,
            entity_type="user",
            entity_id=user.id,
            changes=created({"email": user.email, "full_name": user.full_name, "role": user.role}),
        )
        return user, self._invite_mail(user, issue.token)

    def list_users(self, ctx: RequestContext) -> list[UserSummary]:
        """Yöneticinin KENDİ şirketindeki kullanıcılar (başka şirket asla görünmez)."""
        self._require_manage(ctx)
        with self._session.begin():
            rows = UserRepository(self._session, ctx.tenant_id).list_with_pending_invite()
            return [self._summary(user, pending) for user, pending in rows]

    def resend_invite(self, ctx: RequestContext, user_id: int) -> InviteOutcome:
        """Davet bekleyen kullanıcıya yeni bağlantı gönderir (eski bağlantı geçersiz olur)."""
        self._require_manage(ctx)
        now = utc_now_naive()
        with self._session.begin():
            users = UserRepository(self._session, ctx.tenant_id)
            user = users.get(user_id)
            if user is None:
                raise _not_found()
            if user.is_active or not users.has_pending_invite(user.id):
                raise AppError(ErrorCode.INVALID_STATE_TRANSITION, NO_PENDING_INVITE_MESSAGE)
            issue = self._issue_token(user, PURPOSE_INVITE, now, ctx.user_id, enforce_limits=True)
            mail = self._invite_mail(user, issue.token) if issue.token else None
            if issue.token is not None:
                self._audit.record(
                    tenant_id=ctx.tenant_id,
                    actor=AuditActor.of(ctx),
                    action=AuditAction.USER_INVITE_RESENT,
                    entity_type="user",
                    entity_id=user.id,
                )
            summary = self._summary(user, pending_invite=True)
        return InviteOutcome(summary, mail, issue.retry_after_seconds)

    def set_user_active(self, ctx: RequestContext, user_id: int, active: bool) -> UserSummary:
        """Kullanıcıyı etkinleştirir ya da pasifleştirir (silmek yok: kayıtlar saklanır)."""
        self._require_manage(ctx)
        now = utc_now_naive()
        with self._session.begin():
            users = UserRepository(self._session, ctx.tenant_id)
            user = users.get(user_id)
            if user is None:
                raise _not_found()
            was_active = user.is_active
            had_invite = users.has_pending_invite(user.id)
            changes: dict[str, dict[str, object]] | None = None
            if active and not user.is_active:
                self._activate(users, user)  # koltuk sınırını da denetler
                action = AuditAction.USER_ACTIVATED
                changes = diff({"is_active": was_active}, {"is_active": user.is_active})
            elif not active and user.is_active:
                self._deactivate(ctx, users, user, now)
                action = AuditAction.USER_DEACTIVATED
                changes = diff({"is_active": was_active}, {"is_active": user.is_active})
            elif not active:
                # Zaten pasif (ör. davet bekliyor): "pasifleştir" bekleyen daveti İPTAL eder.
                self._revoke_pending(ctx.tenant_id, user.id, now)
                action = AuditAction.USER_DEACTIVATED
                changes = diff({"pending_invite": had_invite}, {"pending_invite": False})
            else:
                action = None  # zaten istenen durumda: değişiklik yok, kayıt yok
            if action is not None and changes:
                self._audit.record(
                    tenant_id=ctx.tenant_id,
                    actor=AuditActor.of(ctx),
                    action=action,
                    entity_type="user",
                    entity_id=user.id,
                    changes=changes,
                )
            return self._summary(user, users.has_pending_invite(user.id))

    def change_user_role(self, ctx: RequestContext, user_id: int, role: Role) -> UserSummary:
        """Kullanıcının rolünü değiştirir. Eski token'lar rol uyuşmazlığıyla 401 alır."""
        self._require_manage(ctx)
        with self._session.begin():
            users = UserRepository(self._session, ctx.tenant_id)
            user = users.get(user_id)
            if user is None:
                raise _not_found()
            if user.id == ctx.user_id:
                raise AppError(
                    ErrorCode.INVALID_STATE_TRANSITION, "Kendi rolünüzü değiştiremezsiniz."
                )
            if user.role != role.value:
                demoting_admin = user.role == Role.ADMIN.value and user.is_active
                if demoting_admin and users.count_active_admins(exclude_user_id=user.id) == 0:
                    raise AppError(
                        ErrorCode.INVALID_STATE_TRANSITION,
                        "Şirketin son yöneticisinin rolü düşürülemez. "
                        "Önce başka bir yönetici ekleyin.",
                    )
                if role is Role.ADMIN and (user.is_active or users.has_pending_invite(user.id)):
                    # Kişi zaten koltukta (admin değil, sayıma girmiyor): yönetici olarak sığar mı?
                    self._ensure_capacity(users, role=role, new_seat=False)
                old_role = user.role
                users.set_role(user, role.value)
                self._audit.record(
                    tenant_id=ctx.tenant_id,
                    actor=AuditActor.of(ctx),
                    action=AuditAction.USER_ROLE_CHANGED,
                    entity_type="user",
                    entity_id=user.id,
                    changes=diff({"role": old_role}, {"role": user.role}),
                )
            return self._summary(user, users.has_pending_invite(user.id))

    # ------------------------------------------------------------- herkese açık: davet kabulü

    def accept_invite(self, token: str, password: str) -> None:
        """Davet bağlantısıyla gelen kişi KENDİ parolasını belirler ve hesabı etkinleşir."""
        now = utc_now_naive()
        with self._session.begin():
            row = self._load_link(token, PURPOSE_INVITE, now)
            users = UserRepository(self._session, row.tenant_id)
            record = users.get_with_tenant_status(row.user_id)
            if record is None or record.user.is_active or not record.tenant_active:
                raise _invalid_link()
            self._check_password(password, record.user.email)
            users.set_password(record.user, hash_password(password))
            users.set_active(record.user, True)
            AccountTokenLookupRepository(self._session).consume(row, now)
            self._audit.record(
                tenant_id=row.tenant_id,
                actor=AuditActor.of_user(record.user),
                action=AuditAction.INVITE_ACCEPTED,
                entity_type="user",
                entity_id=record.user.id,
                changes=diff({"is_active": False}, {"is_active": True}),
            )

    # ------------------------------------------------------------- herkese açık: parola sıfırlama

    def request_password_reset(self, email: str) -> OutgoingMail | None:
        """Sıfırlama bağlantısı hazırlar. Hesap yoksa/pasifse/sınır doluysa None döner.

        Çağıran yanıt olarak HER ZAMAN aynı mesajı verir; hesabın var olup olmadığı sızmaz.
        """
        now = utc_now_naive()
        with self._session.begin():
            record = LoginLookupRepository(self._session).get_by_email(email.strip().lower())
            if record is None or not (record.user.is_active and record.tenant_active):
                return None
            issue = self._issue_token(
                record.user, PURPOSE_PASSWORD_RESET, now, None, enforce_limits=True
            )
            if issue.token is None:
                return None
            self._audit.record(
                tenant_id=record.user.tenant_id,
                actor=AuditActor.of_user(record.user),
                action=AuditAction.PASSWORD_RESET_REQUESTED,
                entity_type="user",
                entity_id=record.user.id,
            )
            return build_reset_mail(
                to=record.user.email,
                link=self._link("reset", issue.token),
                ttl_minutes=self._settings.reset_ttl_minutes,
                brand=brand_from(self._settings),
            )

    def reset_password(self, token: str, password: str) -> None:
        """Sıfırlama bağlantısıyla yeni parola belirler; bekleyen bağlantı ve kodlar iptal olur."""
        now = utc_now_naive()
        with self._session.begin():
            row = self._load_link(token, PURPOSE_PASSWORD_RESET, now)
            users = UserRepository(self._session, row.tenant_id)
            record = users.get_with_tenant_status(row.user_id)
            if record is None or not record.user.is_active or not record.tenant_active:
                raise _invalid_link()
            self._check_password(password, record.user.email)
            users.set_password(record.user, hash_password(password))
            AccountTokenLookupRepository(self._session).consume(row, now)
            self._audit.record(
                tenant_id=row.tenant_id,
                actor=AuditActor.of_user(record.user),
                action=AuditAction.PASSWORD_RESET_COMPLETED,
                entity_type="user",
                entity_id=record.user.id,
            )
            # Posta kutusunu kanıtladı: deneme sınırı kilidi (varsa) kalkar.
            self._throttle.clear_email(record.user.email)
            # Eski parolayla başlamış bir girişin bekleyen kodu da geçersiz olsun.
            self._revoke_pending(row.tenant_id, record.user.id, now)

    # ------------------------------------------------------------- yardımcılar

    @staticmethod
    def _require_manage(ctx: RequestContext) -> None:
        """Savunma derinliği: uç nokta zaten yetkiyi denetler, servis de ikinci kez denetler."""
        if Permission.USER_MANAGE not in permissions_of(ctx.role):
            raise AppError(ErrorCode.FORBIDDEN, FORBIDDEN_MESSAGE)

    def _load_link(self, token: str, purpose: str, now: datetime) -> AccountToken:
        """Bağlantı anahtarını kilitleyerek bulur; geçersizse HEPSİ için aynı hatayı verir."""
        digest = hash_account_token(token, secret=self._secret)
        row = AccountTokenLookupRepository(self._session).get_by_hash_for_update(digest)
        if (
            row is None
            or row.purpose != purpose
            or row.consumed_at is not None
            or row.expires_at <= now
        ):
            raise _invalid_link()
        return row

    @staticmethod
    def _check_password(password: str, email: str) -> None:
        problem = check_password_policy(password, email=email)
        if problem:
            detail = ErrorDetail(field="password", rule="password_policy")
            raise AppError(ErrorCode.VALIDATION_ERROR, problem, [detail])

    def _issue_token(
        self,
        user: User,
        purpose: str,
        now: datetime,
        created_by: int | None,
        *,
        enforce_limits: bool,
    ) -> _TokenIssue:
        """Yeni anahtar üretir ve kaydeder; sınır varsa üretmez (e-posta yağdırma koruması)."""
        settings = self._settings
        tokens = AccountTokenRepository(self._session, user.tenant_id)
        if enforce_limits:
            latest = tokens.latest_created_at(user.id, purpose)
            if latest is not None:
                waited = (now - latest).total_seconds()
                if waited < settings.account_token_cooldown_seconds:
                    remaining = settings.account_token_cooldown_seconds - waited
                    return _TokenIssue(None, int(remaining) + 1)
            since = now - timedelta(seconds=SECONDS_PER_HOUR)
            recent = tokens.created_since(user.id, purpose, since)
            if len(recent) >= settings.account_token_max_per_hour:
                reopens_in = SECONDS_PER_HOUR - (now - recent[0]).total_seconds()
                return _TokenIssue(None, int(reopens_in) + 1)

        ttl = (
            timedelta(hours=settings.invite_ttl_hours)
            if purpose == PURPOSE_INVITE
            else timedelta(minutes=settings.reset_ttl_minutes)
        )
        token = generate_account_token()
        tokens.invalidate_active(user.id, [purpose], now)
        tokens.create(
            user_id=user.id,
            purpose=purpose,
            token_hash=hash_account_token(token, secret=self._secret),
            now=now,
            expires_at=now + ttl,
            created_by=created_by,
        )
        return _TokenIssue(token, settings.account_token_cooldown_seconds)

    def _link(self, kind: str, token: str) -> str:
        # Anahtar # ile başlayan PARÇADA: tarayıcı bunu sunucuya göndermez (günlüklere/Referer'a
        # düşmez).
        return f"{self._settings.app_public_url}/#{kind}={token}"

    def _invite_mail(self, user: User, token: str | None) -> OutgoingMail:
        assert token is not None
        return build_invite_mail(
            to=user.email,
            full_name=user.full_name,
            link=self._link("invite", token),
            ttl_hours=self._settings.invite_ttl_hours,
            brand=brand_from(self._settings),
        )

    def _activate(self, users: UserRepository, user: User) -> None:
        if users.has_pending_invite(user.id):
            raise AppError(
                ErrorCode.INVALID_STATE_TRANSITION,
                "Davet bekleyen kullanıcı etkinleştirilemez; kişi parolasını belirlemeli. "
                "Gerekirse daveti yeniden gönderin.",
            )
        self._ensure_capacity(users, role=Role(user.role), new_seat=True)
        users.set_active(user, True)

    def _ensure_capacity(
        self,
        users: UserRepository,
        *,
        role: Role,
        new_seat: bool,
    ) -> None:
        """Paket sınırı (015). Şirket satırı kilitlenir, sonra koltuklar sayılır.

        `new_seat=True`: kişi YENİ bir koltuk tutacak (davet / yeniden etkinleştirme); toplam
        sınır da denetlenir. `False`: kişi zaten koltukta (rol değişimi); yalnızca yönetici sınırı.
        """
        max_users, max_admins = users.lock_limits()
        if new_seat and max_users is not None and users.count_seats() >= max_users:
            raise AppError(
                ErrorCode.USER_LIMIT_REACHED,
                f"Paketinizdeki kullanıcı sınırına ulaşıldı ({max_users}). "
                "Yeni kullanıcı için bir kullanıcıyı pasifleştirin ya da paketinizi yükseltmek "
                "için bizimle iletişime geçin.",
            )
        over_admins = (
            role is Role.ADMIN
            and max_admins is not None
            and users.count_admin_seats() >= max_admins
        )
        if over_admins:
            raise AppError(
                ErrorCode.ADMIN_LIMIT_REACHED,
                f"Paketinizdeki yönetici sınırına ulaşıldı ({max_admins}). "
                "Başka bir rol seçin ya da paketinizi yükseltmek için bizimle iletişime geçin.",
            )

    def _deactivate(
        self, ctx: RequestContext, users: UserRepository, user: User, now: datetime
    ) -> None:
        if user.id == ctx.user_id:
            raise AppError(
                ErrorCode.INVALID_STATE_TRANSITION, "Kendi hesabınızı pasifleştiremezsiniz."
            )
        other_admins = users.count_active_admins(exclude_user_id=user.id)
        if user.role == Role.ADMIN.value and other_admins == 0:
            raise AppError(
                ErrorCode.INVALID_STATE_TRANSITION,
                "Şirketin son yöneticisi pasifleştirilemez. Önce başka bir yönetici ekleyin.",
            )
        users.set_active(user, False)
        self._revoke_pending(ctx.tenant_id, user.id, now)

    def _revoke_pending(self, tenant_id: int, user_id: int, now: datetime) -> None:
        """Bekleyen davet/sıfırlama bağlantılarını ve giriş kodunu iptal eder."""
        AccountTokenRepository(self._session, tenant_id).invalidate_active(
            user_id, [PURPOSE_INVITE, PURPOSE_PASSWORD_RESET], now
        )
        LoginCodeRepository(self._session, tenant_id).invalidate_active(user_id, now)

    @staticmethod
    def _summary(user: User, pending_invite: bool) -> UserSummary:
        status: Literal["active", "invited", "inactive"]
        if user.is_active:
            status = "active"
        elif pending_invite:
            status = "invited"
        else:
            status = "inactive"
        return UserSummary(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=Role(user.role),
            status=status,
        )
