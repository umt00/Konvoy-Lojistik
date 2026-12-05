"""Demo kullanıcılarını etkinleştirir (P8): seed'deki PASİF hesaplara parola verir.

Seed (`database/seeds/demo_seed.sql`) kullanıcıları pasif ve kullanılamaz parolayla yükler; repoda
hiçbir parola bulunmaz. Bu betik yalnızca `*.example` adresli, hâlâ pasif demo hesaplarını açar:

    source scripts/_env.sh && .venv/bin/python scripts/demo_users.py

Parola ortam değişkeninden (DEMO_PASSWORD) ya da ekranda göstermeden sorularak alınır. Parola
politikasına uymayan (kısa, yaygın, e-postayı içeren) parola reddedilir. Tek parola tüm demo
hesaplara verilir; demo ortamı dışında KULLANMAYIN.
"""

from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_engine
from app.core.password_policy import check_password_policy
from app.core.security import hash_password
from app.core.tenant_scope import system_scope
from app.models import User
from scripts._safety import refuse_in_prod


def read_password() -> str:
    password = os.environ.get("DEMO_PASSWORD")
    if password is None:
        password = getpass.getpass("Demo parolası (ekranda görünmez): ")
        if password != getpass.getpass("Parola (tekrar): "):
            raise SystemExit("Parolalar uyuşmuyor.")
    return password


def main() -> int:
    # Tek ortak parolayla hesap açar: canlıda ASLA (yönerge CFG-03).
    refuse_in_prod(get_settings(), "demo_users.py")
    password = read_password()
    # Demo kullanıcıları birden çok şirkettedir: sistem kapsamında (RLS); canlıda zaten çalışmaz.
    with Session(get_engine()) as session, session.begin(), system_scope(session):
        users = list(
            session.scalars(
                select(User)
                .where(User.email.like("demo.%@%.example"), User.is_active == False)  # noqa: E712
                .order_by(User.id)
            )
        )
        if not users:
            print("Etkinleştirilecek pasif demo kullanıcısı yok (seed yüklü mü?).")
            return 1
        for user in users:
            problem = check_password_policy(password, email=user.email)
            if problem:
                raise SystemExit(f"Parola reddedildi: {problem}")
        hashed = hash_password(password)
        for user in users:
            user.password_hash = hashed
            user.is_active = True
        for user in users:
            print(f"etkinleştirildi: {user.email} ({user.role})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
