"""Yeni müşteri şirketini ve ekibini TEK komutla kurar (davet akışıyla).

Örnek (3 kişilik ekip):

    backend/scripts/provision_tenant.sh --code ACME --title "Acme Nakliyat A.Ş." \\
        --tax-office "Kadıköy VD" --tax-number 1234567890 --address "Örnek Mah. 1" \\
        --invite ayse@acme.com:DISPATCHER:"Ayşe Yılmaz" \\
        --invite bora@acme.com:ADMIN:"Bora Demir" \\
        --invite cem@acme.com:FINANCE:"Cem Kaya"

`--invite e-posta:ROL[:Ad Soyad]`; ad verilmezse e-postanın baş kısmından türetilir. Roller:
ADMIN, OPERATOR, FINANCE, DISPATCHER, VIEWER (bkz. app/core/permissions.py).

Güvenlik/tutarlılık:
  * Önce HER ŞEY doğrulanır (e-posta biçimi, rol, tekrar, kayıtlı mı); tek hata varsa HİÇBİR ŞEY
    yazılmaz. Şirket ve tüm davetler tek transaction'dadır.
  * Yeni şirkette en az bir ADMIN daveti şarttır (yoksa kimse kullanıcı yönetemez).
  * Parolayı kimse bilmez: her kişi e-postadaki bağlantıdan kendi parolasını belirler.
  * E-postalar transaction BİTTİKTEN sonra gönderilir; biri gitmezse kullanıcı davetli kalır ve
    yönetici arayüzünden/Swagger'dan yeniden gönderilebilir.
  * Her davet denetim kaydına yazılır (aktör: komut satırı).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.context import Role
from scripts._safety import PROD_YES_HELP, confirm_prod_write

if TYPE_CHECKING:
    from app.core.mail import OutgoingMail


@dataclass(frozen=True, slots=True)
class InviteSpec:
    email: str
    role: Role
    full_name: str


def parse_invite(raw: str) -> InviteSpec:
    """`e-posta:ROL[:Ad Soyad]` metnini ayrıştırır; hatalıysa anlaşılır bir mesajla durur."""
    from scripts.create_admin import validate_email

    parts = raw.split(":", 2)
    if len(parts) < 2:
        raise SystemExit(f"'{raw}' geçersiz. Biçim: e-posta:ROL[:Ad Soyad]")
    email = validate_email(parts[0])
    try:
        role = Role(parts[1].strip().upper())
    except ValueError:
        choices = ", ".join(r.value for r in Role)
        raise SystemExit(
            f"'{parts[1]}' geçerli bir rol değil ({email}). Roller: {choices}"
        ) from None
    name = parts[2].strip() if len(parts) == 3 and parts[2].strip() else ""
    if not name:
        name = email.split("@", 1)[0].replace(".", " ").replace("_", " ").title()
    return InviteSpec(email=email, role=role, full_name=name)


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Şirket ve ekibini davetle kurar.")
    parser.add_argument("--code", dest="tenant_code", required=True, help="Şirket kodu (kısa).")
    parser.add_argument("--title", dest="tenant_title", required=True, help="Şirket unvanı.")
    parser.add_argument("--tax-office", required=True, help="Vergi dairesi.")
    parser.add_argument("--tax-number", required=True, help="VKN (10) veya TCKN (11 hane).")
    parser.add_argument("--address", required=True, help="Şirket adresi.")
    parser.add_argument(
        "--invite",
        action="append",
        required=True,
        metavar="EPOSTA:ROL[:AD]",
        help="Davet edilecek kişi (birden çok kez verilebilir).",
    )
    parser.add_argument("--max-users", type=int, help="Paket: azami kullanıcı (sınırsız: verme).")
    parser.add_argument("--max-admins", type=int, help="Paket: azami yönetici (sınırsız: verme).")
    parser.add_argument("--no-ai", action="store_true", help="Bu firmada AI kapalı başlasın.")
    parser.add_argument("--yes", action="store_true", help=PROD_YES_HELP)
    args = parser.parse_args(argv)
    from scripts.set_tenant_limits import validate_limits

    validate_limits(args.max_users, args.max_admins)
    if not (args.tax_number.isdigit() and len(args.tax_number) in (10, 11)):
        raise SystemExit("Vergi no 10 (VKN) ya da 11 (TCKN) haneli rakam olmalı.")
    return args


def validate_team(specs: Sequence[InviteSpec]) -> None:
    emails = [spec.email for spec in specs]
    duplicated = sorted({e for e in emails if emails.count(e) > 1})
    if duplicated:
        raise SystemExit(f"Aynı e-posta birden çok kez verilmiş: {', '.join(duplicated)}")


def provision(
    args: argparse.Namespace,
    specs: Sequence[InviteSpec],
    send: Callable[[OutgoingMail], None] | None = None,
) -> str:
    """Şirketi ve davetleri tek transaction'da yazar, sonra e-postaları gönderir."""
    from sqlalchemy.orm import Session

    from app.core.config import get_settings
    from app.core.db import get_engine
    from app.core.errors import AppError
    from app.services.user_service import UserService
    from scripts.create_admin import default_sender, find_or_create_tenant

    settings = get_settings()
    now = datetime.now(UTC).replace(tzinfo=None)
    outgoing: list[tuple[InviteSpec, int, OutgoingMail]] = []
    try:
        with Session(get_engine()) as session, session.begin():
            tenant, created_tenant = find_or_create_tenant(session, args)
            wants_limits = args.max_users is not None or args.max_admins is not None or args.no_ai
            if created_tenant:
                tenant.max_users = args.max_users
                tenant.max_admins = args.max_admins
                tenant.ai_enabled = not args.no_ai
                session.flush()
            elif wants_limits:
                raise SystemExit(
                    "Şirket zaten var; sınırlar burada değişmez. "
                    "scripts/set_tenant_limits.py kullanın. Hiçbir şey yazılmadı."
                )
            if created_tenant and not any(spec.role is Role.ADMIN for spec in specs):
                raise SystemExit(
                    "Yeni şirkette en az bir ADMIN daveti gerekir "
                    "(yoksa kimse kullanıcı yönetemez)."
                )
            service = UserService(session, settings)
            for spec in specs:
                user, mail = service.create_invitation(
                    tenant_id=tenant.id,
                    email=spec.email,
                    full_name=spec.full_name,
                    role=spec.role,
                    created_by=None,
                    now=now,
                )
                outgoing.append((spec, user.id, mail))
    except AppError as exc:
        raise SystemExit(f"{exc.message} Hiçbir şey yazılmadı.") from exc

    sender = send or default_sender(settings)
    lines = [
        f"Şirket {args.tenant_code}: "
        + ("yeni açıldı" if created_tenant else "mevcut şirkete eklendi")
    ]
    failed: list[str] = []
    for spec, user_id, mail in outgoing:
        try:
            sender(mail)
            lines.append(f"  davet gitti   {spec.role.value:<10} {spec.email} (no {user_id})")
        except Exception as exc:  # her tür bağlantı/kimlik hatası aynı şekilde raporlanır
            failed.append(f"{spec.email} (no {user_id}): {type(exc).__name__}")
            lines.append(f"  GÖNDERİLEMEDİ {spec.role.value:<10} {spec.email} (no {user_id})")
    if failed:
        lines.append(
            "Gönderilemeyen davetler davetli olarak kaldı; ayarı düzeltince yönetici arayüzünden "
            "ya da POST /api/v1/users/{id}/resend-invite ile yeniden gönderin."
        )
        print("\n".join(lines))
        raise SystemExit(1)
    lines.append(
        f"Her kişi bağlantıdan kendi parolasını belirler ({settings.invite_ttl_hours} saat)."
    )
    return "\n".join(lines)


def main(
    argv: Sequence[str] | None = None, send: Callable[[OutgoingMail], None] | None = None
) -> int:
    args = parse_args(argv)
    specs = [parse_invite(raw) for raw in args.invite]
    validate_team(specs)
    from app.core.config import get_settings

    confirm_prod_write(
        get_settings(), action=f"şirket kur: {args.tenant_code}", assume_yes=args.yes
    )
    print(provision(args, specs, send))
    return 0


if __name__ == "__main__":
    sys.exit(main())
