"""Şirket (tenant) ve kullanıcı oluşturur: ilk yönetici ya da mevcut şirkete yeni kullanıcı.

Neden gerekli? Sisteme giriş yapabilmek için en az bir kullanıcı lazım, ama kullanıcı
oluşturan uç nokta da giriş istiyor ("tavuk-yumurta"). Bu betik ilk kullanıcıyı doğrudan
veritabanına yazarak döngüyü kırar. Demo veri (seed) değildir; yalnızca giriş yapmanızı sağlar.

Kullanım (backend/ klasöründen). macOS'ta ODBC için `scripts/_env.sh` ayarı gerekir:

    source scripts/_env.sh && .venv/bin/python scripts/create_admin.py --email siz@sirketiniz.com

Parola KOMUT SATIRINA YAZILMAZ (kabuk geçmişinde ve süreç listesinde görünür). Betik sorar
(yazarken ekranda görünmez). Otomasyon için CREATE_ADMIN_PASSWORD ortam değişkeni de olur.

Şirket kodu zaten varsa yeni şirket açılmaz, kullanıcı o şirkete eklenir. E-posta zaten
kayıtlıysa hiçbir şey yazılmaz. `--role` ile rol seçilir (ADMIN, OPERATOR, FINANCE;
varsayılan ADMIN).

Davet modu (--invite): parola SORULMAZ; kişiye e-posta gider, KENDİ parolasını belirler. Yeni bir
müşteri şirketin ilk yöneticisini açmanın önerilen yoludur (SMTP ayarı gerekir).

Örnekler:
    # Hiç argüman vermeden: soruları sırayla sorar (e-posta, ad, rol, şirket, parola):
    ... create_admin.py        (ya da: scripts/add_user.sh)
    # Davetle (parolayı kişi belirler; SMTP ayarı gerekir):
    ... create_admin.py --email yonetici@sirket.com --tenant-code ACME --invite
    # İlk yönetici (şirketle birlikte açılır):
    ... create_admin.py --email yonetici@sirket.com
    # Mevcut şirkete bir çalışan ekle (parolayı sen belirlersin, o sonra kendi girişini yapar):
    ... create_admin.py --email calisan@sirket.com --tenant-code DEMO --role OPERATOR \\
        --full-name "Ayşe Yılmaz"
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

# `app` paketi backend/ klasöründedir; betik scripts/ içinden çalıştığı için yolu ekliyoruz.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.context import Role
from scripts._safety import PROD_YES_HELP, confirm_prod_write

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.core.config import Settings
    from app.core.mail import OutgoingMail
    from app.models import Tenant

MIN_PASSWORD_LENGTH = 10


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="İlk şirket ve ADMIN kullanıcıyı oluşturur.")
    parser.add_argument(
        "--email", help="Giriş e-postası. Verilmezse (terminalde) sorular sorulur."
    )
    parser.add_argument("--full-name", default="Sistem Yöneticisi", help="Kullanıcının adı soyadı.")
    parser.add_argument(
        "--role",
        choices=[role.value for role in Role],
        default=Role.ADMIN.value,
        help="Kullanıcının rolü (varsayılan ADMIN).",
    )
    parser.add_argument(
        "--invite",
        action="store_true",
        help="Parola sorma; kişiye davet e-postası gönder (kişi kendi parolasını belirler).",
    )
    parser.add_argument("--tenant-code", default="DEMO", help="Şirket kodu (kısa, benzersiz).")
    parser.add_argument("--tenant-title", default="Demo Nakliyat A.Ş.", help="Şirket unvanı.")
    parser.add_argument("--tax-office", default="Demo Vergi Dairesi", help="Vergi dairesi.")
    parser.add_argument("--tax-number", default="1234567890", help="VKN (10) veya TCKN (11 hane).")
    parser.add_argument("--address", default="Demo Mah. Demo Cad. No:1", help="Şirket adresi.")
    parser.add_argument("--yes", action="store_true", help=PROD_YES_HELP)
    return parser.parse_args(argv)


def read_password() -> str:
    """Parolayı ortam değişkeninden ya da (ekranda göstermeden) sorarak alır."""
    password = os.environ.get("CREATE_ADMIN_PASSWORD")
    if password is None:
        password = getpass.getpass("Parola (ekranda görünmez): ")
        if password != getpass.getpass("Parola (tekrar): "):
            raise SystemExit("Parolalar uyuşmuyor.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise SystemExit(f"Parola en az {MIN_PASSWORD_LENGTH} karakter olmalı.")
    return password


def validate_email(raw: str) -> str:
    """Uygulamanın giriş formuyla aynı kuralla e-postayı doğrular ve normalize eder."""
    from pydantic import EmailStr, TypeAdapter, ValidationError

    try:
        return str(TypeAdapter(EmailStr).validate_python(raw.strip())).lower()
    except ValidationError as exc:
        raise SystemExit(f"Geçersiz e-posta: {exc.errors()[0]['msg']}") from exc


def find_or_create_tenant(session: Session, args: argparse.Namespace) -> tuple[Tenant, bool]:
    """Şirket koduyla şirketi bulur; yoksa verilen bilgilerle oluşturur. (şirket, yeni_mi) döner.

    Şirket henüz bilinmediği için arama/oluşturma sistem kapsamında yapılır (RLS); sonra Session
    bulunan şirkete bağlanır: betiğin geri kalanı yalnız o şirkette çalışır.
    """
    from sqlalchemy import select

    from app.core.tenant_scope import bind_tenant, system_scope
    from app.models import Tenant

    with system_scope(session):
        tenant = session.scalar(select(Tenant).where(Tenant.code == args.tenant_code))
        created_tenant = tenant is None
        if tenant is None:
            tenant = Tenant(
                code=args.tenant_code,
                title=args.tenant_title,
                tax_office=args.tax_office,
                tax_number=args.tax_number,
                address=args.address,
            )
            session.add(tenant)
            session.flush()  # tenant.id'yi (IDENTITY) almak için
    bind_tenant(session, tenant.id)
    return tenant, created_tenant


def create_admin(args: argparse.Namespace, email: str, password: str) -> str:
    """Kayıtları tek transaction'da yazar; ne yaptığını anlatan bir mesaj döndürür."""
    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.core.security import hash_password
    from app.models import User
    from app.repositories.user_repository import LoginLookupRepository
    from app.services.audit_service import AuditAction, AuditService, created, detail

    with Session(get_engine()) as session, session.begin():
        if LoginLookupRepository(session).get_by_email(email) is not None:
            raise SystemExit("Bu e-posta zaten kayıtlı; hiçbir şey yazılmadı.")
        tenant, created_tenant = find_or_create_tenant(session, args)
        user = User(
            tenant_id=tenant.id,
            email=email,
            password_hash=hash_password(password),
            full_name=args.full_name,
            role=args.role,
        )
        session.add(user)
        session.flush()
        AuditService(session).record(
            tenant_id=tenant.id,
            actor=None,  # komut satırı: sunucuda çalıştıran kişi, uygulama kullanıcısı değil
            action=AuditAction.USER_CREATED,
            entity_type="user",
            entity_id=user.id,
            changes=created({"email": email, "full_name": args.full_name, "role": args.role})
            | detail(method="cli_password"),
        )
        tenant_note = "yeni şirket açıldı" if created_tenant else "mevcut şirkete eklendi"
        return f"{args.role} oluşturuldu: {email} (şirket {args.tenant_code}, {tenant_note})"


def default_sender(settings: Settings) -> Callable[[OutgoingMail], None]:
    """.env'deki SMTP ayarıyla posta gönderen fonksiyon."""
    from app.core.mail import sender_from_settings

    return sender_from_settings(settings).send


def create_invited_user(
    args: argparse.Namespace,
    email: str,
    send: Callable[[OutgoingMail], None] | None = None,
) -> str:
    """Kullanıcıyı PASİF açar ve davet e-postası gönderir; kişi KENDİ parolasını belirler.

    Kayıt ve davet anahtarı tek transaction'da yazılır; e-posta transaction bittikten sonra gider.
    `send` testlerde sahte gönderici vermek içindir (varsayılan: .env'deki SMTP ayarı).
    """
    from sqlalchemy.orm import Session

    from app.core.config import get_settings
    from app.core.context import Role as RoleEnum
    from app.core.db import get_engine
    from app.core.errors import AppError
    from app.services.user_service import UserService

    settings = get_settings()
    now = datetime.now(UTC).replace(tzinfo=None)
    try:
        with Session(get_engine()) as session, session.begin():
            tenant, created_tenant = find_or_create_tenant(session, args)
            user, mail = UserService(session, settings).create_invitation(
                tenant_id=tenant.id,
                email=email,
                full_name=args.full_name,
                role=RoleEnum(args.role),
                created_by=None,
                now=now,
            )
            user_id = user.id
    except AppError as exc:  # kayıtlı e-posta vb.: şirket oluşturma da geri alınır
        raise SystemExit(f"{exc.message} Hiçbir şey yazılmadı.") from exc

    tenant_note = "yeni şirket açıldı" if created_tenant else "mevcut şirkete eklendi"
    summary = f"{args.role} davet edildi: {email} (şirket {args.tenant_code}, {tenant_note})"
    sender = send or default_sender(settings)
    try:
        sender(mail)
    except Exception as exc:  # her tür bağlantı/kimlik hatasını açıklamak bu betiğin işi
        from scripts.send_test_mail import explain

        raise SystemExit(
            f"{summary}\nAMA davet e-postası GÖNDERİLEMEDİ ({type(exc).__name__}).\n"
            f"{explain(exc)}\n"
            f"Kullanıcı davetli olarak kaldı (no {user_id}). Ayarı düzeltince yönetici arayüzünden "
            f"ya da Swagger'dan POST /api/v1/users/{user_id}/resend-invite ile yeniden gönderin."
        ) from exc
    return (
        f"{summary}\nDavet e-postası gönderildi. Kişi bağlantıdan kendi parolasını belirleyecek "
        f"({settings.invite_ttl_hours} saat geçerli)."
    )


ROLE_HELP = {
    Role.ADMIN.value: "ADMIN     her şey + kullanıcı ve koçan yönetimi",
    Role.OPERATOR.value: "OPERATOR  kartlar, sefer, irsaliye, baskı, gider",
    Role.FINANCE.value: "FINANCE   fatura, tahsilat, ekstre (sefer/irsaliye salt okunur)",
    Role.DISPATCHER.value: "DISPATCHER  yalnızca sefer/irsaliye hazırlar ve yazdırır",
    Role.VIEWER.value: "VIEWER   her şeyi görür, hiçbir şeyi değiştiremez",
}


def list_tenants() -> list[tuple[str, str]]:
    """Mevcut şirketleri (kod, unvan) listeler; etkileşimli seçim için."""
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.core.tenant_scope import system_scope
    from app.models import Tenant

    with Session(get_engine()) as session, session.begin(), system_scope(session):
        rows = session.execute(select(Tenant.code, Tenant.title).order_by(Tenant.code)).all()
    return [(str(code), str(title)) for code, title in rows]


def ask_text(ask: Callable[[str], str], question: str, default: str | None = None) -> str:
    """Boş bırakılamayan bir metin sorar (varsayılan varsa Enter onu seçer)."""
    suffix = f" [{default}]" if default else ""
    while True:
        answer = ask(f"{question}{suffix}: ").strip() or (default or "")
        if answer:
            return answer
        print("Boş bırakılamaz.")


def pick(ask: Callable[[str], str], question: str, options: list[str]) -> int:
    """Numaralı listeden seçim yaptırır; seçilen sıra numarasını (0 tabanlı) döndürür."""
    print(question)
    for number, option in enumerate(options, start=1):
        print(f"  {number}) {option}")
    while True:
        answer = ask("Seçiminiz (numara): ").strip()
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return int(answer) - 1
        print(f"1 ile {len(options)} arasında bir numara girin.")


def fill_interactively(
    args: argparse.Namespace,
    *,
    ask: Callable[[str], str] = input,
    tenants: list[tuple[str, str]] | None = None,
) -> None:
    """Eksik bilgileri sorarak `args` içine yazar (e-posta, ad, rol, şirket)."""
    while True:
        raw = ask("Kullanıcının e-posta adresi: ")
        try:
            args.email = validate_email(raw)
            break
        except SystemExit as exc:
            print(exc)
    args.full_name = ask_text(ask, "Adı soyadı", args.full_name)

    roles = list(ROLE_HELP)
    args.role = roles[pick(ask, "Rolü:", list(ROLE_HELP.values()))]
    how = pick(
        ask,
        "Parolayı kim belirlesin?",
        [
            "Kişiye davet e-postası gönder: parolasını kendisi belirler (önerilen)",
            "Parolayı şimdi ben belirleyeyim",
        ],
    )
    args.invite = how == 0

    existing = list_tenants() if tenants is None else tenants
    labels = [f"{code}  {title}" for code, title in existing] + ["Yeni şirket oluştur"]
    choice = pick(ask, "Hangi şirkete eklensin?", labels)
    if choice < len(existing):
        args.tenant_code = existing[choice][0]
        return

    args.tenant_code = ask_text(ask, "Yeni şirket kodu (kısa, ör. ACME)").upper()
    args.tenant_title = ask_text(ask, "Şirket unvanı")
    args.tax_office = ask_text(ask, "Vergi dairesi")
    while True:
        args.tax_number = ask_text(ask, "Vergi no (10 hane) / TCKN (11 hane)")
        if args.tax_number.isdigit() and len(args.tax_number) in (10, 11):
            break
        print("10 ya da 11 haneli rakam girin.")
    args.address = ask_text(ask, "Adres")


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.email is None:
        if not sys.stdin.isatty():
            raise SystemExit("--email verin ya da soruları görmek için bir terminalde çalıştırın.")
        fill_interactively(args)
    email = validate_email(args.email)
    from app.core.config import get_settings

    confirm_prod_write(
        get_settings(), action=f"kullanıcı ekle: {email} ({args.tenant_code})", assume_yes=args.yes
    )
    if args.invite:
        print(create_invited_user(args, email))
        return 0
    password = read_password()
    print(create_admin(args, email, password))
    return 0


if __name__ == "__main__":
    sys.exit(main())
