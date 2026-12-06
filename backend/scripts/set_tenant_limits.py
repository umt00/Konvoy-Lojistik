"""Şirketin paket sınırlarını ve açık/kapalı durumunu değiştirir (YALNIZ biz).

Sözleşmede konuşulan sayılar firma kaydında durur (migration 015):
  --max-users N     aynı anda en çok N koltuk (aktif kullanıcı + daveti bekleyen)
  --max-admins N    bunların en çoğu N tanesi ADMIN
  --unlimited-users / --unlimited-admins   sınırı kaldırır
  --ai on|off       bu firmada metinden taslak (yapay zekâ) açık mı
  --deactivate      şirketi KAPATIR: kimse giriş yapamaz, açık oturumların hepsi hemen düşer
                    (sözleşme bitti / şirketin hesapları şüpheli; olay müdahale planı §2)
  --activate        kapatılmış şirketi yeniden açar (kullanıcılar yeniden giriş yapar)

Örnekler (backend/ klasöründen):
    source scripts/_env.sh
    .venv/bin/python scripts/set_tenant_limits.py --code ACME --max-users 5 --max-admins 2
    .venv/bin/python scripts/set_tenant_limits.py --code ACME --ai off
    .venv/bin/python scripts/set_tenant_limits.py --code ACME --show
    .venv/bin/python scripts/set_tenant_limits.py --code ACME --deactivate

Güvenlik/tutarlılık:
  * Yeni sınır MEVCUT kullanımın altına inemez (dolu koltuk sayısı gösterilir); önce kullanıcı
    pasifleştirilmelidir. Böylece sınır "kimse silinmeden" sessizce aşılmış durumda kalmaz.
  * Değişiklik tek transaction'dadır ve denetim kaydına yazılır (aktör: komut satırı).
  * Kapatma/açma sınır değişikliğiyle aynı komutta verilemez (tek komut, tek iş).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._safety import PROD_YES_HELP, confirm_prod_write


def validate_limits(max_users: int | None, max_admins: int | None) -> None:
    """DB CHECK ile aynı kural, ama anlaşılır mesajla (hata DB'ye varmadan yakalanır)."""
    if max_users is not None and max_users < 1:
        raise SystemExit("--max-users en az 1 olmalı.")
    if max_admins is not None and max_admins < 1:
        raise SystemExit("--max-admins en az 1 olmalı (yoksa kimse kullanıcı yönetemez).")
    if max_users is not None and max_admins is not None and max_admins > max_users:
        raise SystemExit("--max-admins, --max-users değerini aşamaz.")


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Şirket paket sınırlarını değiştirir.")
    p.add_argument("--code", dest="tenant_code", required=True, help="Şirket kodu.")
    p.add_argument("--show", action="store_true", help="Yalnızca mevcut sınır ve kullanımı göster.")
    p.add_argument("--max-users", type=int)
    p.add_argument("--unlimited-users", action="store_true")
    p.add_argument("--max-admins", type=int)
    p.add_argument("--unlimited-admins", action="store_true")
    p.add_argument("--ai", choices=["on", "off"])
    status = p.add_mutually_exclusive_group()
    status.add_argument(
        "--deactivate", action="store_true", help="Şirketi kapat, oturumları düşür."
    )
    status.add_argument("--activate", action="store_true", help="Kapatılmış şirketi yeniden aç.")
    p.add_argument("--yes", action="store_true", help=PROD_YES_HELP)
    args = p.parse_args(argv)
    if args.max_users is not None and args.unlimited_users:
        raise SystemExit("--max-users ile --unlimited-users birlikte verilemez.")
    if args.max_admins is not None and args.unlimited_admins:
        raise SystemExit("--max-admins ile --unlimited-admins birlikte verilemez.")
    changing = (
        args.max_users is not None
        or args.max_admins is not None
        or args.unlimited_users
        or args.unlimited_admins
        or args.ai is not None
    )
    status_change = args.deactivate or args.activate
    if status_change and (changing or args.show):
        raise SystemExit(
            "--deactivate/--activate tek başına verilir (sınır ya da --show ile değil)."
        )
    if not changing and not args.show and not status_change:
        raise SystemExit(
            "Bir şey belirtilmedi: --max-users, --max-admins, --ai, --deactivate, --activate "
            "ya da --show."
        )
    return args


def describe(
    max_users: int | None,
    max_admins: int | None,
    ai: bool,
    used: int,
    admins: int,
    *,
    active: bool = True,
) -> str:
    users = "sınırsız" if max_users is None else str(max_users)
    adm = "sınırsız" if max_admins is None else str(max_admins)
    state = "" if active else "KAPALI (giriş yok), "
    return (
        f"{state}kullanıcı {used}/{users}, yönetici {admins}/{adm}, AI {'açık' if ai else 'kapalı'}"
    )


def _pick(unlimited: bool, given: int | None, current: int | None) -> int | None:
    """Sınırsız istendiyse None; değer verildiyse o (0 dahil: doğrulama reddeder); yoksa mevcut."""
    if unlimited:
        return None
    return given if given is not None else current


def apply(args: argparse.Namespace) -> str:
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.core.tenant_scope import system_scope
    from app.models import Tenant
    from app.repositories.user_repository import UserRepository
    from app.services.audit_service import AuditAction, AuditEntity, AuditService, diff

    with Session(get_engine()) as session, session.begin():
        with system_scope(session):  # şirket koduyla arama: şirket henüz bilinmiyor (RLS)
            tenant = session.scalar(select(Tenant).where(Tenant.code == args.tenant_code))
        if tenant is None:
            raise SystemExit(f"Şirket bulunamadı: {args.tenant_code}")
        users = UserRepository(session, tenant.id)
        users.lock_limits()  # davetlerle yarışmasın: şirket satırı kilitli
        used, admins = users.count_seats(), users.count_admin_seats()
        before = {
            "max_users": tenant.max_users,
            "max_admins": tenant.max_admins,
            "ai_enabled": tenant.ai_enabled,
        }
        if args.show:
            state = describe(
                tenant.max_users,
                tenant.max_admins,
                tenant.ai_enabled,
                used,
                admins,
                active=tenant.is_active,
            )
            return f"{tenant.code}: {state}"
        if args.deactivate or args.activate:
            return _set_active(session, tenant, users, active=args.activate)

        max_users = _pick(args.unlimited_users, args.max_users, tenant.max_users)
        max_admins = _pick(args.unlimited_admins, args.max_admins, tenant.max_admins)
        validate_limits(max_users, max_admins)
        if max_users is not None and used > max_users:
            raise SystemExit(
                f"Mevcut kullanım ({used} koltuk) yeni sınırın ({max_users}) üstünde. "
                "Önce kullanıcı pasifleştirilmeli. Hiçbir şey yazılmadı."
            )
        if max_admins is not None and admins > max_admins:
            raise SystemExit(
                f"Mevcut yönetici sayısı ({admins}) yeni sınırın ({max_admins}) üstünde. "
                "Önce yönetici rolü düşürülmeli. Hiçbir şey yazılmadı."
            )
        tenant.max_users = max_users
        tenant.max_admins = max_admins
        if args.ai is not None:
            tenant.ai_enabled = args.ai == "on"
        session.flush()
        after = {
            "max_users": tenant.max_users,
            "max_admins": tenant.max_admins,
            "ai_enabled": tenant.ai_enabled,
        }
        changes = diff(before, after)
        if changes:
            AuditService(session).record(
                tenant_id=tenant.id,
                actor=None,  # komut satırı: biz
                action=AuditAction.TENANT_LIMITS_CHANGED,
                entity_type=AuditEntity.TENANT,
                entity_id=tenant.id,
                changes=changes,
            )
        state = describe(tenant.max_users, tenant.max_admins, tenant.ai_enabled, used, admins)
        return f"{tenant.code}: {state}" + ("" if changes else " (değişiklik yok)")


def _set_active(session: Any, tenant: Any, users: Any, *, active: bool) -> str:
    """Şirketi açar/kapatır. Kapatınca herkesin oturumu düşer (kart sürümü +1).

    Giriş ve her istek şirketin açık olduğunu zaten denetler; oturum düşürmek ikinci güvencedir ve
    şirket sonradan açılsa bile eski token'ların geri gelmemesini sağlar.
    """
    from app.services.audit_service import AuditAction, AuditEntity, AuditService, detail, diff

    if tenant.is_active == active:
        return f"{tenant.code}: zaten {'açık' if active else 'kapalı'} (değişiklik yok)"
    tenant.is_active = active
    revoked = 0 if active else users.revoke_all_sessions()
    session.flush()
    AuditService(session).record(
        tenant_id=tenant.id,
        actor=None,  # komut satırı: biz
        action=AuditAction.TENANT_ACTIVATED if active else AuditAction.TENANT_DEACTIVATED,
        entity_type=AuditEntity.TENANT,
        entity_id=tenant.id,
        changes=diff({"is_active": not active}, {"is_active": active})
        | ({} if active else detail(sessions_revoked=revoked)),
    )
    if active:
        return f"{tenant.code}: yeniden AÇILDI (kullanıcılar giriş yapabilir)."
    return f"{tenant.code}: KAPATILDI; {revoked} kullanıcının oturumu düşürüldü."


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.show:  # yalnızca göstermek onay istemez
        from app.core.config import get_settings

        if args.deactivate:
            action = f"ŞİRKETİ KAPAT: {args.tenant_code}"
        elif args.activate:
            action = f"şirketi aç: {args.tenant_code}"
        else:
            action = f"paket sınırı: {args.tenant_code}"
        confirm_prod_write(get_settings(), action=action, assume_yes=args.yes)
    print(apply(args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
