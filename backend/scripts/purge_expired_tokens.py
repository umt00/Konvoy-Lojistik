"""Süresi dolmuş/kullanılmış giriş kodlarını ve bağlantı anahtarlarını siler (KVKK saklama süresi).

Neden: 2 adımlı girişin 6 haneli kodları (`login_codes`) ve davet/parola sıfırlama bağlantıları
(`account_tokens`) işleri bitince de sonsuza kadar kalıyordu. Yalnız özetleri saklanır (kodun
kendisi değil), yani bu bir sızıntı değil; "gereğinden uzun saklama" (KVKK envanteri §3) ve tablo
büyümesi.

Ne silinir (`--days` gün ÖNCESİNDEN eski olanlar, varsayılan 30):
  * login_codes     : süresi dolmuş her kod (kullanılmış ya da kullanılmamış).
  * account_tokens  : kullanılmış ya da iptal edilmiş her bağlantı (`consumed_at` dolu);
                      süresi dolmuş PAROLA SIFIRLAMA bağlantıları.
Ne SİLİNMEZ:
  * Kabul edilmemiş DAVET bağlantısı, süresi dolmuş olsa bile: kullanıcının "davet edildi"
    durumunu ve koltuğunu o belirler (yönetici daveti yeniden gönderir ya da iptal eder; iptal
    edilince 30 gün sonra silinir).

Kullanım (backend/ klasöründen; sunucuda `deploy/dc.sh run --rm --no-deps api python scripts/...`):
    .venv/bin/python scripts/purge_expired_tokens.py --dry-run      # yalnız say
    .venv/bin/python scripts/purge_expired_tokens.py                # sil (canlıda onay ister)
    .venv/bin/python scripts/purge_expired_tokens.py --yes          # zamanlanmış görev (cron)

Tüm şirketlerde çalışır: şirket duvarı (RLS) sistem kapsamında açılır. Tek transaction'dadır.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._safety import PROD_YES_HELP, confirm_prod_write

DEFAULT_DAYS = 30
MAX_DAYS = 3650


@dataclass(frozen=True)
class PurgeResult:
    login_codes: int
    account_tokens: int


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Eski giriş kodlarını ve bağlantı anahtarlarını siler.")
    p.add_argument(
        "--days",
        type=int,
        default=DEFAULT_DAYS,
        help=f"Bu kadar gün önce bitmiş kayıtlar silinir (varsayılan {DEFAULT_DAYS}).",
    )
    p.add_argument("--dry-run", action="store_true", help="Silme; yalnız kaç kayıt gideceğini say.")
    p.add_argument("--yes", action="store_true", help=PROD_YES_HELP)
    args = p.parse_args(argv)
    if not 1 <= args.days <= MAX_DAYS:
        raise SystemExit(f"--days 1 ile {MAX_DAYS} arasında olmalı.")
    return args


def purge(session: Any, cutoff: datetime, *, dry_run: bool) -> PurgeResult:
    """`cutoff` (UTC, saat dilimsiz) öncesinde bitmiş kayıtları siler ya da sayar.

    Çağıran sistem kapsamını açmış olmalıdır (tüm şirketler).
    """
    from sqlalchemy import and_, delete, func, or_, select

    from app.models.account_token import PURPOSE_PASSWORD_RESET, AccountToken
    from app.models.login_code import LoginCode

    code_rule = LoginCode.expires_at < cutoff
    token_rule = or_(
        and_(AccountToken.consumed_at.is_not(None), AccountToken.consumed_at < cutoff),
        and_(
            AccountToken.purpose == PURPOSE_PASSWORD_RESET,
            AccountToken.expires_at < cutoff,
        ),
    )
    if dry_run:
        codes = session.scalar(select(func.count()).select_from(LoginCode).where(code_rule))
        tokens = session.scalar(select(func.count()).select_from(AccountToken).where(token_rule))
        return PurgeResult(int(codes or 0), int(tokens or 0))
    codes = session.execute(
        delete(LoginCode).where(code_rule).execution_options(synchronize_session=False)
    ).rowcount
    tokens = session.execute(
        delete(AccountToken).where(token_rule).execution_options(synchronize_session=False)
    ).rowcount
    return PurgeResult(int(codes), int(tokens))


def apply(args: argparse.Namespace, *, now: datetime | None = None) -> str:
    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.core.tenant_scope import system_scope

    moment = now or datetime.now(UTC).replace(tzinfo=None)
    cutoff = moment - timedelta(days=args.days)
    with Session(get_engine()) as session, session.begin(), system_scope(session):
        result = purge(session, cutoff, dry_run=args.dry_run)
    verb = "silinecek" if args.dry_run else "silindi"
    return (
        f"{args.days} günden eski: {result.login_codes} giriş kodu, "
        f"{result.account_tokens} bağlantı anahtarı {verb}."
    )


def main(argv: Sequence[str] | None = None, *, now: datetime | None = None) -> int:
    args = parse_args(argv)
    if not args.dry_run:
        from app.core.config import get_settings

        confirm_prod_write(
            get_settings(),
            action=f"eski giriş kodu ve bağlantıları sil (> {args.days} gün)",
            assume_yes=args.yes,
        )
    print(apply(args, now=now))
    return 0


if __name__ == "__main__":
    sys.exit(main())
