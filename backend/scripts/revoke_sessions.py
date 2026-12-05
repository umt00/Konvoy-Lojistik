"""Açık oturumları toplu düşürür: olay müdahalesi aracı (yönerge PROC-04, SES-03).

Ne zaman? Bir hesabın ya da cihazın ele geçirildiğinden şüphelenildiğinde, JWT_SECRET
değiştirilmeden önce/sonra, ya da bir şirketin tüm kullanıcılarını yeniden girişe zorlamak için.
Kullanıcıların "kart sürümü" (users.token_version) bir artar; ellerindeki token'lar bir sonraki
istekte 401 alır. Parolalar DEĞİŞMEZ, kimse silinmez; herkes yeniden giriş yapabilir.

Örnekler (backend/ klasöründen):
    source scripts/_env.sh
    .venv/bin/python scripts/revoke_sessions.py --email kisi@firma.com   # tek kullanıcı
    .venv/bin/python scripts/revoke_sessions.py --code ACME             # bir şirketin herkesi
    .venv/bin/python scripts/revoke_sessions.py --all-tenants --yes     # TÜM sistem

Her şirket için denetim kaydı yazılır (SESSIONS_REVOKED, aktör: komut satırı). Tek transaction:
yarıda kalırsa hiçbir şey yazılmaz.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Açık oturumları toplu düşürür.")
    scope = p.add_mutually_exclusive_group(required=True)
    scope.add_argument("--email", help="Yalnız bu kullanıcının oturumları.")
    scope.add_argument("--code", dest="tenant_code", help="Bu şirketin TÜM kullanıcıları.")
    scope.add_argument("--all-tenants", action="store_true", help="Sistemdeki HERKES.")
    p.add_argument("--yes", action="store_true", help="--all-tenants için onay (zorunlu).")
    args = p.parse_args(argv)
    if args.all_tenants and not args.yes:
        raise SystemExit("--all-tenants herkesi dışarı atar; onaylamak için --yes ekleyin.")
    return args


def apply(args: argparse.Namespace) -> str:
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.core.tenant_scope import system_scope
    from app.models import Tenant
    from app.repositories.user_repository import LoginLookupRepository, UserRepository
    from app.services.audit_service import AuditAction, AuditEntity, AuditService, detail

    if args.email:
        with Session(get_engine()) as session, session.begin():
            record = LoginLookupRepository(session).get_by_email(args.email.strip().lower())
            if record is None:
                raise SystemExit(f"Kullanıcı bulunamadı: {args.email}")
            user = record.user
            UserRepository(session, user.tenant_id).revoke_sessions(user.id)
            AuditService(session).record(
                tenant_id=user.tenant_id,
                actor=None,  # komut satırı: biz
                action=AuditAction.SESSIONS_REVOKED,
                entity_type=AuditEntity.USER,
                entity_id=user.id,
                changes=detail(scope="user", users=1),
            )
            return f"{args.email}: oturumları düşürüldü."

    # Şirket listesi sistem kapsamında okunur (RLS); her şirket KENDİ Session'ında işlenir: bir
    # Session tek şirkete bağlıdır (tenant_scope). Bir şirkette hata olursa öncekiler düşmüş kalır.
    with Session(get_engine()) as session, session.begin(), system_scope(session):
        statement = select(Tenant.id, Tenant.code)
        if args.tenant_code:
            statement = statement.where(Tenant.code == args.tenant_code)
        tenants = session.execute(statement.order_by(Tenant.code)).all()
    if not tenants:
        raise SystemExit(f"Şirket bulunamadı: {args.tenant_code}")

    lines = []
    for tenant_id, code in tenants:
        with Session(get_engine()) as session, session.begin():
            count = UserRepository(session, tenant_id).revoke_all_sessions()
            AuditService(session).record(
                tenant_id=tenant_id,
                actor=None,
                action=AuditAction.SESSIONS_REVOKED,
                entity_type=AuditEntity.TENANT,
                entity_id=tenant_id,
                changes=detail(scope="tenant" if args.tenant_code else "all", users=count),
            )
        lines.append(f"{code}: {count} kullanıcının oturumu düşürüldü.")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    print(apply(parse_args(argv)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
