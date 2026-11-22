"""SMTP (Gmail vb.) ayarlarını giriş akışından BAĞIMSIZ olarak dener: tek bir test postası yollar.

Neden ayrı bir betik? 2 adımlı girişte e-posta sorunu olursa nedeni bulmak zordur (kod gelmedi:
şifre mi yanlış, port mu, Gmail mi engelledi?). Bu betik yalnızca posta göndermeyi dener ve
hatanın ne olduğunu açıkça söyler. Kod üretmez, veritabanına dokunmaz.

Kullanım (backend/ klasöründen):

    source scripts/_env.sh && .venv/bin/python scripts/send_test_mail.py --to siz@gmail.com

Gerekli .env ayarları: SMTP_HOST, SMTP_PORT, SMTP_SECURITY, SMTP_USERNAME, SMTP_PASSWORD, MAIL_FROM
(Gmail için ayrıntı: backend/README.md). Şifre ekrana yazdırılmaz.
"""

from __future__ import annotations

import argparse
import smtplib
import socket
import ssl
import sys
from collections.abc import Sequence
from pathlib import Path

# `app` paketi backend/ klasöründedir; betik scripts/ içinden çalıştığı için yolu ekliyoruz.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="SMTP ayarını bir test postasıyla dener.")
    parser.add_argument("--to", required=True, help="Test postasının gideceği adres.")
    parser.add_argument(
        "--sample",
        action="store_true",
        help="Düz test yerine gerçek giriş kodu e-postasının görünümünü (HTML) gönder.",
    )
    return parser.parse_args(argv)


def explain(exc: Exception) -> str:
    """Sık görülen SMTP hatalarını sade Türkçeyle açıklar (şifre/adres içermez)."""
    if isinstance(exc, smtplib.SMTPServerDisconnected):
        return (
            "Sunucu bağlantıyı kesti. Ağ sağlamsa bu genelde giriş bilgilerinin reddedildiği "
            "anlamına gelir: uygulama şifresi YANLIŞ ya da farklı bir Google hesabına ait olabilir."
        )
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return (
            "Giriş bilgileri Google tarafından REDDEDİLDİ (535). Kontrol edin:\n"
            "  1) Uygulama şifresi, girdiğiniz Gmail adresiyle AYNI Google hesabında üretilmeli\n"
            "     (tarayıcıda birden çok hesap açıksa yanlış hesapta üretmiş olabilirsiniz).\n"
            "  2) 16 harfi doğru kopyaladınız mı?\n"
            "  3) Normal Gmail şifresi çalışmaz; uygulama şifresi gerekir.\n"
            "  4) Şifreyi yeni ürettiyseniz bir iki dakika bekleyip tekrar deneyin."
        )
    if isinstance(exc, ssl.SSLError):
        return "TLS hatası. SMTP_PORT ile SMTP_SECURITY uyumlu mu? (587=starttls, 465=ssl)"
    if isinstance(exc, TimeoutError | socket.timeout):
        return "Zaman aşımı. Adres/port doğru mu? Ağ ya da güvenlik duvarı engelliyor olabilir."
    if isinstance(exc, socket.gaierror):
        return "Sunucu adı çözülemedi. SMTP_HOST doğru yazıldı mı, internet var mı?"
    if isinstance(exc, ConnectionRefusedError):
        return "Bağlantı reddedildi. SMTP_PORT doğru mu?"
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "Alıcı adres reddedildi. --to adresini kontrol edin."
    return "Ayrıntı için SMTP_HOST, SMTP_PORT ve SMTP_SECURITY ayarlarını gözden geçirin."


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)

    from pydantic import ValidationError

    from app.core.config import get_settings
    from app.core.mail import OutgoingMail, brand_from, build_login_code_mail, sender_from_settings

    try:
        settings = get_settings()
    except ValidationError as exc:
        print(f"Ayarlar geçersiz: {[e['loc'] for e in exc.errors()]}", file=sys.stderr)
        return 1
    if not settings.smtp_host or not settings.mail_from:
        print("SMTP_HOST ve MAIL_FROM .env içinde tanımlı olmalı.", file=sys.stderr)
        return 1

    sender = sender_from_settings(settings)
    if args.sample:
        # Gerçek giriş kodu e-postasının görünümü (HTML dahil); kod yalnızca bir örnektir.
        mail = build_login_code_mail(
            to=args.to,
            code="482916",
            ttl_minutes=settings.mfa_code_ttl_minutes,
            brand=brand_from(settings),
        )
    else:
        mail = OutgoingMail(
            to=args.to,
            subject="Konvoy SMTP testi",
            body="Bu bir test postasıdır. Bunu aldıysanız e-posta ayarlarınız doğru çalışıyor.\n",
        )
    print(f"Gönderiliyor: {settings.smtp_host}:{settings.smtp_port} ({settings.smtp_security}) ...")
    try:
        sender.send(mail)
    except Exception as exc:  # her tür hatayı yakalayıp açıklamak bu betiğin işi
        print(f"BAŞARISIZ: {type(exc).__name__}", file=sys.stderr)
        print(explain(exc), file=sys.stderr)
        return 1
    print(f"Gönderildi. {args.to} kutusunu (gerekirse spam klasörünü) kontrol edin.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
