"""İlk şirketi (tenant) ve bir ADMIN kullanıcıyı oluşturur.

Neden gerekli? Sisteme giriş yapabilmek için en az bir kullanıcı lazım, ama kullanıcı
oluşturan uç nokta da giriş istiyor ("tavuk-yumurta"). Bu betik ilk kullanıcıyı doğrudan
veritabanına yazarak döngüyü kırar. Demo veri (seed) değildir; yalnızca giriş yapmanızı sağlar.

Kullanım (backend/ klasöründen). macOS'ta ODBC için `scripts/_env.sh` ayarı gerekir:

    source scripts/_env.sh && .venv/bin/python scripts/create_admin.py --email siz@sirketiniz.com

Parola KOMUT SATIRINA YAZILMAZ (kabuk geçmişinde ve süreç listesinde görünür). Betik sorar
(yazarken ekranda görünmez). Otomasyon için CREATE_ADMIN_PASSWORD ortam değişkeni de olur.

Şirket kodu zaten varsa yeni şirket açılmaz, kullanıcı o şirkete eklenir. E-posta zaten
kayıtlıysa hiçbir şey yazılmaz.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections.abc import Sequence
from pathlib import Path

# `app` paketi backend/ klasöründedir; betik scripts/ içinden çalıştığı için yolu ekliyoruz.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

MIN_PASSWORD_LENGTH = 10


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="İlk şirket ve ADMIN kullanıcıyı oluşturur.")
    parser.add_argument("--email", required=True, help="Giriş e-postası (gerçek alan adlı).")
    parser.add_argument("--full-name", default="Sistem Yöneticisi", help="Kullanıcının adı soyadı.")
    parser.add_argument("--tenant-code", default="DEMO", help="Şirket kodu (kısa, benzersiz).")
    parser.add_argument("--tenant-title", default="Demo Nakliyat A.Ş.", help="Şirket unvanı.")
    parser.add_argument("--tax-office", default="Demo Vergi Dairesi", help="Vergi dairesi.")
    parser.add_argument("--tax-number", default="1234567890", help="VKN (10) veya TCKN (11 hane).")
    parser.add_argument("--address", default="Demo Mah. Demo Cad. No:1", help="Şirket adresi.")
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


def create_admin(args: argparse.Namespace, email: str, password: str) -> str:
    """Kayıtları tek transaction'da yazar; ne yaptığını anlatan bir mesaj döndürür."""
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.core.context import Role
    from app.core.db import get_engine
    from app.core.security import hash_password
    from app.models import Tenant, User

    with Session(get_engine()) as session, session.begin():
        if session.scalar(select(User.id).where(User.email == email)) is not None:
            raise SystemExit("Bu e-posta zaten kayıtlı; hiçbir şey yazılmadı.")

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

        session.add(
            User(
                tenant_id=tenant.id,
                email=email,
                password_hash=hash_password(password),
                full_name=args.full_name,
                role=Role.ADMIN.value,
            )
        )
        tenant_note = "yeni şirket açıldı" if created_tenant else "mevcut şirkete eklendi"
        return f"ADMIN oluşturuldu: {email} (şirket {args.tenant_code}, {tenant_note})"


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    email = validate_email(args.email)
    password = read_password()
    print(create_admin(args, email, password))
    return 0


if __name__ == "__main__":
    sys.exit(main())
