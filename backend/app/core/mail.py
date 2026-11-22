"""E-posta gönderimi (2 adımlı doğrulama kodları için).

Tasarım:
  * `EmailSender` bir ARAYÜZDÜR (Protocol). Uygulama yalnızca bunu bilir; gerçek gönderici
    (SMTP) ya da test için sahte gönderici ona takılır. Sağlayıcı değişirse (Gmail -> başka bir
    e-posta hizmeti) yalnızca `.env` ayarı değişir, kod değişmez.
  * Gönderim, yanıt döndükten SONRA arka planda yapılır (api katmanında `BackgroundTasks`).
    Böylece yavaş bir SMTP sunucusu giriş yanıtını yavaşlatmaz ve "e-posta gönderildi mi?"
    süre farkından anlaşılamaz.
  * Gönderim hatası kullanıcıya iletilemez (yanıt çoktan gitti); yalnızca sunucu log'una
    HATA TÜRÜ yazılır. Kod, şifre, alıcı adresi log'a yazılmaz. Kullanıcı "yeniden gönder"
    ile tekrar dener.

Gmail için: `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_SECURITY=starttls`,
`SMTP_USERNAME=<gmail adresi>`, `SMTP_PASSWORD=<16 haneli UYGULAMA ŞİFRESİ>` (normal Gmail
şifresi çalışmaz; ayrıntı: backend/README.md).
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr
from typing import TYPE_CHECKING, Literal, Protocol

from app.core.mail_templates import DEFAULT_BRAND, Brand, MailContent, render_html, render_text

if TYPE_CHECKING:
    from app.core.config import Settings

logger = logging.getLogger("app.mail")

SmtpSecurity = Literal["starttls", "ssl", "none"]
# Yanıt süresini bloklamamak ve takılı bir sunucuda sonsuza beklememek için.
SMTP_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True, slots=True)
class OutgoingMail:
    """Gönderilecek bir e-posta. Gövde kod içerdiğinden `repr`/log çıktısında görünmez."""

    to: str
    subject: str
    body: str = field(repr=False)  # düz metin (her zaman var)
    html: str | None = field(default=None, repr=False)  # varsa multipart/alternative gider


class EmailSender(Protocol):
    """E-posta gönderen her şeyin sağlaması gereken tek metot."""

    def send(self, mail: OutgoingMail) -> None: ...


class SmtpEmailSender:
    """Standart SMTP ile gönderir (Gmail, Mailpit, kurumsal SMTP...)."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        security: SmtpSecurity,
        username: str,
        password: str,
        mail_from: str,
        from_name: str = "",
        reply_to: str = "",
        timeout: float = SMTP_TIMEOUT_SECONDS,
    ) -> None:
        self._host = host
        self._port = port
        self._security = security
        self._username = username
        self._password = password
        self._mail_from = mail_from
        self._from_name = from_name
        self._reply_to = reply_to
        self._timeout = timeout

    def send(self, mail: OutgoingMail) -> None:
        message = EmailMessage()
        # Görünen ad: "Konvoy <hesap@gmail.com>". Ad boşsa yalnızca adres (eski davranış).
        message["From"] = (
            formataddr((self._from_name, self._mail_from)) if self._from_name else self._mail_from
        )
        message["To"] = mail.to
        message["Subject"] = mail.subject
        if self._reply_to:
            message["Reply-To"] = self._reply_to
        # Otomatik yanıtların (tatil mesajı vb.) bu sistem postalarına cevap vermesini engeller.
        message["Auto-Submitted"] = "auto-generated"
        message["X-Auto-Response-Suppress"] = "All"
        message.set_content(mail.body)
        if mail.html is not None:
            message.add_alternative(mail.html, subtype="html")

        # create_default_context: sunucu sertifikasını ve alan adını DOĞRULAR (varsayılan güvenli).
        context = ssl.create_default_context()
        if self._security == "ssl":
            with smtplib.SMTP_SSL(
                self._host, self._port, timeout=self._timeout, context=context
            ) as server:
                self._login_and_send(server, message)
            return
        with smtplib.SMTP(self._host, self._port, timeout=self._timeout) as server:
            if self._security == "starttls":
                server.starttls(context=context)
            self._login_and_send(server, message)

    def _login_and_send(self, server: smtplib.SMTP, message: EmailMessage) -> None:
        if self._username:
            self._authenticate(server)
        server.send_message(message)

    def _authenticate(self, server: smtplib.SMTP) -> None:
        """TEK bir yöntemle giriş yapar (PLAIN, yoksa LOGIN).

        Neden `server.login()` değil? `login()` ilk yöntem reddedilince (yanlış şifre) bir sonrakini
        dener. Gmail ilk reddin ardından bağlantıyı kapattığı için gerçek hata ("535 şifre
        kabul edilmedi") gizlenir ve yerine "bağlantı beklenmedik biçimde kapandı" görünür.
        Tek yöntemle gerçek hata (SMTPAuthenticationError) olduğu gibi yüzeye çıkar.
        """
        server.ehlo_or_helo_if_needed()
        advertised = server.esmtp_features.get("auth", "").upper().split()
        server.user, server.password = self._username, self._password
        if "PLAIN" in advertised:
            server.auth("PLAIN", server.auth_plain)
        elif "LOGIN" in advertised:
            server.auth("LOGIN", server.auth_login)
        else:
            raise smtplib.SMTPNotSupportedError("Sunucu PLAIN/LOGIN giriş yöntemini sunmuyor.")


class UnconfiguredEmailSender:
    """SMTP ayarı yokken kullanılır (MFA kapalı geliştirme). Gönderilmeye kalkılırsa hata verir."""

    def send(self, mail: OutgoingMail) -> None:
        raise RuntimeError("SMTP yapılandırılmamış (SMTP_HOST boş)")


def build_email_sender(
    *,
    host: str,
    port: int,
    security: SmtpSecurity,
    username: str,
    password: str,
    mail_from: str,
    from_name: str = "",
    reply_to: str = "",
) -> EmailSender:
    """Ayarlardan gönderici üretir; SMTP_HOST boşsa gönderilemeyen sahte gönderici döner."""
    if not host:
        return UnconfiguredEmailSender()
    return SmtpEmailSender(
        host=host,
        port=port,
        security=security,
        username=username,
        password=password,
        mail_from=mail_from,
        from_name=from_name,
        reply_to=reply_to,
    )


def sender_from_settings(settings: Settings) -> EmailSender:
    """Uygulama ayarlarından göndericiyi kurar (API ve komut satırı araçları aynısını kullanır)."""
    return build_email_sender(
        host=settings.smtp_host,
        port=settings.smtp_port,
        security=settings.smtp_security,
        username=settings.smtp_username,
        password=settings.smtp_password.get_secret_value(),
        mail_from=settings.mail_from,
        from_name=settings.mail_from_name,
        reply_to=settings.mail_reply_to,
    )


def deliver(sender: EmailSender, mail: OutgoingMail) -> None:
    """Postayı gönderir; hata olursa YUTAR ve yalnızca hata türünü log'lar.

    Arka plan görevi olarak çağrılır: burada fırlatılan bir hata kullanıcıya dönemez, sadece
    sunucu log'unu kirletirdi. Ayrıntı (adres, kod) bilerek log'a yazılmaz.
    """
    try:
        sender.send(mail)
    except Exception as exc:  # SMTP, ağ, TLS, kimlik doğrulama: hepsi aynı şekilde ele alınır
        logger.error("doğrulama e-postası gönderilemedi: %s", type(exc).__name__)


def brand_from(settings: Settings) -> Brand:
    """Ayarlardan marka (logo adresi). Logo yoksa varsayılan metin başlığı kullanılır."""
    if not settings.mail_logo_url:
        return DEFAULT_BRAND
    return Brand(logo_url=settings.mail_logo_url)


def _mail(
    to: str, subject: str, content: MailContent, brand: Brand = DEFAULT_BRAND
) -> OutgoingMail:
    return OutgoingMail(
        to=to,
        subject=subject,
        body=render_text(content, brand),
        html=render_html(content, brand),
    )


def build_login_code_mail(
    *, to: str, code: str, ttl_minutes: int, brand: Brand = DEFAULT_BRAND
) -> OutgoingMail:
    """Giriş doğrulama kodu e-postası (Türkçe; düz metin + HTML)."""
    return _mail(
        to,
        "Konvoy giriş doğrulama kodunuz",
        MailContent(
            preheader=f"Doğrulama kodunuz: {code}. {ttl_minutes} dakika geçerli.",
            greeting="Merhaba,",
            intro="Konvoy'a giriş için doğrulama kodunuz:",
            code=code,
            details=[f"Bu kod {ttl_minutes} dakika geçerlidir ve yalnızca bir kez kullanılabilir."],
            notice=(
                "Bu girişi siz yapmadıysanız kodu kimseyle paylaşmayın ve parolanızı değiştirin."
            ),
        ),
        brand,
    )


def build_invite_mail(
    *, to: str, full_name: str, link: str, ttl_hours: int, brand: Brand = DEFAULT_BRAND
) -> OutgoingMail:
    """Davet e-postası: kişi bağlantıya tıklayıp KENDİ parolasını belirler."""
    return _mail(
        to,
        "Konvoy hesabınız için davet",
        MailContent(
            preheader="Hesabınızı etkinleştirmek ve parolanızı belirlemek için tıklayın.",
            greeting=f"Merhaba {full_name},",
            intro=(
                "Konvoy'a davet edildiniz. Hesabınızı etkinleştirmek ve kendi parolanızı "
                "belirlemek için aşağıdaki bağlantıyı açın:"
            ),
            action_label="Parolamı belirle",
            action_url=link,
            details=[
                f"Bağlantı {ttl_hours} saat geçerlidir ve yalnızca bir kez kullanılabilir. "
                "Parolanızı belirledikten sonra e-postanıza gelen kodla giriş yaparsınız."
            ],
            notice=(
                "Bu daveti beklemiyorsanız bu e-postayı yok sayabilirsiniz; "
                "bağlantıyı kimseyle paylaşmayın."
            ),
        ),
        brand,
    )


def build_reset_mail(
    *, to: str, link: str, ttl_minutes: int, brand: Brand = DEFAULT_BRAND
) -> OutgoingMail:
    """Parola sıfırlama e-postası."""
    return _mail(
        to,
        "Konvoy parola sıfırlama",
        MailContent(
            preheader="Yeni parolanızı belirlemek için tıklayın.",
            greeting="Merhaba,",
            intro=(
                "Konvoy hesabınız için parola sıfırlama isteği aldık. Yeni parolanızı "
                "belirlemek için aşağıdaki bağlantıyı açın:"
            ),
            action_label="Yeni parola belirle",
            action_url=link,
            details=[
                f"Bağlantı {ttl_minutes} dakika geçerlidir ve yalnızca bir kez kullanılabilir."
            ],
            notice=(
                "Bu isteği siz yapmadıysanız bu e-postayı yok sayın; parolanız değişmez. "
                "Bağlantıyı kimseyle paylaşmayın."
            ),
        ),
        brand,
    )
